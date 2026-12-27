"""Opt-in MEWTOCOL-COM. WUME-MEWCP-03 §§1.1–2, 1.3.1–3, 1.3.7–8, 1.3.18."""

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
from threading import Lock

from pydantic import StrictInt

from .project import check

MAX_FRAME = 118
CAPTURE_LIMITS = {"%": MAX_FRAME, "<": 2048}
MAX_CAPTURE_FRAMES = 64
MAX_READ = 16
MAX_BLOCK = 1024
MAX_WRITE = 8
TTL = 60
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


def _frame(station, text):
    check(type(station) is int and 1 <= station <= 32, "站号需为 1..32")
    data = f"%{station:02d}{text}".encode("ascii")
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
    if packet[:1] != header.encode("ascii") or not re.fullmatch(rb"[0-9]{2}", packet[1:3]):
        raise _ReplyError("invalid_frame", "MEWTOCOL 帧头不符")
    if packet[1:3] != f"{station:02d}".encode("ascii"):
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


def _serial(target, packet):
    import serial

    with serial.Serial(
        port=target.serial_port,
        baudrate=target.baudrate,
        bytesize=target.data_bits,
        parity=target.parity,
        stopbits=target.stop_bits,
        timeout=2.0,
        write_timeout=2.0,
    ) as conn:
        check(conn.write(packet) == len(packet), "串口请求不完整")
        # Bound the entire response, not just a single byte of a fragmented response.
        deadline = time.monotonic() + 2.0
        data = bytearray()
        while not data.endswith(b"\r"):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("串口响应超时")
            conn.timeout = remaining
            part = conn.read(1)
            if not part:
                raise TimeoutError("串口响应超时")
            data += part
            check(len(data) <= MAX_FRAME, "串口响应过长")
        return bytes(data)


def _point(label):
    match = (
        re.fullmatch(r"([RXY])([0-9]{0,3})([0-9A-F])", label.upper()) if isinstance(label, str) else None
    )
    check(match, "触点须用松下地址，例如 X0、Y10、R12F")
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
        self.contacts = {}
        self.cpu = "2015328100000000"

    def __call__(self, packet):
        command = _parse(self.station, packet)
        if command == "#RT":
            return _frame(self.station, "$RT" + self.cpu)
        if command.startswith(("#RCS", "#RCP")):
            count = 1 if command[3] == "S" else int(command[4])
            data = command[4:] if command[3] == "S" else command[5:]
            check(
                1 <= count <= 8
                and len(data) == count * 5
                and re.fullmatch(r"(?:[RXY][0-9]{3}[0-9A-F])+", data),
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
    read_dt: tuple[int, int]
    write_dt: tuple[int, int] | None = None
    station: int = 1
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

    @property
    def mode(self):
        return (
            "serial" if self.serial_port else "udp" if self.udp else "tcp" if self.host else "simulation"
        )

    def __post_init__(self):
        check(type(self.station) is int and 1 <= self.station <= 32, "站号需为 1..32")
        lo, hi = self.read_dt
        check(0 <= lo <= hi <= 99999, "请指定有效 DT 范围")
        if self.write_dt is not None:
            start, end = self.write_dt
            check(lo <= start <= end <= hi, "可写 DT 区间必须包含在可读区间中")
        check(not self.udp or self.host, "UDP 须指定目标")
        check(not (self.udp or self.serial_port) or not self.write_dt, "串口和 UDP 仅支持只读监视")
        if self.read_sd is not None:
            left, right = self.read_sd
            check(0 <= left <= right <= 99999, "请指定特殊 DT 的绝对编号范围")
            if self.write_dt:
                check(
                    self.write_dt[1] < left or self.write_dt[0] > right, "写入范围不能覆盖指定的特殊 DT"
                )
        normalized = tuple(_point(label) for label in self.contacts)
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
            )
            if self.serial_port
            else None,
            read_sd=list(self.read_sd) if self.read_sd else None,
            contacts=list(self.contacts),
            cpu=self.cpu,
            station=self.station,
            host=self.host or None,
            port=self.port or None,
            read_dt=list(self.read_dt),
            write_dt=list(self.write_dt) if self.write_dt else None,
            max_read_words=MAX_READ,
            max_range_words=MAX_BLOCK,
            max_write_words=MAX_WRITE if self.write_dt else 0,
        )


class Monitor:
    def __init__(self, target):
        self.target = target
        self.lock = Lock()
        self.peer = _Simulator(target.station) if target.mode == "simulation" else None
        self.pending = None

    def _exchange(self, text):
        t = self.target
        frame = _frame(t.station, text)
        if self.peer:
            reply = self.peer(frame)
        elif t.serial_port:
            reply = _serial(t, frame)
        else:
            reply = (_udp if t.udp else _tcp)(t.host, t.port, frame)
        return _parse(t.station, reply)

    def _range(self, start, count, write=False, special=False):
        limits = (
            self.target.write_dt if write else self.target.read_sd if special else self.target.read_dt
        )
        check(limits is not None, "未启用特殊 DT 监视" if special else "未启用写入")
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

    def _groups(self, points):
        check(isinstance(points, list) and 1 <= len(points) <= 128, "请选择 1..128 个点")
        labels = []
        allowed = {_point(label) for label in self.target.contacts}
        words = {"DT": [], "SD": []}
        contacts = {}
        for name in points:
            check(isinstance(name, str) and len(name) <= 7, "点名无效")
            name = name.upper()
            if m := re.fullmatch(r"(DT|SD)(0|[1-9][0-9]{0,4})", name):
                pos = int(m[2])
                self._range(pos, 1, special=m[1] == "SD")
                words[m[1]].append(pos)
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
        return labels, groups

    def trend(self, points, samples=3, interval_ms=500, include_csv=False):
        labels, groups = self._groups(points)
        check(type(samples) is int and type(include_csv) is bool, "采样参数错误")
        if samples != 1:
            _sample_limits(samples, interval_ms)
        check(len(groups) * samples <= 256, "总请求超过 256 帧，请减少离散点或采样次数")
        rows = []
        with self.lock:
            begin = time.monotonic()
            for i in range(samples):
                if i:
                    time.sleep(interval_ms / 1000)
                start = round((time.monotonic() - begin) * 1000)
                values = {}
                for area, items in groups:
                    if area == "RC":
                        values.update(self._read_contacts(items))
                    else:
                        data = self._read(items[0], len(items), area == "SD")
                        values.update((area + str(k), v) for k, v in zip(items, data, strict=True))
                rows.append(
                    dict(
                        start_ms=start,
                        elapsed_ms=round((time.monotonic() - begin) * 1000),
                        values={n: values[n] for n in labels},
                        changed=[n for n in labels if i and rows[-1]["values"][n] != values[n]],
                    )
                )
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

    def preview(self, start, values):
        with self.lock:
            self.pending = None
            self._range(start, len(values), True)
            _words(values)
            before = self._read(start, len(values))
            check(before != values, "目标值与当前值相同，无需写入")
            key = secrets.token_hex(16)
            self.pending = (key, time.monotonic() + TTL, start, tuple(before), tuple(values))
            return dict(
                target=self.target.info(),
                plan_id=key,
                ttl_seconds=TTL,
                start=start,
                before=before,
                values=list(values),
                written=False,
            )

    def apply(self, plan_id, start, values):
        with self.lock:
            plan, self.pending = self.pending, None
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
            before = self._read(start, len(values))
            check(tuple(before) == plan[3], "写入前 DT 值已变动，未发送写入")
            try:
                check(self._exchange(text) == "$WD", "写入应答不符")
                actual = self._read(start, len(values))
            except (ValueError, OSError) as exc:
                raise RuntimeError(f"写入结果未确认，请先读取核对，禁止自动重试。{exc}") from exc
            return dict(
                target=self.target.info(),
                start=start,
                before=before,
                requested=list(values),
                actual=actual,
                acknowledged=True,
                verified=actual == values,
            )


# The public FP-XH example linked in docs/mewtocol.md identifies this adapter,
# but does not establish that a given COM interface speaks MEWTOCOL-COM.
_PIDSX = re.compile(r"(?<![A-Z0-9])PIDSX[ _-]+PLC[ _-]+USB[ _-]*COM(?![A-Z0-9])", re.I)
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
    specific = bool(_PIDSX.search(labels) or _DRIVER.search(labels))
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


def _probe_failure(target, exc):
    """Expose fixed messages only. Driver exceptions may include private USB identifiers."""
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
            "不接受原始命令、运行控制、程序下载及 I/O 强制。"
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
    ) -> dict[str, object]:
        """离线区分 C-NET 标签和 MEWTOCOL-COM。传入已记录的 RT、RDD/RDL/RDF、RCS/RCP/RCC 读请求及首帧应答，% 或 < 帧头，含 BCC 和结尾 CR。按字分帧时在 continuations 顺序传入每组后续 request 和 reply，含原始 & 分隔符，总计最多 64 帧应答。按启动站号核对，不发报、不返回读数。"""
        return identify_protocol(target.station, connection_label, request, reply, continuations)

    @app.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def list_mewtocol_ports() -> dict[str, object]:
        """仅枚举本机 COM、USB 串口。返回配置端口是否存在、PIDSX 适配器匹配证据。不会打开串口，不能由此确认 MEWTOCOL-COM 可用。"""
        return serial_inventory(target.serial_port)

    @app.tool(annotations=read)
    def probe_mewtocol_target() -> dict[str, object]:
        """仅对启动目标执行一次只读请求。优先 CPU 状态，否则读取授权区首个 DT。返回读成功标志、协议应答、耗时与失败处置，不返回读数。"""
        return probe(monitor)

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

    @app.tool(annotations=read)
    def read_mewtocol_range(start: StrictInt, count: StrictInt, area: str = "DT") -> dict[str, object]:
        """在已授权 DT 或 SD 绝对编号范围内分帧连续读取 1..1024 字。每帧至多 16 字，跨帧不保证同一扫描。"""
        return monitor.read_range(start, count, area)

    @app.tool(annotations=read)
    def monitor_mewtocol_points(
        points: list[str],
        samples: StrictInt = 3,
        interval_ms: StrictInt = 500,
        include_csv: bool = False,
    ) -> dict[str, object]:
        """按同一时间轴联合采样 DT100、SD90000、R0、X0、Y10 等授权点。1..128 点、1..20 次、总计至多 256 帧。可返回 CSV 文本，含每轮开始及结束时间。非原子快照。"""
        return monitor.trend(points, samples, interval_ms, include_csv)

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
            """读启动时授权的 1..8 个 R、X、Y 触点。默认单次，2..20 次时列出每次变动点。"""
            return monitor.contacts(points, samples, interval_ms)

    if target.read_sd:

        @app.tool(annotations=read)
        def monitor_mewtocol_sd(
            start: StrictInt, count: StrictInt = 1, samples: StrictInt = 1, interval_ms: StrictInt = 500
        ) -> dict[str, object]:
            """只读特殊数据寄存器。使用该机型的绝对 DT 编号和 RD 命令，单次或限次采样。"""
            return monitor.sample(start, count, samples, interval_ms, special=True)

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

    return app


def _interval(value):
    match = re.fullmatch(r"([0-9]{1,5}):([0-9]{1,5})", value)
    if not match or int(match[1]) > int(match[2]):
        raise argparse.ArgumentTypeError("请使用起止编号，例如 100:115")
    return int(match[1]), int(match[2])


def parse_target(argv=None):
    parser = argparse.ArgumentParser(description="独立 MEWTOCOL-COM DT 会话，默认不写入")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulate", action="store_true", help="纯内存模拟，不使用网络")
    mode.add_argument("--host", help="固定的私有 IPv4 或回环地址")
    mode.add_argument("--serial", help="固定的 COM 端口或 /dev/ttyUSB 等本地串口")
    parser.add_argument("--baudrate", type=int)
    parser.add_argument("--data-bits", type=int, choices=(7, 8))
    parser.add_argument("--parity", choices=("N", "E", "O"))
    parser.add_argument("--stop-bits", type=int, choices=(1, 2))
    parser.add_argument("--udp", action="store_true")
    parser.add_argument("--read-sd", type=_interval, help="机型手册指定的特殊 DT 绝对编号范围")
    parser.add_argument("--contacts", nargs="+", help="仅读指定的 R、X、Y 触点")
    parser.add_argument("--cpu", action="store_true", help="允许 RT 查询")
    parser.add_argument("--port", type=int)
    parser.add_argument("--station", type=int)
    parser.add_argument("--read-dt", type=_interval)
    parser.add_argument("--write-dt", type=_interval)
    args = parser.parse_args(argv)
    serial_options = (args.baudrate, args.data_bits, args.parity, args.stop_bits)
    if not args.serial and any(x is not None for x in serial_options):
        parser.error("串口参数只能用于 --serial")
    if args.serial is not None:
        if (
            not args.serial
            or args.port is not None
            or args.udp
            or args.station is None
            or not args.read_dt
            or None in serial_options
        ):
            parser.error("串口需明确指定站号、DT 范围、波特率、数据位、校验和停止位")
    elif args.simulate:
        if args.port is not None or args.udp:
            parser.error("模拟模式不使用端口")
    elif not args.host or not args.port or args.station is None or not args.read_dt:
        parser.error("TCP/UDP 模式须显式指定 --host、--port、--station 和 --read-dt")
    try:
        return Target(
            args.read_dt or (100, 115),
            args.write_dt,
            1 if args.station is None else args.station,
            args.host or "",
            args.port or 0,
            udp=args.udp,
            serial_port=args.serial or "",
            baudrate=args.baudrate if args.serial else 19200,
            data_bits=args.data_bits or 8,
            parity=args.parity or "N",
            stop_bits=args.stop_bits or 1,
            read_sd=args.read_sd,
            contacts=tuple(args.contacts or ()),
            cpu=args.cpu,
        )
    except ValueError as exc:
        parser.error(str(exc))


def main():
    create_server(parse_target()).run(transport="stdio")


if __name__ == "__main__":
    main()
