"""Read an authorized two-word pulse count and optional bit feedback in one session."""

from __future__ import annotations

import time

from pydantic import StrictInt

from . import mewtocol as wire
from .axis_control import _channel
from .dt_snapshot import session, status
from .project import check


def _plan(monitor, channel, position_dt, busy, fault, done):
    target = monitor.target
    family = target.axis_family
    check(target.cpu and family in ("FP0R", "FP-XH"), "需预设 --axis-family 和 --cpu")
    special = family == "FP0R"
    if special:
        check(position_dt is None, "FP0R 使用通道固定的经过值地址，不能指定 position_dt")
        mapping = _channel(channel)
        position_dt = int(mapping["elapsed_words"][0][2:])
        expected = mapping["busy"]
        if busy is None:
            if expected in {wire._point(n) for n in target.contacts}:
                busy = expected
        else:
            check(wire._point(busy) == expected, f"该通道的脉冲输出标志应为 {expected}")
    else:
        check(channel is None, "FP-XH 仅按显式 F384 镜像位置读取，请省略 channel")
        check(
            type(position_dt) is int and 0 <= position_dt <= 32763,
            "请提供 FP-XH 由 F384 复制的位置双字起点 position_dt，限普通 DT0..DT32764",
        )
        if target.read_sd:
            check(
                position_dt + 1 < target.read_sd[0] or position_dt > target.read_sd[1],
                "位置镜像不得与特殊 DT 重叠",
            )
    monitor._range(position_dt, 2, special=special)
    # Validate even the last contact and all aliases before opening the interface.
    points = {}
    for label, name in (("busy", busy), ("fault", fault), ("done", done)):
        if name is not None:
            wire._point(name)
            points[label] = name.upper()
    if points:
        monitor._groups(list(points.values()))
    return position_dt, special, points


def sample(
    monitor, channel=None, position_dt=None, busy=None, fault=None, done=None, samples=1, interval_ms=500
):
    check(
        type(samples) is int and type(interval_ms) is int and 100 <= interval_ms <= 5000,
        "采样参数须为整数，间隔为 100..5000 ms",
    )
    if samples != 1:
        wire._sample_limits(samples, interval_ms)
    start, special, points = _plan(monitor, channel, position_dt, busy, fault, done)
    rows = []
    with monitor.lock, session(monitor):
        cpu = status(monitor)
        begin = time.monotonic()
        for i in range(samples):
            if i:
                time.sleep(interval_ms / 1000)
            before = round((time.monotonic() - begin) * 1000)
            words = monitor._read(start, 2, special=special)
            value = words[0] | (words[1] << 16)
            if value >= 2**31:
                value -= 2**32
            contacts = monitor._read_contacts(list(points.values())) if points else {}
            elapsed = round((time.monotonic() - begin) * 1000)
            delta = value - rows[-1]["position"] if rows else None
            change = "first"
            if delta is not None:
                change = "changed" if delta else "unchanged"
                # Never reinterpret a signed discontinuity as a shorter motion in either direction.
                if abs(delta) >= 2**31:
                    change, delta = "ambiguous_jump", None
            rows.append(
                dict(
                    start_ms=before,
                    elapsed_ms=elapsed,
                    words=words,
                    position=value,
                    counter_change=change,
                    delta=delta,
                    feedback={key: contacts[addr] for key, addr in points.items()},
                )
            )
        check(status(monitor) == cpu, "采样期间 CPU 状态发生变化，请复核目标和运行模式")
    return dict(
        family=monitor.target.axis_family,
        family_source="configured",
        transport=monitor.target.mode,
        cpu=cpu,
        channel=channel,
        source="pulse_elapsed" if special else "user_supplied_f384_mirror",
        address=f"DDT{start}",
        words=[f"{'SD' if special else 'DT'}{start + i}" for i in (0, 1)],
        points=points,
        busy_sampled="busy" in points,
        atomic=False,
        samples=rows,
        note="机型由启动参数指定。位置为低字在前的 DINT。反馈与位置分帧采样，未列出的信号未读。差值只表示计数变化，可能受复位、回绕、镜像更新影响，不能推断机械方向、故障状态或到位。",
    )


def register(app, monitor, read):
    @app.tool(annotations=read)
    def monitor_axis_status(
        channel: StrictInt | None = None,
        position_dt: StrictInt | None = None,
        busy: str | None = None,
        fault: str | None = None,
        done: str | None = None,
        samples: StrictInt = 1,
        interval_ms: StrictInt = 500,
    ) -> dict[str, object]:
        """只读轴计数和已授权的原始触点。FP0R 指定 channel=0..3，自动读取已授权的 R9120..R9123 对应标志。FP-XH 必须指定 F384 位置镜像起始 position_dt。busy、fault、done 为可选 R/X/Y 地址。1..20 次，间隔 100..5000 ms，累计间隔至多 10 秒。"""
        return sample(monitor, channel, position_dt, busy, fault, done, samples, interval_ms)
