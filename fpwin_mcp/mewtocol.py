"""Opt-in MEWTOCOL-COM. WUME-MEWCP-03 §§1.1–2, 1.3.1–3, 1.3.7–8, 1.3.18, 1.3.21."""

from __future__ import annotations

import argparse
import errno
import ipaddress
import re
import secrets
import socket
import struct
import time
from dataclasses import dataclass
from functools import reduce
from operator import xor
from pathlib import Path
from threading import Lock

from pydantic import StrictBool, StrictInt

from .project import check

MAX_FRAME = 118
CAPTURE_LIMITS = {"%": MAX_FRAME, "<": 2048}
MAX_CAPTURE_FRAMES = 64
MAX_READ = 16
MAX_BLOCK = 1024
MAX_WRITE = 8
TTL = 60
AUX = re.compile(r"(?:I[0-9]|(?:SV|EV)(?:0|[1-9][0-9]{0,3}))")
LOCAL = [
    ipaddress.IPv4Network(s) for s in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
]
SERIAL_PORT = re.compile(r"(?:COM[1-9][0-9]{0,3}|/dev/tty(?:USB|ACM|S)[0-9]{1,3})")


class _ReplyError(ValueError):
    """A classified protocol error. Never include the received payload in its text."""

    def __init__(self, reason, message, code=None):
        super().__init__(message)
        self.reason = reason
        self.code = code


def _station_code(station):
    # FP-XH Communication manual §11.2. EE is a 1:1 address, not station 00 or 01.
    if station == "EE":
        return b"EE"
    check(type(station) is int and 1 <= station <= 32, "数字站号需为 1..32")
    return f"{station:02d}".encode("ascii")


def _frame(station, text):
    data = b"%" + _station_code(station) + text.encode("ascii")
    check(len(data) + 3 <= MAX_FRAME, "仅支持 MEWTOCOL-COM 单帧")
    return data + f"{reduce(xor, data):02X}\r".encode("ascii")


def _parse(station, packet):
    # Live transports always require the original short frame.
    return _parse_frame(station, packet, "%")


def _parse_frame(station, packet, header):
    text = _checked_text(station, packet, header, 8)
    if re.fullmatch(r"![0-9A-F]{2}", text):
        raise _ReplyError("station_error", "MEWTOCOL 从站返回错误 " + text[1:], text[1:])
    return text


def _checked_text(station, packet, header, minimum):
    if (
        not minimum <= len(packet) <= CAPTURE_LIMITS[header]
        or not packet.endswith(b"\r")
        or b"\r" in packet[:-1]
    ):
        raise _ReplyError("invalid_frame", "MEWTOCOL 帧长度或结束符异常")
    if packet[:1] != header.encode("ascii") or not re.fullmatch(rb"[0-9]{2}|EE", packet[1:3]):
        raise _ReplyError("invalid_frame", "MEWTOCOL 帧头不符")
    if packet[1:3] != _station_code(station):
        raise _ReplyError("wrong_station", "MEWTOCOL 返回站号不符")
    if packet[-3:-1] != f"{reduce(xor, packet[:-3]):02X}".encode("ascii"):
        raise _ReplyError("bcc_mismatch", "MEWTOCOL BCC 不匹配")
    return packet[3:-3].decode("ascii")


def _words(values):
    check(
        1 <= len(values) <= MAX_WRITE and all(type(v) is int and 0 <= v <= 65535 for v in values),
        "写入值需为 1..8 个 0..65535 的无符号字",
    )
    return struct.pack(f"<{len(values)}H", *values).hex().upper()


def _decode(data, count):
    check(len(data) == count * 4 and re.fullmatch(r"[0-9A-F]+", data), "DT 字数或数据编码错误")
    return list(struct.unpack(f"<{count}H", bytes.fromhex(data)))


def _tcp(host, port, packet):
    # One request per connection. A failed write is never replayed.
    deadline = time.monotonic() + 2.0
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn:
        conn.settimeout(2.0)
        conn.connect((host, port))
        conn.sendall(packet)
        data = bytearray()
        while b"\r" not in data:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("MEWTOCOL 响应超时")
            conn.settimeout(remaining)
            part = conn.recv(MAX_FRAME + 1 - len(data))
            check(part, "连接在完整应答前关闭")
            data.extend(part)
            check(len(data) <= MAX_FRAME, "MEWTOCOL 响应过长")
        return bytes(data)


def _udp(host, port, packet):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as conn:
        conn.settimeout(2.0)
        conn.connect((host, port))
        check(conn.send(packet) == len(packet), "UDP 请求不完整")
        return conn.recv(MAX_FRAME + 1)


def _serial_connection(target):
    import serial

    if target.station == "EE":
        _direct_adapter(target.serial_port)
    return serial.Serial(
        port=target.serial_port,
        baudrate=target.baudrate,
        bytesize=target.data_bits,
        parity=target.parity,
        stopbits=target.stop_bits,
        timeout=target.serial_timeout,
        write_timeout=2.0,
    )


def _serial_packet(conn, packet, timeout):
    check(conn.write(packet) == len(packet), "串口请求不完整")
    # Bound the entire response, not just a single byte of a fragmented response.
    deadline = time.monotonic() + timeout
    data = bytearray()
    while not data.endswith(b"\r"):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("串口响应超时")
        # pySerial reconfigures the port on every timeout assignment on Windows.
        # Drain only bytes already queued. A second frame here is unsolicited.
        queued = getattr(conn, "in_waiting", 0)
        if type(queued) is int and queued > 0:
            part = conn.read(min(queued, MAX_FRAME + 1 - len(data)))
        else:
            conn.timeout = remaining
            part = conn.read(1)
        if not part:
            raise TimeoutError("串口响应超时")
        data += part
        check(len(data) <= MAX_FRAME, "串口响应过长")
        check(b"\r" not in part[:-1], "串口返回额外数据")
        if time.monotonic() > deadline:
            raise TimeoutError("串口响应超时")
    return bytes(data)


def _serial(target, packet):
    with _serial_connection(target) as conn:
        return _serial_packet(conn, packet, target.serial_timeout)


def _point(label):
    if isinstance(label, str) and (timed := re.fullmatch(r"([TC])([0-9]{1,4})", label.upper())):
        return f"{timed[1]}{int(timed[2]):04d}"
    match = (
        re.fullmatch(r"([RXYL])([0-9]{0,3})([0-9A-F])", label.upper())
        if isinstance(label, str)
        else None
    )
    check(match, "触点须用松下地址，例如 X0、Y10、R12F、L0、T10、C20")
    return f"{match[1]}{int(match[2] or '0'):03d}{match[3]}"


def _status(response):
    # The final self-diagnostic word is low byte first, unlike the byte flags.
    check(re.fullmatch(r"\$RT[0-9A-F]{16}", response), "RT 应答格式或长度异常")
    data = response[3:]
    flags = int(data[6:8], 16)
    errors = int(data[10:12], 16)
    names = (
        "self_diagnosis",
        "momentary_stop",
        "fuse",
        "intelligent_unit",
        "io_verification",
        "battery",
        "battery_held",
        "operation",
    )
    return dict(
        model_code=data[:2],
        version_code=data[2:4],
        capacity_code=data[4:6],
        mode="RUN" if flags & 1 else "PROG",
        mode_flags=data[6:8],
        test_mode=bool(flags & 2),
        remote=bool(flags & 128),
        link_flags=data[8:10],
        error_flags=data[10:12],
        errors=[name for i, name in enumerate(names) if errors & (1 << i)],
        self_diagnostic_code=_decode(data[12:], 1)[0],
    )


def _sample_limits(samples, interval_ms):
    check(
        type(samples) is int
        and 2 <= samples <= 20
        and type(interval_ms) is int
        and 100 <= interval_ms <= 5000
        and (samples - 1) * interval_ms <= 10000,
        "采样次数须为 2..20，间隔 100..5000 ms，累计间隔不超过 10 秒",
    )


class _Simulator:
    """An isolated peer handling actual framed messages in memory, without any sockets."""

    def __init__(self, station):
        self.station = station
        self.words = {}
        self.aux = {}
        self.contacts = {}
        self.cpu = "2015328100000000"

    def __call__(self, packet):
        command = _parse(self.station, packet)
        if command == "#RT":
            return _frame(self.station, "$RT" + self.cpu)
        if match := re.fullmatch(r"#RDI([XY])0{9}", command):
            name = "I0" if match[1] == "X" else "I1"
            return _frame(self.station, "$RD" + _words([self.aux.get(name, 0)]))
        if match := re.fullmatch(r"#(RS|RK)([0-9]{4})\2", command):
            name = ("SV" if match[1] == "RS" else "EV") + str(int(match[2]))
            return _frame(self.station, "$" + match[1] + _words([self.aux.get(name, 0)]))
        if command in ("#RMR", "#RMP"):
            flags = int(self.cpu[6:8], 16)
            if not flags & 128 or flags & 2:
                return _frame(self.station, "!63")
            flags = (flags & ~1) | int(command == "#RMR")
            self.cpu = self.cpu[:6] + f"{flags:02X}" + self.cpu[8:]
            return _frame(self.station, "$RM")
        if command.startswith("#WCP"):
            # WUME-MEWCP 1.3.5. Inputs and timer/counter contacts are never WCP destinations.
            check(
                re.fullmatch(r"#WCP[1-8](?:[RYL][0-9]{3}[0-9A-F][01]){1,8}", command),
                "模拟 WCP 触点格式错误",
            )
            count = int(command[4])
            changes = {command[p : p + 5]: command[p + 5] == "1" for p in range(5, len(command), 6)}
            check(len(command) == 5 + 6 * count and len(changes) == count, "模拟 WCP 触点数量或地址错误")
            self.contacts.update(changes)
            return _frame(self.station, "$WC")
        if command.startswith(("#RCS", "#RCP")):
            count = 1 if command[3] == "S" else int(command[4])
            data = command[4:] if command[3] == "S" else command[5:]
            check(
                1 <= count <= 8
                and len(data) == count * 5
                and re.fullmatch(_CAPTURE_CONTACT + "+", data),
                "模拟触点请求错误",
            )
            return _frame(
                self.station,
                "$RC"
                + "".join(
                    "1" if self.contacts.get(data[i : i + 5]) else "0" for i in range(0, len(data), 5)
                ),
            )
        m = re.fullmatch(r"#([RW])DD([0-9]{5})([0-9]{5})([0-9A-F]*)", command)
        check(m, "模拟端收到不支持的报文")
        start, end = int(m[2]), int(m[3])
        count = end - start + 1
        if m[1] == "R":
            check(not m[4] and 1 <= count <= MAX_READ, "读取范围错误")
            data = b"".join(self.words.get(i, 0).to_bytes(2, "little") for i in range(start, end + 1))
            return _frame(self.station, "$RD" + data.hex().upper())
        check(1 <= count <= MAX_WRITE, "写入范围错误")
        values = _decode(m[4], count)
        self.words.update(enumerate(values, start))
        return _frame(self.station, "$WD")


@dataclass(frozen=True)
class Target:
    read_dt: tuple[int, int] | None
    write_dt: tuple[int, int] | None = None
    station: int | str = 1
    host: str = ""
    port: int = 0
    udp: bool = False
    serial_port: str = ""
    baudrate: int = 19200
    data_bits: int = 8
    parity: str = "N"
    stop_bits: int = 1
    read_sd: tuple[int, int] | None = None
    contacts: tuple[str, ...] = ()
    cpu: bool = False
    simulate_write_r: tuple[str, ...] = ()
    serial_timeout: int = 2
    usb_test_dt: int | None = None
    backup_dir: Path | None = None
    usb_write: bool = False
    axis_family: str | None = None
    mode_control: bool = False
    watch: bool = False
    simulate_contacts: tuple[str, ...] = ()
    simulate_sd: tuple[int, int] | None = None
    usb_write_r: tuple[str, ...] = ()
    read_aux: tuple[str, ...] = ()
    simulate_aux: tuple[str, ...] = ()

    @property
    def mode(self):
        return (
            "serial" if self.serial_port else "udp" if self.udp else "tcp" if self.host else "simulation"
        )

    def __post_init__(self):
        _station_code(self.station)
        check(
            len(self.read_aux) <= 128
            and len(set(self.read_aux)) == len(self.read_aux)
            and all(
                AUX.fullmatch(k)
                and (self.mode == "simulation" or not k.startswith("I") or k in ("I0", "I1"))
                for k in self.read_aux
            ),
            "辅助字限 SV0..9999、EV0..9999、I0、I1，仿真另支持 I2..I9",
        )
        check(
            not self.simulate_aux
            or (
                self.mode == "simulation"
                and set(self.simulate_aux) <= set(self.read_aux)
                and len(set(self.simulate_aux)) == len(self.simulate_aux)
            ),
            "辅助字赋值仅限明确授权的模拟读取点",
        )
        if self.watch:
            check(
                self.read_dt or self.read_sd or self.contacts or self.read_aux,
                "--watch 需要明确的读取范围",
            )
        if self.mode_control:
            check(
                self.cpu
                and self.axis_family in (None, "FP-XH")
                and (self.mode == "simulation" or (self.serial_port and self.station == "EE"))
                and not self.write_dt
                and self.usb_test_dt is None
                and not self.simulate_write_r,
                "模式控制须独立启用 --cpu，仅限模拟或 FP-XH 32k EE 直连，不与数据写入共用",
            )
        check(self.station != "EE" or self.serial_port, "EE 仅限松下 PIDSX USB 一对一直连")
        check(
            type(self.serial_timeout) is int and 1 <= self.serial_timeout <= 10, "串口超时需为 1..10 秒"
        )
        if self.read_dt is None:
            check(
                self.cpu
                and (
                    self.serial_port
                    or (self.mode == "simulation" and self.axis_family == "FP0R" and self.read_sd)
                )
                and not self.write_dt,
                "须指定 DT 范围或启用串口 CPU 查询",
            )
        else:
            lo, hi = self.read_dt
            check(0 <= lo <= hi <= 99999, "请指定有效 DT 范围")
        if self.write_dt is not None:
            start, end = self.write_dt
            check(
                self.read_dt and self.read_dt[0] <= start <= end <= self.read_dt[1],
                "可写 DT 区间必须包含在可读区间中",
            )
        check(not self.udp or self.host, "UDP 须指定目标")
        if self.backup_dir is not None:
            check(
                (self.read_dt or self.usb_write_r)
                and self.cpu
                and self.mode in {"simulation", "serial"}
                and (not self.serial_port or self.station == "EE"),
                "DT 快照须授权 CPU 和 DT，限模拟或 PIDSX USB 直连",
            )
            root = Path(self.backup_dir)
            check(
                root.is_absolute()
                and not root.drive.startswith("\\\\")
                and root.is_dir()
                and root.resolve() == root,
                "快照目录必须是已存在的本地绝对目录，不能是链接",
            )
            object.__setattr__(self, "backup_dir", root)
        if self.usb_write:
            check(
                self.serial_port
                and self.station == "EE"
                and self.cpu
                and self.backup_dir
                and self.usb_test_dt is None
                and self.axis_family in (None, "FP-XH")
                and self.write_dt
                and self.write_dt[1] <= 32764
                and self.write_dt[1] - self.write_dt[0] < MAX_WRITE,
                "USB 写入仅限 FP-XH 台架单独授权的 1..8 个普通 DT 字，须指定 --backup-dir、--cpu 和 EE",
            )
        else:
            check(
                not (self.udp or self.serial_port) or not self.write_dt, "串口和 UDP 不支持 --write-dt"
            )
        if self.axis_family is not None:
            check(
                self.axis_family in ("FP0R", "FP-XH")
                and self.cpu
                and (self.read_sd if self.axis_family == "FP0R" else self.read_dt),
                "轴监控需 --cpu，FP0R 需 --read-sd，FP-XH 需 --read-dt",
            )
        if self.usb_test_dt is not None:
            point = self.usb_test_dt
            check(
                self.serial_port
                and self.station == "EE"
                and self.cpu
                and type(point) is int
                and 0 <= point <= 32764
                and self.read_dt == (point, point)
                and not self.read_sd
                and not self.contacts,
                "USB 测试只允许 EE 直连、--cpu 和单个同址 --read-dt，须先确认是空闲的非保持用户字",
            )
        if self.read_sd is not None:
            left, right = self.read_sd
            check(0 <= left <= right <= 99999, "请指定特殊 DT 的绝对编号范围")
            if self.write_dt:
                check(
                    self.write_dt[1] < left or self.write_dt[0] > right, "写入范围不能覆盖指定的特殊 DT"
                )
        normalized = tuple(_point(label) for label in self.contacts)
        if self.simulate_contacts or self.simulate_sd or self.usb_write_r or self.simulate_aux:
            from .memory_write import validate

            validate(self, normalized)
        if self.simulate_write_r:
            allowed = [_point(p) for p in self.simulate_write_r]
            check(
                self.mode == "simulation"
                and all(p.startswith("R") for p in allowed)
                and len(allowed) == len(set(allowed))
                and set(allowed) <= set(normalized),
                "模拟写入仅允许 --simulate 和 --contacts 中明确列出的 R 地址",
            )
        check(
            len(normalized) <= 256 and len(set(normalized)) == len(normalized), "触点重复或超过 256 个"
        )
        if self.serial_port:
            check(
                not self.host
                and not self.port
                and not self.udp
                and SERIAL_PORT.fullmatch(self.serial_port)
                and self.baudrate in (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)
                and self.parity in ("N", "E", "O")
                and self.data_bits in (7, 8)
                and self.stop_bits in (1, 2),
                "串口设备或通讯参数无效",
            )
        elif self.host:
            ip = ipaddress.IPv4Address(self.host)
            check(
                any(ip in network for network in LOCAL)
                and str(ip) == self.host
                and 1 <= self.port <= 65535,
                "仅支持明确指定的本机或私有 IPv4 地址和端口",
            )
        else:
            check(not self.port, "模拟模式不使用端口")

    def info(self):
        return dict(
            mode=self.mode,
            serial=dict(
                port=self.serial_port,
                baudrate=self.baudrate,
                data_bits=self.data_bits,
                parity=self.parity,
                stop_bits=self.stop_bits,
                timeout_seconds=self.serial_timeout,
            )
            if self.serial_port
            else None,
            read_sd=list(self.read_sd) if self.read_sd else None,
            contacts=list(self.contacts),
            simulate_write_r=list(self.simulate_write_r),
            simulate_write_contacts=list(self.simulate_contacts),
            simulate_write_sd=list(self.simulate_sd) if self.simulate_sd else None,
            usb_write_r=list(self.usb_write_r),
            read_aux=list(self.read_aux),
            simulate_write_aux=list(self.simulate_aux),
            cpu=self.cpu,
            station=self.station,
            addressing="usb_one_to_one" if self.station == "EE" else "numbered",
            host=self.host or None,
            port=self.port or None,
            read_dt=list(self.read_dt) if self.read_dt else None,
            write_dt=list(self.write_dt) if self.write_dt else None,
            usb_test_dt=self.usb_test_dt,
            backup_enabled=self.backup_dir is not None,
            usb_write=self.usb_write,
            axis_family=self.axis_family,
            mode_control=self.mode_control,
            watch=self.watch,
            max_read_words=MAX_READ if self.read_dt or self.read_sd else 0,
            max_range_words=MAX_BLOCK if self.read_dt or self.read_sd else 0,
            max_write_words=MAX_WRITE if self.write_dt else 0,
        )


class Monitor:
    def __init__(self, target):
        self.target = target
        self.lock = Lock()
        self.peer = _Simulator(target.station) if target.mode == "simulation" else None
        self.pending = None
        self._usb_plan = None
        self._channel = None

    @property
    def has_simulator(self):
        # A -m entry point and the imported module have distinct class identities.
        return self.target.mode == "simulation" and isinstance(self.peer, _Simulator)

    def _exchange(self, text):
        t = self.target
        frame = _frame(t.station, text)
        if self.peer:
            reply = self.peer(frame)
        elif self._channel is not None:
            reply = _serial_packet(self._channel, frame, t.serial_timeout)
        elif t.serial_port:
            reply = _serial(t, frame)
        else:
            reply = (_udp if t.udp else _tcp)(t.host, t.port, frame)
        return _parse(t.station, reply)

    def _range(self, start, count, write=False, special=False):
        limits = (
            self.target.write_dt if write else self.target.read_sd if special else self.target.read_dt
        )
        check(
            limits is not None,
            "未启用特殊 DT 监视" if special else "未启用写入" if write else "未启用 DT 读取",
        )
        check(
            type(start) is int
            and type(count) is int
            and 1 <= count <= (MAX_WRITE if write else MAX_READ)
            and limits[0] <= start <= start + count - 1 <= limits[1],
            "请求超出允许的 DT 范围或字数",
        )
        return f"{start:05d}{start + count - 1:05d}"

    def _read(self, start, count, special=False):
        # SD here is a UI alias for the model's special DT area. Never issue #SD (set data).
        response = self._exchange("#RDD" + self._range(start, count, special=special))
        check(response.startswith("$RD"), "返回的命令不是 RD")
        return _decode(response[3:], count)

    def cpu_status(self):
        check(self.target.cpu, "启动时未启用 CPU 状态读取")
        with self.lock:
            return dict(target=self.target.info(), **_status(self._exchange("#RT")))

    def contacts(self, points, samples=1, interval_ms=500):
        check(isinstance(points, list) and 1 <= len(points) <= 8, "每次读取 1..8 个触点")
        allowed = {_point(label) for label in self.target.contacts}
        labels = [_point(name) for name in points]
        check(len(set(labels)) == len(labels) and set(labels) <= allowed, "触点重复或未授权")
        check(type(samples) is int, "无效采样次数")
        if samples != 1:
            _sample_limits(samples, interval_ms)
        rows = []
        with self.lock:
            begin = time.monotonic()
            for i in range(samples):
                if i:
                    time.sleep(interval_ms / 1000)
                values = self._read_contacts(points)
                changed = [name for name in points if i and values[name] != rows[-1]["values"][name]]
                rows.append(
                    dict(
                        elapsed_ms=round(1000 * (time.monotonic() - begin)),
                        values=values,
                        changed=changed,
                    )
                )
        return dict(target=self.target.info(), samples=rows)

    def read(self, start, count):
        with self.lock:
            values = self._read(start, count)
            return dict(
                target=self.target.info(),
                start=start,
                values=values,
                int16=[v if v < 32768 else v - 65536 for v in values],
                hex_words=[f"{v:04X}" for v in values],
            )

    def sample(self, start, count, samples, interval_ms, *, special=False):
        if not special or samples != 1 or type(samples) is not int:
            _sample_limits(samples, interval_ms)
        rows = []
        with self.lock:
            begin = time.monotonic()
            for i in range(samples):
                if i:
                    time.sleep(interval_ms / 1000)
                values = self._read(start, count, special)
                changed = [start + j for j, x in enumerate(values) if i and rows[-1]["values"][j] != x]
                rows.append(
                    dict(
                        elapsed_ms=round(1000 * (time.monotonic() - begin)),
                        values=values,
                        changed_dt=changed,
                    )
                )
        return dict(
            target=self.target.info(), start=start, area="special_dt" if special else "dt", samples=rows
        )

    def read_range(self, start, count, area="DT"):
        check(
            area in ("DT", "SD")
            and type(start) is int
            and type(count) is int
            and 1 <= count <= MAX_BLOCK,
            "area 取 DT、SD，每次可读 1..1024 字",
        )
        parts = [(start + i, min(count - i, MAX_READ)) for i in range(0, count, MAX_READ)]
        for pos, size in parts:
            self._range(pos, size, special=area == "SD")
        with self.lock:
            begin = time.monotonic()
            values = []
            for pos, size in parts:
                values.extend(self._read(pos, size, area == "SD"))
            elapsed = round((time.monotonic() - begin) * 1000)
        return dict(
            target=self.target.info(),
            area=area,
            start=start,
            count=count,
            frames=len(parts),
            elapsed_ms=elapsed,
            atomic=False,
            values=values,
            int16=[v if v < 32768 else v - 65536 for v in values],
        )

    def _aux(self, name):
        check(name in self.target.read_aux and AUX.fullmatch(name), "未授权的辅助字")
        if name.startswith("I"):
            if name not in ("I0", "I1"):
                check(
                    self.has_simulator,
                    "设备只支持 IX、IY",
                )
                return self.peer.aux.get(name, 0)
            code = "RD"
            body = ("IX" if name == "I0" else "IY") + "0" * 9
        else:
            code = "RS" if name.startswith("SV") else "RK"
            body = f"{int(name[2:]):04d}" * 2
        response = self._exchange("#" + code + body)
        check(response.startswith("$" + code), "辅助字返回指令不符")
        return _decode(response[3:], 1)[0]

    def _groups(self, points):
        check(isinstance(points, list) and 1 <= len(points) <= 128, "请选择 1..128 个点")
        labels = []
        allowed = {_point(label) for label in self.target.contacts}
        words = {"DT": [], "SD": []}
        contacts = {}
        aux = []
        for name in points:
            check(isinstance(name, str) and len(name) <= 7, "点名无效")
            name = name.upper()
            if m := re.fullmatch(r"(DT|SD)(0|[1-9][0-9]{0,4})", name):
                pos = int(m[2])
                self._range(pos, 1, special=m[1] == "SD")
                words[m[1]].append(pos)
            elif AUX.fullmatch(name):
                check(name in self.target.read_aux, "辅助字未授权")
                aux.append(name)
            else:
                label = _point(name)
                check(label in allowed and label not in contacts, "触点重复或未授权")
                contacts[label] = name
            labels.append(name)
        check(len(labels) == len(set(labels)), "点名重复")
        groups = []
        for area, indices in words.items():
            for pos in sorted(indices):
                if (
                    not groups
                    or area != groups[-1][0]
                    or len(groups[-1][1]) >= MAX_READ
                    or pos != groups[-1][1][-1] + 1
                ):
                    groups.append((area, []))
                groups[-1][1].append(pos)
        for i in range(0, len(contacts), 8):
            groups.append(("RC", list(contacts.values())[i : i + 8]))
        groups.extend(("aux", [key]) for key in aux)
        return labels, groups

    def _indexed_words(self, operands, values):
        """Sample a previously authorized index, bounded DT, then the index again."""
        from .fpx_words import INDEXED, resolve, signed

        reads, words, registers = {}, {}, {}
        limits = self.target.read_dt
        for name in operands:
            key = INDEXED.fullmatch(name)[1]
            delta = signed(values[key], 16)
            item = reads[name] = dict(index=key, displacement=delta, address=None, value=None)
            try:
                address = resolve(name, {key: delta})
            except ValueError:
                item["status"] = "out_of_range"
                continue
            pos = int(address[2:])
            item["address"] = address
            if (
                not limits
                or not limits[0] <= pos <= limits[1]
                or (self.target.read_sd and self.target.read_sd[0] <= pos <= self.target.read_sd[1])
            ):
                item["status"] = "not_authorized"
                continue
            if address not in words:
                words[address] = self._read(pos, 1)[0]
            registers[key] = None
        for key in registers:
            registers[key] = self._aux(key)
        for item in reads.values():
            if "status" in item:
                continue
            key = item["index"]
            if values[key] != registers[key]:
                item["status"] = "index_changed"
            else:
                item.update(status="sampled", value=words[item["address"]])
        return reads, len(words) + len(registers)

    def trend(
        self,
        points,
        samples=3,
        interval_ms=500,
        include_csv=False,
        *,
        stop_when=None,
        stop_on_change=None,
        post_samples=0,
        condition=None,
        indexed=(),
    ):
        labels, groups = self._groups(points)
        check(type(samples) is int and type(include_csv) is bool, "采样参数错误")
        if samples != 1:
            _sample_limits(samples, interval_ms)
        extra = 0
        if indexed:
            from .fpx_words import INDEXED

            registers = set()
            for name in indexed:
                match = INDEXED.fullmatch(name)
                check(match and match[1] in labels, "变址需同时授权对应索引字")
                registers.add(match[1])
            extra = len(indexed) + len(registers)
        check((len(groups) + extra) * samples <= 256, "总请求超过 256 帧，请减少离散点或采样次数")
        # Validate before opening any transport. Only already selected points can trigger.
        predicates = {}
        if stop_when is not None:
            check(isinstance(stop_when, dict) and stop_when, "stop_when 必须包含条件")
            for point, value in stop_when.items():
                name = point.upper() if isinstance(point, str) else ""
                check(name in labels and name not in predicates, "条件点重复或未列入 points")
                if name.startswith(("DT", "SD")) or AUX.fullmatch(name):
                    check(type(value) is int and 0 <= value <= 65535, "字条件需为无符号字")
                else:
                    check(type(value) is bool, "触点条件需为布尔值")
                predicates[name] = value
        changes = []
        if stop_on_change is not None:
            check(
                isinstance(stop_on_change, list) and stop_on_change and samples >= 2,
                "变化触发需指定点名并至少采样两次",
            )
            for point in stop_on_change:
                name = point.upper() if isinstance(point, str) else ""
                check(name in labels and name not in changes, "变化点重复或未列入 points")
                changes.append(name)
        check(
            type(post_samples) is int
            and 0 <= post_samples < samples
            and (post_samples == 0 or predicates or changes or condition is not None),
            "触发后采样次数无效",
        )
        fired = None
        rows = []
        from .dt_snapshot import session

        with self.lock, session(self):
            begin = time.monotonic()
            for i in range(samples):
                if i:
                    time.sleep(interval_ms / 1000)
                start = round((time.monotonic() - begin) * 1000)
                values = {}
                for area, items in groups:
                    if area == "RC":
                        values.update(self._read_contacts(items))
                    elif area == "aux":
                        values[items[0]] = self._aux(items[0])
                    else:
                        data = self._read(items[0], len(items), area == "SD")
                        values.update((area + str(k), v) for k, v in zip(items, data, strict=True))
                dynamic, used = self._indexed_words(indexed, values) if indexed else ({}, 0)
                rows.append(
                    dict(
                        start_ms=start,
                        elapsed_ms=round((time.monotonic() - begin) * 1000),
                        values={n: values[n] for n in labels},
                        changed=[n for n in labels if i and rows[-1]["values"][n] != values[n]],
                    )
                )
                if indexed:
                    rows[-1].update(indexed_reads=dynamic, frames=len(groups) + used)
                if fired is None and (predicates or changes or condition is not None):
                    matched = all(values[n] == expected for n, expected in predicates.items())
                    if condition is not None:
                        matched = matched and condition(rows[-1]["values"], dynamic)
                    if matched and (not changes or any(n in changes for n in rows[-1]["changed"])):
                        fired = i + 1
                if fired is not None and len(rows) >= fired + post_samples:
                    break
        summary = {}
        for label in labels:
            seq = [r["values"][label] for r in rows]
            summary[label] = dict(
                min=min(seq),
                max=max(seq),
                last=seq[-1],
                changes=sum(label in r["changed"] for r in rows),
            )
        result = dict(
            target=self.target.info(),
            atomic=False,
            frames_per_sample=len(groups),
            samples=rows,
            summary=summary,
        )
        if indexed:
            result["frames_per_sample"] = None
            result["max_frames_per_sample"] = len(groups) + extra
        if changes or predicates or condition is not None:
            result["trigger"] = dict(
                sample=fired,
                matched=fired is not None,
                stop_when=predicates,
                stop_on_change=changes,
                post_requested=post_samples,
                post_captured=len(rows) - fired if fired else 0,
                sample_limit=samples,
                plc_paused=False,
            )
        if include_csv:
            # Labels were parsed above, so each field can contain only ASCII letters/digits.
            result["csv"] = (
                "\r\n".join(
                    [",".join(["start_ms", "elapsed_ms", *labels])]
                    + [
                        ",".join(
                            [
                                str(r["start_ms"]),
                                str(r["elapsed_ms"]),
                                *(str(int(r["values"][n])) for n in labels),
                            ]
                        )
                        for r in rows
                    ]
                )
                + "\r\n"
            )
        return result

    def _read_contacts(self, points):
        labels = [_point(name) for name in points]
        cmd = ("#RCS" if len(points) == 1 else "#RCP" + str(len(points))) + "".join(labels)
        data = self._exchange(cmd)
        check(re.fullmatch(r"\$RC[01]+", data) and len(data) == 3 + len(points), "触点应答错误")
        return {name: bit == "1" for name, bit in zip(points, data[3:], strict=True)}

    def simulate_relays(self, changes, plan_id=None):
        """Two-phase test with a fixed in-memory peer, never a wire transport."""
        with self.lock:
            plan, self.pending = self.pending, None
            peer = self.peer
            check(
                self.has_simulator and self.target.simulate_write_r,
                "未启用内部继电器模拟写入",
            )
            check(
                isinstance(changes, dict)
                and 1 <= len(changes) <= 8
                and all(type(v) is bool for v in changes.values()),
                "请提供 1..8 个布尔值",
            )
            permitted = {_point(p) for p in self.target.simulate_write_r}
            points = {_point(name): v for name, v in changes.items()}
            check(len(points) == len(changes) and points.keys() <= permitted, "地址重复或不在模拟许可内")
            keys = sorted(points)

            def exchange(body):
                return _parse(self.target.station, peer(_frame(self.target.station, body)))

            def read():
                answer = exchange("#RCP" + str(len(keys)) + "".join(keys))
                check(
                    re.fullmatch(r"\$RC[01]+", answer) and len(answer) == len(keys) + 3,
                    "模拟触点应答错误",
                )
                return dict(zip(keys, [v == "1" for v in answer[3:]], strict=True))

            before = read()
            summary = dict(
                mode="simulation", live_verified=False, area="R", before=before, requested=points
            )
            if plan_id is None:
                check(before != points, "模拟触点值未改变")
                key = secrets.token_hex(16)
                self.pending = (key, time.monotonic() + TTL, "R", before.copy(), points.copy())
                return summary | dict(written=False, plan_id=key, ttl_seconds=TTL)
            check(
                plan
                and (plan[0], *plan[2:]) == (plan_id, "R", before, points)
                and time.monotonic() < plan[1],
                "模拟写入计划无效、已过期或值已发生变化",
            )
            response = exchange("#WCP" + str(len(keys)) + "".join(k + str(int(points[k])) for k in keys))
            check(response == "$WC", "模拟 WCP 应答不符")
            actual = read()
            return summary | dict(written=True, actual=actual, verified=actual == points)

    def preview(self, start, values):
        with self.lock:
            if self.target.usb_write:
                from .dt_snapshot import prepare

                return prepare(self, start, values)
            return self._preview(start, values)

    def _preview(self, start, values, restoring=None):
        self.pending = None
        self._range(start, len(values), True)
        _words(values)
        before = self._read(start, len(values))
        check(before != values, "目标值与当前值相同，无需写入")
        key = secrets.token_hex(16)
        self.pending = (key, time.monotonic() + TTL, start, tuple(before), tuple(values), restoring)
        return dict(
            target=self.target.info(),
            plan_id=key,
            ttl_seconds=TTL,
            start=start,
            before=before,
            values=list(values),
            written=False,
        )

    def usb_test(self, plan_id=None):
        """A single fixed zero/one/zero test. No generic serial writes or reconnects."""
        with self.lock:
            target = self.target
            point = target.usb_test_dt
            check(point is not None, "未启用独立 USB 测试")
            plan, self._usb_plan = self._usb_plan, None
            if plan_id is not None:
                check(
                    plan and plan_id == plan[0] and time.monotonic() < plan[1],
                    "USB 测试计划无效、已使用或已过期",
                )
            area = self._range(point, 1)
            item = _direct_adapter(target.serial_port)
            identity = (getattr(item, "location", None), getattr(item, "serial_number", None))
            check(any(identity), "无法核对 USB 位置或设备标识，测试已取消")
            with _serial_connection(target) as conn:
                attached = _direct_adapter(target.serial_port)
                check(
                    identity
                    == (getattr(attached, "location", None), getattr(attached, "serial_number", None)),
                    "USB 设备已更换",
                )

                def exchange(command):
                    frame = _frame(target.station, command)
                    return _parse(target.station, _serial_packet(conn, frame, target.serial_timeout))

                def read_word():
                    reply = exchange("#RDD" + area)
                    check(reply.startswith("$RD"), "USB 测试读取应答不符")
                    return _decode(reply[3:], 1)[0]

                status = _status(exchange("#RT"))
                check(
                    status["model_code"] == "20"
                    and status["capacity_code"] == "32"
                    and not status["test_mode"]
                    and not status["self_diagnostic_code"]
                    and set(status["errors"]) <= {"battery", "battery_held"},
                    "目标 CPU 代码或诊断状态不满足 FP-XH 32k 台架测试条件",
                )
                if plan_id is not None:
                    check((identity, status) == plan[2:], "USB 设备、CPU 或状态已改变，未发送写入")
                check(read_word() == 0, "仅测试预先确认空闲且原值为零的 DT，未发送写入")
                result = dict(
                    target=target.info(), cpu=status, dt=point, before=0, test_value=1, restore_value=0
                )
                if plan_id is None:
                    key = secrets.token_hex(16)
                    self._usb_plan = (key, time.monotonic() + TTL, identity, status)
                    return result | dict(plan_id=key, ttl_seconds=TTL, written=False)
                check(time.monotonic() < plan[1], "USB 测试计划已过期，未发送写入")
                phase = "写入测试值"
                try:
                    check(exchange("#WDD" + area + _words([1])) == "$WD", "写入应答不符")
                    phase = "核对测试值"
                    actual = read_word()
                    check(actual == 1, "测试回读值不符")
                    # Never overwrite a third-party change detected before restoration.
                    phase = "恢复前复核"
                    check(read_word() == 1, "测试值已改变")
                    phase = "恢复原值"
                    check(exchange("#WDD" + area + _words([0])) == "$WD", "恢复应答不符")
                    phase = "核对原值"
                    final = read_word()
                    check(final == 0, "恢复回读值不符")
                except (ValueError, OSError) as exc:
                    raise RuntimeError(
                        f"DT{point} 在{phase}时异常，原值 0，测试值 1，恢复未确认。请先只读核对，禁止自动重试。"
                    ) from exc
                return result | dict(
                    written=True, actual=actual, final=final, restored=True, verified=True
                )

    def apply(self, plan_id, start, values):
        with self.lock:
            plan, self.pending = self.pending, None
            if self.target.usb_write:
                from .dt_snapshot import commit

                return commit(self, plan, plan_id, start, values)
            check(
                plan is not None
                and plan[0] == plan_id
                and plan[2] == start
                and plan[4] == tuple(values)
                and time.monotonic() < plan[1],
                "计划无效、已使用、已过期或参数已改变",
            )
            area = self._range(start, len(values), True)
            text = "#WDD" + area + _words(values)
            recovery = {}
            if plan[5]:
                from .dt_snapshot import _load, _origin, status

                snapshot = _load(self.target, plan[5])
                check(_origin(self.target, status(self)) == snapshot["origin"], "模拟 CPU 已变动")
                recovery = dict(restoring=plan[5], snapshot_count=len(snapshot["words"]))
            before = self._read(start, len(values))
            check(tuple(before) == plan[3], "写入前 DT 值已变动，未发送写入")
            try:
                check(self._exchange(text) == "$WD", "写入应答不符")
                actual = self._read(start, len(values))
            except (ValueError, OSError) as exc:
                raise RuntimeError(f"写入结果未确认，请先读取核对，禁止自动重试。{exc}") from exc
            if recovery:
                recovery.update(
                    restored=actual == values,
                    restored_range=[start, start + len(values) - 1] if actual == values else None,
                )
            return dict(
                target=self.target.info(),
                start=start,
                before=before,
                requested=list(values),
                actual=actual,
                acknowledged=True,
                verified=actual == values,
                **recovery,
            )


# The public FP-XH example linked in docs/mewtocol.md identifies this adapter,
# but does not establish that a given COM interface speaks MEWTOCOL-COM.
_PIDSX = re.compile(r"(?<![A-Z0-9])PIDSX[ _-]+PLC[ _-]+USB[ _-]*COM(?![A-Z0-9])", re.I)
_PIDSX_SERIAL = re.compile(r"^PIDSX[ _-]+PLC[ _-]+USB +to +serial +port\b", re.I)
_DRIVER = re.compile(r"(?<![A-Z0-9])PIDSX_PLC_USB(?![A-Z0-9_-])", re.I)
_VENDOR = re.compile(r"松下|(?<![A-Z0-9])(?:Panasonic|PIDSX)(?![A-Z0-9])", re.I)
_HW_ID = re.compile(r"\bVID_([0-9A-F]{4})&PID_([0-9A-F]{4})\b", re.I)
_USB_ID = re.compile(r"\bVID:PID=([0-9A-F]{4}):([0-9A-F]{4})\b", re.I)
_PRIVATE_SUFFIX = re.compile(
    r"\b(?:S/?N|SER|SERIAL(?:[ _-]*NUMBER)?|序列号)(?:\s*[:：=#_-]|\s+)|USB\\|\bVID[:_]",
    re.I,
)
_PROTOCOL_NOTE = "FPWIN 的 C-NET 编程连接成功不能证明该端口支持 MEWTOCOL-COM。"


def _serial_info(item, configured):
    serial = getattr(item, "serial_number", "") or ""

    def label(name):
        value = getattr(item, name, "") or ""
        # "serial port" is part of the driver name, but serial numbers are private.
        if _PIDSX_SERIAL.match(value):
            return "PIDSX PLC - USB to serial port"
        if serial:
            value = re.sub(re.escape(serial), "", value, flags=re.I)
        # Some drivers append the instance path or serial to a USB string.
        value = _PRIVATE_SUFFIX.split(value, maxsplit=1)[0]
        return " ".join(value.split())[:96]

    vendor, product = label("manufacturer"), label("product")
    labels = " ".join((vendor, product, label("description"), label("interface")))
    vid, pid = getattr(item, "vid", None), getattr(item, "pid", None)
    if vid is None and pid is None:
        hardware = getattr(item, "hwid", "") or ""
        if match := _HW_ID.search(hardware) or _USB_ID.search(hardware):
            vid, pid = (int(token, 16) for token in match.groups())
    usb_id = f"{vid:04X}:{pid:04X}" if vid is not None and pid is not None else None
    specific = bool(
        _PIDSX.search(labels) or _DRIVER.search(labels) or "PIDSX PLC - USB to serial port" in labels
    )
    text_match = bool(_VENDOR.search(labels))
    usb_match = usb_id == "0986:0320"
    evidence = []
    if usb_match:
        evidence.append("usb_0986_0320")
    if specific:
        evidence.append("pidsx_plc_usb")
    elif text_match:
        evidence.append("vendor_label")
    if usb_match and specific:
        level = "high"
    elif usb_match or specific:
        level = "medium"
    else:
        level = "low" if text_match else "none"
    return dict(
        port=item.device,
        manufacturer=vendor,
        product=product,
        usb_vid=vid,
        usb_pid=pid,
        usb_id=usb_id,
        configured=item.device == configured,
        panasonic_label=text_match,
        adapter_match=level,
        evidence=evidence,
    )


def serial_inventory(configured=""):
    """Enumerate local interfaces without opening them or exposing USB serials."""
    from serial.tools import list_ports

    try:
        ports = [
            _serial_info(item, configured)
            for item in list_ports.comports()
            if SERIAL_PORT.fullmatch(item.device)
        ]
    except OSError:
        return dict(
            ports=[],
            opened=False,
            configured_port=configured or None,
            configured_present=None,
            enumeration_ok=False,
            note="本机串口枚举失败，无法判断配置端口是否存在。请核对驱动和设备枚举权限。",
        )
    ports.sort(key=lambda item: item["port"])
    present = any(item["configured"] for item in ports) if configured else None
    note = "仅枚举本机接口，匹配等级只表示适配器标识的证据强弱。" + _PROTOCOL_NOTE
    if present is False:
        note = "本次枚举未找到配置端口，请核对端口号、USB 连接和驱动。不会自动改用其他端口。" + note
    return dict(
        ports=ports,
        opened=False,
        configured_port=configured or None,
        configured_present=present,
        enumeration_ok=True,
        note=note,
    )


class _AdapterError(ValueError):
    pass


def _direct_adapter(port):
    from serial.tools import list_ports

    devices = [p for p in list_ports.comports() if p.device == port]
    if len(devices) != 1 or _serial_info(devices[0], port)["adapter_match"] != "high":
        raise _AdapterError("EE 需要指定端口同时匹配松下 PIDSX USB 驱动和 0986:0320")
    return devices[0]


def _probe_failure(target, exc):
    """Expose fixed messages only. Driver exceptions may include private USB identifiers."""
    if isinstance(exc, _AdapterError):
        return "adapter_mismatch", str(exc), "用 list_mewtocol_ports 核对指定端口。未打开串口。"
    if isinstance(exc, _ReplyError):
        actions = {
            "invalid_frame": "核对目标使用的协议及单帧格式。",
            "wrong_station": "核对启动站号与目标站号，检查总线上是否有其他主站或错站应答。",
            "bcc_mismatch": "核对通信参数、线路质量和帧校验设置。",
            "station_error": "按机型手册核对返回码及所选读命令的支持范围。",
        }
        return exc.reason, str(exc), actions[exc.reason]
    if isinstance(exc, ValueError):
        return "invalid_reply", "应答命令或数据格式不符", "核对设备协议和所选读命令的应答格式。"
    if isinstance(exc, TimeoutError) or type(exc).__name__ == "SerialTimeoutException":
        if target.serial_port:
            action = "核对站号、波特率、数据位、校验位和停止位。" + _PROTOCOL_NOTE
            if target.station != "EE":
                action += "若为松下 PIDSX USB 一对一直连，请核对 Pro7 主站设置，可显式选用 --station EE。未自动换站。"
        elif target.host:
            action = "核对指定地址、端口、TCP 或 UDP 模式、站号和响应时限。"
        else:
            action = "检查模拟对端的应答设置。"
        return "timeout", "未在时限内完成读取", action
    if target.serial_port:
        # pySerial on Windows may wrap the original exception in SerialException.
        if (
            isinstance(exc, FileNotFoundError)
            or exc.errno in (errno.ENOENT, errno.ENODEV)
            or "FileNotFoundError" in str(exc)
        ):
            return (
                "port_missing",
                "找不到指定串口",
                "用 list_mewtocol_ports 核对配置端口、USB 连接及驱动。",
            )
        if (
            isinstance(exc, PermissionError)
            or exc.errno in (errno.EACCES, errno.EBUSY)
            or "PermissionError" in str(exc)
        ):
            return "port_access", "串口无法访问", "检查本机权限及其他程序是否占用了该端口。"
        return "serial_io", "串口通信失败", "核对串口驱动、设备连接和通信参数。"
    if isinstance(exc, ConnectionRefusedError):
        return "connection_refused", "目标拒绝连接", "核对指定的服务端口和传输模式。"
    if isinstance(exc, ConnectionError):
        return "connection_lost", "连接中断", "核对目标服务状态和连接设置。"
    return "io_error", "通信接口异常", "核对本次启动的目标和连接设置。"


def probe(monitor):
    """Exactly one authorized read to the target fixed at startup. No scans or retries."""
    target = monitor.target
    started = time.monotonic()
    mode = "cpu" if target.cpu else "dt"
    result = dict(target=target.info(), method=mode, simulated=target.mode == "simulation")
    try:
        if target.cpu:
            monitor.cpu_status()
        else:
            monitor.read(target.read_dt[0], 1)
        result.update(responded=True, protocol_reply=True, reason="ok")
    except (ValueError, OSError) as exc:
        reason, message, action = _probe_failure(target, exc)
        result.update(
            responded=False,
            protocol_reply=reason == "station_error",
            reason=reason,
            error=message,
            error_type="ValueError" if isinstance(exc, _ReplyError) else type(exc).__name__,
            action=action,
        )
        if isinstance(exc, _ReplyError) and exc.code:
            result["station_error_code"] = exc.code
    return result | dict(elapsed_ms=round((time.monotonic() - started) * 1000, 2))


_CAPTURE_CONTACT = r"(?:[XYRL][0-9]{3}[0-9A-F]|[TC][0-9]{4})"


def _read_shape(command, frame_limit):
    """Describe the expected response to an offline read, without dispatching it."""
    if command == "#RT":
        return "RT", 1, "status", "RT"
    if re.fullmatch(r"#RDI[XY]0{9}", command):
        return "RD", 1, "words", command[1:5]
    if m := re.fullmatch(r"#(RS|RK)([0-9]{4})([0-9]{4})", command):
        count = int(m[3]) - int(m[2]) + 1
        if count >= 1 and 9 + 4 * count <= frame_limit:
            return m[1], count, "words", m[1]
    if (m := re.fullmatch(r"#RD[DLF]([0-9]{5})([0-9]{5})", command)) or (
        m := re.fullmatch(r"#RCC[XYRLTC]([0-9]{4})([0-9]{4})", command)
    ):
        count = int(m[2]) - int(m[1]) + 1
        # Header + station + $ + response code + BCC + CR occupy 9 bytes.
        if count >= 1 and 9 + 4 * count <= frame_limit:
            return command[1:3], count, "words", command[1:4]
    if re.fullmatch(r"#RCS" + _CAPTURE_CONTACT, command):
        return "RC", 1, "bits", "RCS"
    if m := re.fullmatch(r"#RCP([1-8])(" + _CAPTURE_CONTACT + r"{1,8})", command):
        if len(m[2]) == int(m[1]) * 5:
            return "RC", int(m[1]), "bits", "RCP"
    return None


def _capture_reply(station, header, first, continuations):
    """WUME-MEWCP-03 §1.2. Check the interleaved host acknowledgements too."""
    if not continuations:
        return _parse_frame(station, first.encode("ascii"), header)

    def part(raw, more):
        if (
            not isinstance(raw, str)
            or not raw.isascii()
            or len(raw) > CAPTURE_LIMITS[header]
            or raw.endswith("&\r") != more
        ):
            raise _ReplyError("invalid_continuation", "分帧长度或结束标志不符")
        # '&' follows the BCC and is outside the parity range. A request for the
        # next frame has only header, station, BCC, delimiter and terminator.
        packet = (raw[:-2] + "\r" if more else raw).encode("ascii")
        return _checked_text(station, packet, header, 6)

    parts = [part(first, True)]
    if not re.fullmatch(r"\$(RD|RC)[0-9A-F]+", parts[0]):
        raise _ReplyError("invalid_continuation", "分帧首帧应包含读应答码和数据")
    for index, pair in enumerate(continuations, 1):
        if (
            not isinstance(pair, dict)
            or set(pair) != {"request", "reply"}
            or part(pair["request"], True)
        ):
            raise _ReplyError("invalid_continuation", "缺少合法的继续发送请求")
        payload = part(pair["reply"], index < len(continuations))
        if not re.fullmatch(r"[0-9A-F]+", payload):
            raise _ReplyError("invalid_continuation", "续帧只应包含非空数据")
        parts.append(payload)
    return "".join(parts)


def identify_protocol(station, connection_label="", request="", reply="", continuations=None):
    """Distinguish an IDE connection label from evidence in a recorded read transaction."""
    check(len(connection_label) <= 128, "连接标签过长")
    label = connection_label.strip().upper()
    cnet = bool(re.fullmatch(r"C[- ]?NET(?:\s*\([^()\r\n]*\))?", label))
    out = dict(
        source="offline_capture",
        opened=False,
        station=station,
        connection_label="C-NET" if cnet else "unknown",
        protocol="unknown",
        protocol_reply=False,
        read_succeeded=False,
        live_verified=False,
    )
    if continuations is None:
        continuations = []
    if not isinstance(continuations, list) or len(continuations) >= MAX_CAPTURE_FRAMES:
        return out | dict(reason="invalid_continuation")
    if not request:
        return out | dict(
            reason="missing_request" if reply or continuations else "label_only" if label else "no_data"
        )
    header = request[:1]
    if header not in CAPTURE_LIMITS:
        return out | dict(reason="invalid_frame", failed_frame="request")
    for name, raw in (("request", request), ("reply", reply)):
        if not raw:
            return out | dict(reason="missing_reply")
        if len(raw) > CAPTURE_LIMITS[header] or not raw.isascii():
            return out | dict(reason="invalid_frame", failed_frame=name)
        try:
            body = (
                _parse_frame(station, raw.encode("ascii"), header)
                if name == "request"
                else _capture_reply(station, header, raw, continuations)
            )
        except _ReplyError as exc:
            if name == "reply" and exc.code is not None:
                return out | dict(
                    reason="station_error",
                    protocol="MEWTOCOL-COM",
                    protocol_reply=True,
                    station_error_code=exc.code,
                )
            reason = "invalid_request" if exc.code is not None else exc.reason
            return out | dict(reason=reason, failed_frame=name)
        if name == "request":
            frames = 1 + len(continuations)
            shape = _read_shape(body, CAPTURE_LIMITS[header] * frames)
            if not shape:
                return out | dict(reason="unsupported_request")
            command, count, unit, operation = shape
            if continuations and unit != "words":
                return out | dict(reason="unsupported_request")
            out.update(command=command, count=count, unit=unit, operation=operation, header=header)
        else:
            if not body.startswith("$" + command):
                return out | dict(reason="wrong_command")
            try:
                if unit == "status":
                    _status(body)
                elif unit == "words":
                    _decode(body[3:], count)
                else:
                    check(re.fullmatch(r"[01]+", body[3:]) and len(body) == count + 3, "触点应答错误")
            except ValueError:
                return out | dict(reason="invalid_payload")
    return out | dict(
        reason="ok",
        protocol="MEWTOCOL-COM",
        protocol_reply=True,
        read_succeeded=True,
        response_frames=frames,
    )


def _capture_session(station, label, chunks):
    """Reassemble passive, ordered half-duplex logs. Never send, echo or infer opaque data."""
    check(isinstance(chunks, list) and 1 <= len(chunks) <= 512, "需要 1..512 条带方向的十六进制片段")
    frames = []
    direction = None
    buf = bytearray()
    total = 0

    def flush(complete):
        if not buf:
            return
        check(len(frames) < 256, "最多分析 256 帧")
        frames.append((direction, buf.decode("ascii") if complete and buf.isascii() else None))
        buf.clear()

    for chunk in chunks:
        check(
            isinstance(chunk, dict)
            and chunk.keys() == {"direction", "hex"}
            and chunk["direction"] in ("tx", "rx")
            and isinstance(chunk["hex"], str)
            and len(chunk["hex"]) <= 32768,
            "片段需含 direction=tx/rx 和 hex",
        )
        raw = bytes.fromhex(chunk["hex"])
        total += len(raw)
        check(raw and total <= 65536, "片段不得为空，抓取总量不超过 65536 字节")
        if direction != chunk["direction"]:
            flush(False)
            direction = chunk["direction"]
        for byte in raw:
            buf.append(byte)
            if byte == 13:
                flush(True)
    flush(False)
    items = []
    i = 0
    while i < len(frames):
        start = i
        d, request = frames[i]
        i += 1
        if d != "tx" or request is None:
            item = dict(reason="unpaired_reply" if d == "rx" else "opaque_or_incomplete")
        elif i == len(frames) or frames[i][0] != "rx":
            item = dict(reason="missing_reply")
        else:
            reply = frames[i][1]
            i += 1
            current = reply
            extra = []
            while (
                current
                and current.endswith("&\r")
                and i + 1 < len(frames)
                and frames[i][0] == "tx"
                and frames[i + 1][0] == "rx"
            ):
                ack = frames[i][1]
                if not ack or not ack.endswith("&\r"):
                    break
                current = frames[i + 1][1]
                extra.append(dict(request=ack, reply=current))
                i += 2
            if reply is None or current is None:
                item = dict(reason="opaque_or_incomplete")
            else:
                detail = identify_protocol(station, label, request, reply, extra)
                item = {
                    k: detail[k]
                    for k in (
                        "reason",
                        "operation",
                        "protocol_reply",
                        "read_succeeded",
                        "response_frames",
                        "station_error_code",
                    )
                    if k in detail
                }
        items.append(dict(first_frame=start + 1, frames=i - start, **item))
    matched = sum(x.get("protocol_reply", False) for x in items)
    return dict(
        source="offline_capture_session",
        connection_label=identify_protocol(station, label)["connection_label"],
        station=station,
        opened=False,
        live_verified=False,
        cnet_programming_verified=False,
        frames=len(frames),
        bytes=total,
        transactions=items,
        confirmed_mewtocol=matched,
        successful_reads=sum(x.get("read_succeeded", False) for x in items),
        unconfirmed=len(items) - matched,
        note="仅核对已有读报文。未确认片段不推断为 C-NET 编程协议，不回放或返回报文内容。",
    )


def create_server(target):
    from mcp.types import ToolAnnotations

    from . import versioned_server

    monitor = Monitor(target)
    app = versioned_server(
        "fpwin-mewtocol",
        log_level="WARNING",
        instructions=(
            "独立的 MEWTOCOL-COM 工具。先查询模式和范围，按授权监视 CPU、R/X/Y、特殊 DT 和普通 DT。模拟值不可视为现场读数。"
            "写入前须展示目标、原值、目标值并取得明确确认。计划一次有效。超时、错帧或回读不一致时禁止自动重试。"
            "仅在明确启用台架模式控制时允许 PROG 和短时 RUN，必须先取得针对本次计划的确认。"
            "不接受原始命令、程序下载及 I/O 强制。"
        ),
    )
    read = ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, openWorldHint=target.mode != "simulation"
    )

    @app.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def get_mewtocol_status() -> dict[str, object]:
        """返回启动时限定的目标、模式、DT 区间、触点及 CPU 查询权限，不向目标发报。"""
        return target.info()

    @app.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def identify_panasonic_protocol(
        connection_label: str = "",
        request: str = "",
        reply: str = "",
        continuations: list[dict[str, str]] | None = None,
        chunks: list[dict[str, str]] | None = None,
    ) -> dict[str, object]:
        """离线区分 C-NET 标签和 MEWTOCOL-COM。传入已记录的 RT、RDD/RDL/RDF、RCS/RCP/RCC 读请求及首帧应答，% 或 < 帧头，含 BCC 和结尾 CR。按字分帧时在 continuations 顺序传入每组后续 request 和 reply，含原始 & 分隔符，总计最多 64 帧应答。也可单独传 chunks=[{"direction":"tx","hex":"..."},{"direction":"rx","hex":"..."}] 重组串口分片。按启动站号核对，不发报、不返回读数。"""
        if chunks is not None:
            check(not request and not reply and continuations is None, "分片输入不能混用单次报文参数")
            return _capture_session(target.station, connection_label, chunks)
        return identify_protocol(target.station, connection_label, request, reply, continuations)

    @app.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def list_mewtocol_ports() -> dict[str, object]:
        """仅枚举本机 COM、USB 串口。返回配置端口是否存在、PIDSX 适配器匹配证据。不会打开串口，不能由此确认 MEWTOCOL-COM 可用。"""
        return serial_inventory(target.serial_port)

    @app.tool(annotations=read)
    def probe_mewtocol_target() -> dict[str, object]:
        """仅对启动目标执行一次只读请求。优先 CPU 状态，否则读取授权区首个 DT。返回读成功标志、协议应答、耗时与失败处置，不返回读数。"""
        return probe(monitor)

    if target.read_dt:

        @app.tool(annotations=read)
        def read_mewtocol_dt(start: StrictInt, count: StrictInt = 1) -> dict[str, object]:
            """从 start 对应的 DT 编号起读取连续 1 至 16 字，返回无符号、有符号和十六进制。"""
            return monitor.read(start, count)

        @app.tool(annotations=read)
        def monitor_mewtocol_dt(
            start: StrictInt, count: StrictInt = 1, samples: StrictInt = 3, interval_ms: StrictInt = 500
        ) -> dict[str, object]:
            """有限次数采样，返回各次实际时间和发生变化的 DT 编号。累计间隔最多 10 秒。"""
            return monitor.sample(start, count, samples, interval_ms)

    if target.read_dt or target.read_sd:

        @app.tool(annotations=read)
        def read_mewtocol_range(
            start: StrictInt, count: StrictInt, area: str = "DT"
        ) -> dict[str, object]:
            """在已授权 DT 或 SD 绝对编号范围内分帧连续读取 1..1024 字。每帧至多 16 字，跨帧不保证同一扫描。"""
            return monitor.read_range(start, count, area)

    if target.read_dt or target.read_sd or target.contacts or target.read_aux:

        @app.tool(annotations=read)
        def monitor_mewtocol_points(
            points: list[str],
            samples: StrictInt = 3,
            interval_ms: StrictInt = 500,
            include_csv: bool = False,
            stop_when: dict[str, StrictBool | StrictInt] | None = None,
            stop_on_change: list[str] | None = None,
            post_samples: StrictInt = 0,
        ) -> dict[str, object]:
            """联合轮询 1..128 个授权点，最多 20 次和 256 帧，可返回 CSV。可选 stop_when 如 {"DT100":1,"X0":true} 要求全部相等，stop_on_change 中任一点变化。两种条件同时给出时均须满足。命中后再采 post_samples 次，总数不超过 samples。trigger.sample 从 1 开始。只停止采样，PLC 继续运行。跨帧非原子，可能漏掉短脉冲。"""
            return monitor.trend(
                points,
                samples,
                interval_ms,
                include_csv,
                stop_when=stop_when,
                stop_on_change=stop_on_change,
                post_samples=post_samples,
            )

    if target.cpu:

        @app.tool(annotations=read)
        def read_mewtocol_cpu() -> dict[str, object]:
            """读取 RT 状态，包括 RUN/PROG、测试模式、错误位及自诊断码。版本、容量等保留原始代码。"""
            return monitor.cpu_status()

    if target.contacts:

        @app.tool(annotations=read)
        def monitor_mewtocol_contacts(
            points: list[str], samples: StrictInt = 1, interval_ms: StrictInt = 500
        ) -> dict[str, object]:
            """读启动时授权的 1..8 个 R、X、Y、L、T、C 触点。默认单次，2..20 次时列出每次变动点。"""
            return monitor.contacts(points, samples, interval_ms)

    if target.read_sd:

        @app.tool(annotations=read)
        def monitor_mewtocol_sd(
            start: StrictInt, count: StrictInt = 1, samples: StrictInt = 1, interval_ms: StrictInt = 500
        ) -> dict[str, object]:
            """只读特殊数据寄存器。使用该机型的绝对 DT 编号和 RD 命令，单次或限次采样。"""
            return monitor.sample(start, count, samples, interval_ms, special=True)

    if target.simulate_write_r:

        @app.tool(
            annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
        )
        def preview_simulated_relays(changes: dict[str, StrictBool]) -> dict[str, object]:
            """仅内存模拟。预览 1..8 个启动时列出的 R 地址，生成一次性计划，替代任何旧计划。"""
            return monitor.simulate_relays(changes)

        @app.tool(
            annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
        )
        def apply_simulated_relays(changes: dict[str, StrictBool], plan_id: str) -> dict[str, object]:
            """仅在内存模拟器内按计划修改 R 值并回读，无串口和网络操作。"""
            return monitor.simulate_relays(changes, plan_id)

    if target.simulate_contacts or target.simulate_sd or target.usb_write_r or target.simulate_aux:
        from .memory_write import register as register_memory

        register_memory(app, monitor)

    if target.usb_test_dt is not None:

        @app.tool(
            annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
        )
        def preview_usb_dt_test() -> dict[str, object]:
            """只读核对一个启动时选定的空闲非保持 DT 和 CPU 状态，生成 60 秒单次计划。原值必须为 0。"""
            return monitor.usb_test()

        @app.tool(
            annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)
        )
        def apply_usb_dt_test(plan_id: str) -> dict[str, object]:
            """仅限已明确授权的隔离台架。复核设备和原值，写 1、回读、复核、恢复 0 并再读。只看 verified 和 restored，异常时禁止重试。"""
            return monitor.usb_test(plan_id)

    if target.write_dt:

        @app.tool(
            annotations=ToolAnnotations(
                readOnlyHint=False, destructiveHint=False, openWorldHint=target.mode != "simulation"
            )
        )
        def preview_mewtocol_write(start: StrictInt, values: list[StrictInt]) -> dict[str, object]:
            """先读取现值，生成 60 秒有效的一次性计划。仅支持 1 至 8 个 0..65535 的 DT 字。替代上次计划。"""
            return monitor.preview(start, values)

        @app.tool(
            annotations=ToolAnnotations(
                readOnlyHint=False, destructiveHint=True, openWorldHint=target.mode != "simulation"
            )
        )
        def apply_mewtocol_write(
            plan_id: str, start: StrictInt, values: list[StrictInt]
        ) -> dict[str, object]:
            """仅在用户明确同意目标和数值后执行。复查原值，发送一次并回读。以 verified 为准，禁止自动重试。"""
            return monitor.apply(plan_id, start, values)

    if target.backup_dir and target.read_dt:
        from .dt_recovery import register as register_recovery
        from .dt_snapshot import register

        register(app, monitor, read)
        register_recovery(app, monitor, read)
    if target.axis_family:
        from .axis_monitor import register as register_axis_monitor

        register_axis_monitor(app, monitor, read)
    if target.mode_control:
        from .bench_mode import register as register_mode

        register_mode(app, monitor, read)
    if target.watch:
        from .ladder_watch import register as register_watch

        register_watch(app, monitor, read)
    return app


def _interval(value):
    match = re.fullmatch(r"([0-9]{1,5}):([0-9]{1,5})", value)
    if not match or int(match[1]) > int(match[2]):
        raise argparse.ArgumentTypeError("请使用起止编号，例如 100:115")
    return int(match[1]), int(match[2])


def _unit(value):
    if value.upper() == "EE":
        return "EE"
    if re.fullmatch(r"[0-9]{1,2}", value):
        return int(value)
    raise argparse.ArgumentTypeError("请输入 1..32 或一对一直连地址 EE")


def parse_target(argv=None):
    parser = argparse.ArgumentParser(
        description="独立 MEWTOCOL-COM DT 会话，默认不写入", allow_abbrev=False
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulate", action="store_true", help="纯内存模拟，不使用网络")
    mode.add_argument("--host", help="固定的私有 IPv4 或回环地址")
    mode.add_argument("--serial", help="固定的 COM 端口或 /dev/ttyUSB 等本地串口")
    parser.add_argument("--baudrate", type=int)
    parser.add_argument("--data-bits", type=int, choices=(7, 8))
    parser.add_argument("--parity", choices=("N", "E", "O"))
    parser.add_argument("--stop-bits", type=int, choices=(1, 2))
    parser.add_argument("--serial-timeout", type=int, help="串口应答期限，1..10 秒，默认 2 秒")
    parser.add_argument("--udp", action="store_true")
    parser.add_argument("--read-sd", type=_interval, help="机型手册指定的特殊 DT 绝对编号范围")
    parser.add_argument("--read-aux", nargs="+", help="逐点读取 I0、I1、SV、EV，模拟另支持 I2..I9")
    parser.add_argument("--simulate-write-aux", nargs="+", help="只在模拟器给选定的 I、SV、EV 初值")
    parser.add_argument("--contacts", nargs="+", help="仅读指定的 R、X、Y、L、T、C 触点")
    parser.add_argument("--simulate-write-contacts", nargs="+", help="仅模拟，授权指定触点的离线赋值")
    parser.add_argument("--simulate-write-sd", type=_interval, help="仅模拟，特殊 DT 的绝对编号子区间")
    parser.add_argument(
        "--usb-write-r", nargs="+", help="仅隔离 FP-XH 32k 直连台架 PROG 模式的普通 R 点"
    )
    parser.add_argument("--cpu", action="store_true", help="允许 RT 查询")
    parser.add_argument("--watch", action="store_true", help="在授权读取范围内监视变量和 GR7 网络")
    parser.add_argument(
        "--mode-control", action="store_true", help="仅隔离台架，允许预检后停止或短时 RUN 并自动尝试停止"
    )
    parser.add_argument("--port", type=int)
    parser.add_argument(
        "--station", type=_unit, help="数字站号 1..32，松下 PIDSX USB 一对一直连可明确选择 EE"
    )
    parser.add_argument("--read-dt", type=_interval)
    write = parser.add_mutually_exclusive_group()
    write.add_argument("--write-dt", type=_interval)
    write.add_argument(
        "--usb-write-dt",
        type=_interval,
        help="隔离台架 FP-XH 32k 专用，最多八个明确授权的 DT 字，须启用快照",
    )
    parser.add_argument("--backup-dir", type=Path, help="本机已有的 DT 快照目录，须为绝对路径")
    parser.add_argument(
        "--axis-family", choices=("FP0R", "FP-XH"), help="按机型监视已经授权的脉冲计数和反馈点"
    )
    parser.add_argument(
        "--usb-test-dt", type=int, help="仅 FP-XH 32k USB 隔离台架。授权空闲非保持 DT 单字 0→1→0 测试"
    )
    parser.add_argument(
        "--simulate-write-r",
        nargs="+",
        help="只在内存仿真中允许指定的 R 触点写入，需同时列入 --contacts",
    )
    args = parser.parse_args(argv)
    serial_options = (args.baudrate, args.data_bits, args.parity, args.stop_bits)
    if not args.serial and any(x is not None for x in (*serial_options, args.serial_timeout)):
        parser.error("串口参数只能用于 --serial")
    if args.serial is not None:
        if (
            not args.serial
            or args.port is not None
            or args.udp
            or args.station is None
            or not (args.read_dt or args.cpu)
            or None in serial_options
        ):
            parser.error("串口需明确指定站号、波特率、数据位、校验和停止位，并授权 --read-dt 或 --cpu")
    elif args.simulate:
        if args.port is not None or args.udp:
            parser.error("模拟模式不使用端口")
    elif not args.host or not args.port or args.station is None or not args.read_dt:
        parser.error("TCP/UDP 模式须显式指定 --host、--port、--station 和 --read-dt")
    try:
        return Target(
            (100, 115)
            if args.simulate and not args.read_dt and args.axis_family != "FP0R"
            else args.read_dt,
            args.write_dt or args.usb_write_dt,
            1 if args.station is None else args.station,
            args.host or "",
            args.port or 0,
            udp=args.udp,
            serial_port=args.serial or "",
            baudrate=args.baudrate if args.serial else 19200,
            data_bits=args.data_bits or 8,
            parity=args.parity or "N",
            stop_bits=args.stop_bits or 1,
            serial_timeout=2 if args.serial_timeout is None else args.serial_timeout,
            usb_test_dt=args.usb_test_dt,
            usb_write=args.usb_write_dt is not None,
            backup_dir=args.backup_dir,
            axis_family=args.axis_family,
            read_sd=args.read_sd,
            contacts=tuple(args.contacts or ()),
            simulate_write_r=tuple(args.simulate_write_r or ()),
            simulate_contacts=tuple(args.simulate_write_contacts or ()),
            simulate_sd=args.simulate_write_sd,
            usb_write_r=tuple(args.usb_write_r or ()),
            read_aux=tuple(args.read_aux or ()),
            simulate_aux=tuple(args.simulate_write_aux or ()),
            cpu=args.cpu,
            mode_control=args.mode_control,
            watch=args.watch,
        )
    except ValueError as exc:
        parser.error(str(exc))


def main():
    create_server(parse_target()).run(transport="stdio")


if __name__ == "__main__":
    main()
