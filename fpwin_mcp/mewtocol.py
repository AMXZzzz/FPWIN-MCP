"""Separate opt-in MEWTOCOL-COM DT tools. See Panasonic WUME-MEWCP-03 §§1.1, 1.2, 1.3.7–8."""

from __future__ import annotations

import argparse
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
MAX_READ = 16
MAX_WRITE = 8
TTL = 60
LOCAL = [
    ipaddress.IPv4Network(s) for s in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
]


def _frame(station, text):
    check(type(station) is int and 1 <= station <= 32, "站号需为 1..32")
    data = f"%{station:02d}{text}".encode("ascii")
    check(len(data) + 3 <= MAX_FRAME, "仅支持 MEWTOCOL-COM 单帧")
    return data + f"{reduce(xor, data):02X}\r".encode("ascii")


def _parse(station, packet):
    check(
        8 <= len(packet) <= MAX_FRAME and packet.endswith(b"\r") and b"\r" not in packet[:-1],
        "MEWTOCOL 帧长度或结束符异常",
    )
    check(packet.startswith(f"%{station:02d}".encode("ascii")), "返回站号或帧头不符")
    check(packet[-3:-1] == f"{reduce(xor, packet[:-3]):02X}".encode("ascii"), "MEWTOCOL BCC 不匹配")
    text = packet[3:-3].decode("ascii")
    if re.fullmatch(r"![0-9A-F]{2}", text):
        raise ValueError("MEWTOCOL 从站返回错误 " + text[1:])
    return text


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


class _Simulator:
    """An isolated peer handling actual framed messages in memory, without any sockets."""

    def __init__(self, station):
        self.station = station
        self.words = {}

    def __call__(self, packet):
        command = _parse(self.station, packet)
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

    def __post_init__(self):
        check(type(self.station) is int and 1 <= self.station <= 32, "站号需为 1..32")
        lo, hi = self.read_dt
        check(0 <= lo <= hi <= 99999, "请指定有效 DT 范围")
        if self.write_dt is not None:
            start, end = self.write_dt
            check(lo <= start <= end <= hi, "可写 DT 区间必须包含在可读区间中")
        if self.host:
            ip = ipaddress.IPv4Address(self.host)
            check(
                any(ip in network for network in LOCAL)
                and str(ip) == self.host
                and 1 <= self.port <= 65535,
                "仅支持明确指定的本机或私有 IPv4 地址和 TCP 端口",
            )
        else:
            check(not self.port, "模拟模式不使用端口")

    def info(self):
        return dict(
            mode="tcp" if self.host else "simulation",
            station=self.station,
            host=self.host or None,
            port=self.port or None,
            read_dt=list(self.read_dt),
            write_dt=list(self.write_dt) if self.write_dt else None,
            max_read_words=MAX_READ,
            max_write_words=MAX_WRITE if self.write_dt else 0,
        )


class Monitor:
    def __init__(self, target):
        self.target = target
        self.lock = Lock()
        self.peer = _Simulator(target.station) if not target.host else None
        self.pending = None

    def _exchange(self, text):
        t = self.target
        frame = _frame(t.station, text)
        reply = self.peer(frame) if self.peer else _tcp(t.host, t.port, frame)
        return _parse(t.station, reply)

    def _range(self, start, count, write=False):
        limits = self.target.write_dt if write else self.target.read_dt
        check(limits is not None, "未启用写入")
        check(
            type(start) is int
            and type(count) is int
            and 1 <= count <= (MAX_WRITE if write else MAX_READ)
            and limits[0] <= start <= start + count - 1 <= limits[1],
            "请求超出允许的 DT 范围或字数",
        )
        return f"{start:05d}{start + count - 1:05d}"

    def _read(self, start, count):
        response = self._exchange("#RDD" + self._range(start, count))
        check(response.startswith("$RD"), "返回的命令不是 RD")
        return _decode(response[3:], count)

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

    def sample(self, start, count, samples, interval_ms):
        check(
            type(samples) is int
            and 2 <= samples <= 20
            and type(interval_ms) is int
            and 100 <= interval_ms <= 5000
            and (samples - 1) * interval_ms <= 10000,
            "采样次数须为 2..20，间隔 100..5000 ms，累计间隔不超过 10 秒",
        )
        rows = []
        with self.lock:
            begin = time.monotonic()
            for i in range(samples):
                if i:
                    time.sleep(interval_ms / 1000)
                values = self._read(start, count)
                changed = [start + j for j, x in enumerate(values) if i and rows[-1]["values"][j] != x]
                rows.append(
                    dict(
                        elapsed_ms=round(1000 * (time.monotonic() - begin)),
                        values=values,
                        changed_dt=changed,
                    )
                )
        return dict(target=self.target.info(), start=start, samples=rows)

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


def create_server(target):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    monitor = Monitor(target)
    app = FastMCP(
        "fpwin-mewtocol",
        log_level="WARNING",
        instructions=(
            "独立的 MEWTOCOL-COM 数据寄存器工具。先查询模式和范围，模拟值不可视为现场读数。"
            "写入前须展示目标、原值、目标值并取得明确确认。计划一次有效。超时、错帧或回读不一致时禁止自动重试。"
            "不接受原始命令、运行控制、程序下载及 I/O 强制。"
        ),
    )
    read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=bool(target.host))

    @app.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def get_mewtocol_status() -> dict[str, object]:
        """返回启动时限定的目标、模式和 DT 范围，不向目标发报。"""
        return target.info()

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

    if target.write_dt:

        @app.tool(
            annotations=ToolAnnotations(
                readOnlyHint=False, destructiveHint=False, openWorldHint=bool(target.host)
            )
        )
        def preview_mewtocol_write(start: StrictInt, values: list[StrictInt]) -> dict[str, object]:
            """先读取现值，生成 60 秒有效的一次性计划。仅支持 1 至 8 个 0..65535 的 DT 字。替代上次计划。"""
            return monitor.preview(start, values)

        @app.tool(
            annotations=ToolAnnotations(
                readOnlyHint=False, destructiveHint=True, openWorldHint=bool(target.host)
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
    parser.add_argument("--port", type=int)
    parser.add_argument("--station", type=int)
    parser.add_argument("--read-dt", type=_interval)
    parser.add_argument("--write-dt", type=_interval)
    args = parser.parse_args(argv)
    if args.simulate:
        if args.port is not None:
            parser.error("模拟模式不使用端口")
    elif not args.host or not args.port or args.station is None or not args.read_dt:
        parser.error("TCP 模式须显式指定 --host、--port、--station 和 --read-dt")
    try:
        return Target(
            args.read_dt or (100, 115),
            args.write_dt,
            1 if args.station is None else args.station,
            args.host or "",
            args.port or 0,
        )
    except ValueError as exc:
        parser.error(str(exc))


def main():
    create_server(parse_target()).run(transport="stdio")


if __name__ == "__main__":
    main()
