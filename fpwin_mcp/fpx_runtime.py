"""Deterministic virtual clock and binary32 arithmetic for offline GR7 scans."""

import math
import re
import struct

from .project import check

REAL = {f"F{i}" for i in range(309, 339)} | {"F347"}
UNARY = {
    "F314": math.sin,
    "F315": math.cos,
    "F316": math.tan,
    "F317": math.asin,
    "F318": math.acos,
    "F319": math.atan,
    "F320": math.log,
    "F321": math.exp,
    "F322": math.log10,
    "F324": math.sqrt,
    "F333": math.floor,
    "F335": lambda x: -x,
    "F336": abs,
    "F337": math.radians,
    "F338": math.degrees,
}
TIMED = {"TMX", "TMY", "TMR"}
# FP-XH WR901, User's Manual (Basic) §11.5. The offline clock has a
# deterministic phase and is sampled after the elapsed time of each frame.
PERIOD_MS = dict(
    zip(("R901" + suffix for suffix in "89ABCDE"), (10, 20, 100, 200, 1000, 2000, 60000), strict=True)
)
SYSTEM = set(PERIOD_MS) | {"R9010", "R9011", "R9012", "R9013", "R9014"}


def scan_cursor(previous):
    if previous is None:
        return dict(cycles=0, elapsed_ms=0)
    check(
        isinstance(previous, dict)
        and set(previous) == {"cycles", "elapsed_ms"}
        and all(type(n) is int and n >= 0 for n in previous.values()),
        "scan_state 需要非负整数 cycles 和 elapsed_ms",
    )
    return previous.copy()


def system_image(cursor, delta):
    cursor["cycles"] += 1
    cursor["elapsed_ms"] += delta
    scan = cursor["cycles"]
    values = dict(R9010=True, R9011=False, R9012=bool(scan % 2), R9013=scan == 1, R9014=scan != 1)
    values.update(
        {name: cursor["elapsed_ms"] % period < period // 2 for name, period in PERIOD_MS.items()}
    )
    return values


def _real(n):
    value = struct.unpack("<f", struct.pack("<i", n))[0]
    check(math.isfinite(value) and (not value or abs(value) >= 2**-126), "不模拟非正规 REAL 或非有限值")
    return value


def _packed(value):
    check(not value or abs(value) >= 2**-126, "REAL 下溢")
    try:
        result = struct.unpack("<i", struct.pack("<f", value))[0]
    except OverflowError as exc:
        raise ValueError("REAL 溢出") from exc
    return result, _real(result)


def floating(op, values, event):
    """Each instruction rounds separately. Store the exact signed word pair in the DT image."""
    if op in ("F325", "F326"):
        result = values[0]
    else:
        nums = [_real(n) for n in values]
        event["real_inputs"] = nums
        x = nums[0]
        if op in ("F327", "F328"):
            return math.floor(x)
        if op in ("F329", "F330"):
            return math.trunc(x)
        if op in ("F331", "F332", "F334"):
            # Panasonic documents round-off. Avoid choosing an unverified half-way rule.
            check(abs(x) % 1 != 0.5, f"{op} 恰好半数时的舍入规则需在目标机型复核")
            if op != "F334":
                return round(x)
            result = round(x)
        elif op == "F309":
            result = x
        elif op in UNARY or op == "F323":
            if op in ("F314", "F315", "F316"):
                check(abs(x) < 52707176, f"{op} 角度超出可模拟范围")
            if op in ("F320", "F322", "F323", "F324"):
                check(x > 0, f"{op} 需要正数输入")
            try:
                result = math.pow(x, nums[1]) if op == "F323" else UNARY[op](x)
            except (ValueError, OverflowError) as exc:
                raise ValueError(f"{op} 运算超出 REAL 定义域或范围") from exc
            if op in ("F321", "F323"):
                check(result != 0, f"{op} REAL 下溢")
        elif op == "F347":
            low, high, value = nums
            check(low <= high, "F347 上下限倒置")
            result = min(high, max(low, value))
        elif op == "F310":
            result = x + nums[1]
        elif op == "F311":
            result = x - nums[1]
        elif op == "F312":
            result = x * nums[1]
        else:
            check(op == "F313" and nums[1] != 0, "F313 除数为零")
            result = x / nums[1]
    value, event["real_result"] = _packed(result)
    return value


def zero_policy(mode):
    check(
        mode in ("strict", "immediate", "next_scan"),
        "zero_timer_mode 只能选 strict、immediate 或 next_scan",
    )
    return mode


def timer_specs(program, zero_timer_mode="strict"):
    zero_policy(zero_timer_mode)
    timers = {}
    for pb, _, net, ops, _, _ in program:
        for op in ops:
            if op["mnemonic"] not in TIMED:
                continue
            name, preset = op["operands"]
            check(name not in timers, f"{name} 有多个定时器定义，不能离线跟踪")
            check(re.fullmatch(r"(?:K|DT)[0-9]{1,5}", preset), "定时器只支持 K 常量或直接 DT")
            zero = preset == "K0" and op["mnemonic"] == "TMX"
            if zero:
                check(
                    zero_timer_mode != "strict",
                    "TMX K0 超出 1..32767，需明确选择 zero_timer_mode=immediate 或 next_scan 作离线假设",
                )
            elif preset.startswith("K"):
                check(1 <= int(preset[1:]) <= 32767, "定时器预置值只模拟 1..32767")
            timers[name] = dict(
                mode=op["mnemonic"], base_ms=op["time_base_ms"], preset=preset, pb=pb, network=net
            )
            if zero:
                timers[name]["zero_timer_mode"] = zero_timer_mode
    return timers


def clock(program, frames, elapsed_ms, timer_state, bits, zero_timer_mode="strict"):
    specs = timer_specs(program, zero_timer_mode)
    if elapsed_ms is None:
        check(not specs, "TMX/TMY/TMR 定时器需指定每次扫描的 elapsed_ms")
        elapsed_ms = [0] * len(frames)
    check(
        isinstance(elapsed_ms, list)
        and len(elapsed_ms) == len(frames)
        and all(type(x) is int and 0 <= x <= 86400000 for x in elapsed_ms),
        "elapsed_ms 需与 scans 等长，每项为 0..86400000 整数毫秒",
    )
    previous = {} if timer_state is None else timer_state
    check(
        isinstance(previous, dict) and (timer_state is None or previous.keys() == specs.keys()),
        "timer_state 需对应全部定时器",
    )
    timers = {}
    for name, config in specs.items():
        defaults = config | dict(elapsed_ms=0, active=False, target_ms=0)
        delayed = config.get("zero_timer_mode") == "next_scan"
        if delayed:
            defaults["done"] = False
        entry = previous.get(name, defaults)
        check(
            isinstance(entry, dict)
            and entry.keys() == defaults.keys()
            and all(type(entry[k]) is type(v) and v == entry[k] for k, v in config.items()),
            f"{name} 的定时器参数或位置已改变",
        )
        used, total, enabled = entry["elapsed_ms"], entry["target_ms"], entry["active"]
        unit = config["base_ms"]
        check(
            type(enabled) is bool
            and type(used) is int
            and type(total) is int
            and 0 <= used <= total <= unit * 32767
            and total % unit == 0
            and (total == 0 if "zero_timer_mode" in config else enabled == (total > 0))
            and (
                not enabled
                or not config["preset"].startswith("K")
                or total == int(config["preset"][1:]) * unit
            ),
            f"{name} 的定时器状态无效",
        )
        if delayed:
            check(
                type(entry["done"]) is bool and (enabled or not entry["done"]),
                f"{name} 延迟接通状态无效",
            )
        bits[name] = entry["done"] if delayed else enabled and used == total
        timers[name] = entry.copy()
    return timers, elapsed_ms


def advance(op, power, bits, words, timers, delta, armed):
    name, src = op["operands"]
    timer = timers[name]
    before = bits[name]
    if power:
        setting = int(src[1:]) if src.startswith("K") else (words or {}).get(src)
        check(
            "zero_timer_mode" in timer or setting is not None and 1 <= setting <= 32767,
            f"{name} 缺少有效预置值 {src}",
        )
        target = setting * timer["base_ms"]
        check(not timer["active"] or timer["target_ms"] == target, f"{name} 计时中预置值变化，需复核")
        timer.update(active=True, target_ms=target, elapsed_ms=min(target, timer["elapsed_ms"] + delta))
    else:
        timer.update(active=False, target_ms=0, elapsed_ms=0)
    bits[name] = power and timer["elapsed_ms"] == timer["target_ms"]
    if timer.get("zero_timer_mode") == "next_scan":
        if not power:
            armed.discard(name)
        bits[name] = timer["done"] = power and name in armed
    return dict(
        device=name,
        before=before,
        after=bits[name],
        power=power,
        write=True,
        delta_ms=delta,
        elapsed_ms=timer["elapsed_ms"],
        target_ms=timer["target_ms"],
        operands=op["operands"],
        **(
            {"zero_timer_mode": timer["zero_timer_mode"], "assumed": True}
            if "zero_timer_mode" in timer
            else {}
        ),
    )
