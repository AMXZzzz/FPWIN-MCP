"""FP-XH table positioning and FP0R pulse requests. Offline models only."""

import math
import re
import struct
from collections import Counter

from . import fp0r
from .fpx_defaults import MODELS
from .fpx_words import dt, read, signed, span
from .pmx import ACCEL, AXIS, CHANNELS, POSITION, SPEED, TABLE, TABLES
from .project import check

XH_MOTION = {"F380", "F381", "F382", "F384", "F385"}
PULSE = {"F171", "F172", "F173"}
# FP0R User's Manual §8.5.2. Frequency settings are table indices, not a divisor.
PWM_HZ = (6, 7.5, 12.5, 25, 50, 100, 200, 400, 600, 800, 1000, 1200, 1600, 2000, 3000, 4800)
MOTION = XH_MOTION | PULSE
PULSE_FIELDS = (
    "control_code",
    "initial_hz",
    "target_hz",
    "acceleration_ms",
    "deceleration_ms",
    "target_value",
)
# FP0R §8.4.13. JOG positioning type 1 inserts the second speed and
# changeover time before the deceleration and target double words.
JOG_POSITION_FIELDS = PULSE_FIELDS[:4] + ("target2_hz", "changeover_ms") + PULSE_FIELDS[4:]
PULSE_LIMITS = {MODELS[k]: fp0r.DT_LIMITS[v] for k, v in fp0r.ALIASES.items()}
PULSE_LIMITS[MODELS["FP0R_C32CTT23"]] = fp0r.DT_LIMITS[fp0r.C32]
TRANSFER = {"F384", "F385"}
PROFILES = {"006400a5", "006400ae"}
ADDRESS = re.compile(r"PM([0-5])\.([0-3])\.(0|[1-9][0-9]{0,2})")


def check_grid(profile, grid, *, previous=b""):
    from .fpx import CELL

    for index, cell in enumerate(CELL.iter_unpack(grid)):
        if cell[1:4] != (9, 32, 31):
            continue
        name = f"F{cell[0]}"
        if name in XH_MOTION:
            check(profile in PROFILES, "定位指令仅使用 FP-XH 表设置模式")
        elif name in {"F10", "F11", "F64", "F73", "F74", "F80", "F81"}:
            from .fpx_data import indexed_end
            from .fpx_instructions import field
            from .fpx_text import check_layout
            from .fpx_words import dt_limit

            start = index * CELL.size
            stop = start + (3 if name in {"F80", "F81"} else 4) * CELL.size
            check(stop <= len(grid), f"{name} 缺少操作数")
            # Do not reinterpret an intact, read-only form during an unrelated edit.
            if previous[start:stop] == grid[start:stop]:
                continue
            cells = CELL.iter_unpack(grid[start + CELL.size : stop])
            args = [(c[0], c[2], c[3], c[5]) for c in cells]
            if name in {"F64", "F73", "F74"}:
                check_layout(
                    dict(mnemonic=name, operands=[field(v, d, f) for v, _, d, f in args]), profile
                )
            elif any((d == 21 and f) or d == 29 for _, _, d, f in args):
                last = indexed_end(cell[0], args)
                limit = dt_limit(profile)
                check(limit is None or last <= limit, f"{name} 超出机型 DT 范围")
        elif name == "F159":
            check((index + 4) * CELL.size <= len(grid), "F159 缺少端口")
            port = CELL.unpack_from(grid, (index + 3) * CELL.size)[0]
            check(port in (1, 2) or profile in PROFILES, "F159 COM0/3 仅在 FP-XH 布局验证")
        elif name in PULSE:
            check((index + 3) * CELL.size <= len(grid), f"{name} 缺少操作数")
            source, channel = (CELL.unpack_from(grid, (index + i) * CELL.size) for i in (1, 2))
            check(
                (source[3], source[5], channel[3], channel[5]) == (21, 0, 40, 0x2000),
                f"{name} 需要 DT、K",
            )
            layout(name, [f"DT{source[0]}", f"K{channel[0]}"], profile)


def _valid(ch, area, offset, writing=False):
    # WUME-FPXHPOSG ch.11.3. The common area has just one image.
    if area == 0:
        return ch == 0 and offset in (range(1, 7) if writing else range(8))
    if area == 1:
        return offset in (range(2, 4) if writing else range(4))
    if area == 2:
        return offset in range(22)
    return area == 3 and offset // 10 + 1 in TABLES and offset % 10 != 9


def address(key):
    if not isinstance(key, str) or not (match := ADDRESS.fullmatch(key)):
        return False
    return _valid(*map(int, match.groups()))


def _constant(text):
    check(
        isinstance(text, str) and re.fullmatch(r"K[0-9]{1,5}|H[0-9A-F]{1,4}", text),
        f"定位参数需要 K 或 H 常量，收到 {text}",
    )
    return int(text[1:], 16 if text.startswith("H") else 10)


def layout(name, args, profile=None):
    if name in PULSE:
        check(profile is None or profile in PULSE_LIMITS, f"{name} 目前仅支持 FP0R")
        check(
            len(args) == 2
            and dt(args[0])
            and isinstance(args[1], str)
            and re.fullmatch("K[0-3]", args[1]),
            f"{name} 需要直接 DT 表起址和 K0..K3 通道号",
        )
        available = PULSE_LIMITS.get(profile, max(PULSE_LIMITS.values())) - int(args[0][2:]) + 1
        if name == "F173":
            check(available >= 2, "F173 参数表超出 FP0R DT 范围")
            return dict(channel=int(args[1][1]), table_start=args[0], sources=span(args[0], 32))
        check(available >= 2 * len(PULSE_FIELDS), f"{name} 参数表超出 FP0R DT 范围")
        long_table = name == "F171" and available >= 2 * len(JOG_POSITION_FIELDS)
        sources = span(args[0], len(JOG_POSITION_FIELDS if long_table else PULSE_FIELDS) * 32)
        return dict(channel=int(args[1][1]), table_start=args[0], sources=sources)
    check(profile is None or profile in PROFILES, "定位指令仅使用 FP-XH 表设置模式")
    check(
        len(args) == {"F380": 3, "F381": 2, "F382": 1, "F384": 4, "F385": 4}[name],
        f"{name} 操作数数量错误",
    )
    selector = _constant(args[0])
    if name not in TRANSFER:
        check(selector in CHANNELS, "仅支持 FP-XH 单轴 CH0..5")
        result = dict(channel=selector)
        if name == "F380":
            table, calc = map(_constant, args[1:])
            check(table in TABLES and calc in (0, 1), "F380 需要表号 1..20、运算选择 0/1")
            result.update(table=table, calculation_only=bool(calc))
        elif name == "F381":
            reverse = _constant(args[1])
            check(reverse in (0, 1), "F381 方向须为 0 或 1")
            result.update(direction=-1 if reverse else 1)
        return result
    ch, area = divmod(selector, 256)
    check(ch in CHANNELS and area <= 3, "定位传送只支持 CH0..5 和区域 0..3，不模拟持久写入")
    if area == 0:
        ch = 0
    writing = name == "F385"
    first, count, target = (args[3], args[2], args[1]) if writing else args[1:]
    offset, size = map(_constant, (first, count))
    check(dt(target) and 1 <= size <= 22, "定位传送需要直接 DT 和有效的连续字数")
    indices = range(offset, offset + size)
    check(
        all(_valid(ch, area, i, writing) for i in indices),
        f"{name} 超出定位区或涉及保留、只读或未模拟的字",
    )
    pm = [f"PM{ch}.{area}.{i}" for i in indices]
    registers = span(target, size * 16)
    src, dest = (registers, pm) if writing else (pm, registers)
    return dict(channel=ch, area=area, start=offset, sources=src, destinations=dest)


def settings(native):
    """Read *startup* values only. GR7 section 501 contains no live coordinates."""
    if native is None or getattr(native, "profile", None) not in PROFILES:
        return {}
    first, end = native.sections[501]
    data = native.data[first:end]
    image = {}
    for index, (start, size, area, stride, length) in enumerate(
        ((40, 30, 0, 30, 7), (104, 200, 2, 30, 22), (508, 1500, 3, 250, 200)), 1
    ):
        check(
            struct.unpack_from(">HH", data, 4 + (index - 1) * 12) == (index, 16)
            and struct.unpack_from(">I", data, start)[0] == size,
            "GR7 定位参数表结构未核实",
        )
        values = struct.unpack_from(f">{size}h", data, start + 4)
        for ch in CHANNELS if area else (0,):
            for i in range(length):
                if _valid(ch, area, i):
                    image[f"PM{ch}.{area}.{i}"] = values[ch * stride + i]
    return image


def _pair(image, ch, area, start):
    a, b = (image.get(f"PM{ch}.{area}.{start + n}") for n in (0, 1))
    if a is None or b is None:
        return None
    return signed((a & 65535) | (b << 16), 32)


def _coordinate(ch, value):
    check(_in_range(value, POSITION), f"CH{ch} 模型坐标超出单轴范围")
    return {f"PM{ch}.1.2": signed(value, 16), f"PM{ch}.1.3": signed(value >> 16, 16)}


def _field(image, ch, key, table=None):
    field = (TABLE if table else AXIS)[key]
    offset = (table - 1) * 10 + field.word if table else field.word
    area = 3 if table else 2
    if field.words == 2:
        value = _pair(image, ch, area, offset)
        return value & 0xFFFFFFFF if value is not None and field.fmt == "I" else value
    return image.get(f"PM{ch}.{area}.{offset}")


def describe(native, offset, limit):
    from .manual import page

    check(getattr(native, "profile", None) in PROFILES, "需要 FP-XH 工程的定位参数区")
    image = settings(native)
    rows = []
    for ch in CHANNELS:
        rows.append(
            dict(
                channel=ch,
                enabled=bool(image["PM0.0.0"] & (1 << ch)),
                repeat_count=image[f"PM0.0.{ch + 1}"],
                axis={
                    k: _field(image, ch, k) for k, f in AXIS.items() if not f.common and f.bit is None
                },
                tables=[dict(table=t, **{k: _field(image, ch, k, t) for k in TABLE}) for t in TABLES],
            )
        )
    return page(rows, offset, limit) | dict(
        mode="positioning",
        source="gr7_section_501",
        axis_mask=image["PM0.0.0"],
        hardware_access=False,
        live_verified=False,
        note="文件内启动设定，通道位不代表实机具备该轴。未套用运行时 F385 写入，不含实时轴坐标。",
    )


def _meaning(key):
    """Annotate each word separately, including partial writes to double words."""
    _, area, word = map(int, ADDRESS.fullmatch(key).groups())
    if area == 0:
        return dict(field="axis_mask" if not word else "error" if word == 7 else f"repeat_CH{word - 1}")
    if area == 1:
        if word < 2:
            return dict(field=("table_number", "repetitions")[word])
        return dict(field="coordinate", part=("low", "high")[word - 2])
    result = {}
    if area == 3:
        table, word = divmod(word, 10)
        result["table"] = table + 1
    for name, field in (AXIS if area == 2 else TABLE).items():
        if not field.common and field.word <= word < field.word + field.words:
            if field.words == 2:
                result["part"] = ("low", "high")[word - field.word]
            return dict(**result, field=name)
    raise ValueError(f"未知定位字段 {key}")


def details(m, spec, image):
    ch = spec["channel"]
    if m == "F173":
        return dict(
            **spec,
            table_kind="pwm",
            words=[
                dict(address=k, field=field, startup_value=None)
                for k, field in zip(spec["sources"], ("frequency_code", "duty_per_mille"), strict=True)
            ],
            output_reference=f"Y{2 * ch}",
            busy_reference=f"R{9120 + ch}",
        )
    if m in PULSE:

        def fields(layout):
            return [
                dict(address=k, field=layout[i // 2], part=("low", "high")[i % 2], startup_value=None)
                for i, k in enumerate(spec["sources"][: len(layout) * 2])
            ]

        result = dict(
            **spec,
            words=fields(PULSE_FIELDS),
            table_kind="trapezoidal_or_jog_positioning" if m == "F171" else "jog",
            note="words 列 12 字表。F172 0 型忽略目标值。F171 JOG 定位 1 型改用 16 字表。运行时按实际控制字选择。",
        )
        if m == "F171":
            result["jog_positioning_type1_words"] = (
                fields(JOG_POSITION_FIELDS) if len(spec["sources"]) == 16 else None
            )
        return result
    if m in TRANSFER:
        keys = spec["destinations" if m == "F385" else "sources"]
    elif m == "F380":
        first = (spec["table"] - 1) * 10
        keys = [f"PM{ch}.3.{i}" for i in range(first, first + 9)]
    else:
        keys = [f"PM{ch}.2.{i}" for i in (range(14, 18) if m == "F381" else range(3, 14))]
    return dict(**spec, words=[dict(address=k, **_meaning(k), startup_value=image.get(k)) for k in keys])


def _check_words(words, feedback=False):
    check(
        isinstance(words, dict) and len(words) <= (25 if feedback else 1244),
        "position_state.words 或 position_inputs 需要 PM 地址与有符号 16 位字",
    )
    for key, value in words.items():
        check(
            address(key) and type(value) is int and -32768 <= value <= 32767, f"定位字地址或值无效 {key}"
        )
        check(
            not feedback or key[4] == "1" or key == "PM0.0.7",
            "position_inputs 仅接收各轴区域 1 或 PM0.0.7 外部反馈",
        )


def _in_range(value, bounds):
    return type(value) is int and bounds[0] <= value <= bounds[1]


def _pulse_request(name, spec, words):
    """FP0R manual §8.4.7, §8.4.9, §8.4.13. No generated hardware flags."""
    from .axis_control import decode

    if name == "F173":
        first, second = spec["sources"]
        check(
            words and first in words and second in words, f"F173 需要 {first} 频率码和 {second} 占空比"
        )
        code, duty = words[first], words[second]
        check(3 <= code <= 18 and 0 <= duty <= 999, "F173 离线模型仅接受频率码 3..18、占空比 0..999")
        return dict(
            command="pwm",
            frequency_code=code,
            frequency_hz=PWM_HZ[code - 3],
            duty_per_mille=duty,
            duty_percent=duty / 10,
            simulated_motion=False,
        )

    fields = PULSE_FIELDS

    def pair(index):
        lo, hi = spec["sources"][2 * index : 2 * index + 2]
        value = read(lo, 32, words or {}, {})
        check(value is not None, f"{name} 缺少 {fields[index]}，请在 dt_values 提供 {lo}、{hi}")
        return value

    code = pair(0)
    positioning = name == "F171" and code >> 20 == 0x101
    if positioning:
        from .axis_control import decode_jog_positioning

        control = decode_jog_positioning(code, spec["channel"])
        if control["motion_type"]:
            fields = JOG_POSITION_FIELDS
            check(len(spec["sources"]) >= 2 * len(fields), "F171 JOG 定位 1 型需要连续 16 个 DT 字")
        command = "jog_position"
    else:
        control = decode(name, code, spec["channel"])
        command = "jog" if name == "F172" else "start"
        if name == "F172" and not control["motion_type"]:
            fields = PULSE_FIELDS[:-1]
    check(not control["interrupt"], "F171 中断程序请求尚未模拟")
    params = {fields[i]: pair(i) for i in range(1, len(fields))}
    return dict(
        command="calculate" if control["calculation_only"] else command,
        requires_start_input=positioning and not control["calculation_only"],
        sources=spec["sources"][: 2 * len(fields)],
        control_code=control["code"],
        mode=control["mode"],
        motion_type=control["motion_type"],
        output=control["output"],
        calculation_only=control["calculation_only"],
        simulated_motion=False,
        **params,
    )


RAMP_KEYS = {"speed", "direction", "target", "start", "elapsed_ms", "initial", "accel_ms", "decel_ms"}
JOG_KEYS = RAMP_KEYS | {"from_mpps", "fraction", "stopping"}


def jog_at(seg):
    """F381 linear-ramp estimate. Only quantize at a phase change, never once per scan."""
    initial, speed = seg["initial"], seg["speed"]
    start, direction, elapsed = seg["start"], seg["direction"], seg["elapsed_ms"]
    begin, fraction, stopping = seg["from_mpps"], seg["fraction"], seg["stopping"]
    check(
        seg["target"] is None
        and type(stopping) is bool
        and _in_range(initial, SPEED)
        and _in_range(speed, (initial, SPEED[1]))
        and _in_range(start, POSITION)
        and type(direction) is int
        and direction in (-1, 1)
        and _in_range(elapsed, (0, 1 << 48))
        and _in_range(fraction, (0, 999999))
        and _in_range(begin, (initial * 1000, SPEED[1] * 1000))
        and all(_in_range(seg[key], (0, 10000)) for key in ("accel_ms", "decel_ms")),
        "F381 点动参数、坐标或状态无效",
    )
    # Speed in millipulses/s times ms gives millionths of a pulse.
    end = (initial if stopping else speed) * 1000
    duration = seg["accel_ms" if begin < end else "decel_ms"] if begin != end else 0
    t = min(elapsed, duration)
    if t < duration:
        v = begin + (end - begin) * t / duration
        phase = "accelerate" if end > begin else "decelerate"
    else:
        v = 0 if stopping else end
        phase = "done" if stopping else "cruise"
    distance = begin * t + ((end - begin) * t * t // (2 * duration) if duration else 0)
    if not stopping:
        distance += (elapsed - t) * end
    pulses, remain = divmod(distance + fraction, 1000000)
    current = start + direction * pulses
    check(_in_range(current, POSITION), "F381 点动模拟超出坐标范围")
    return dict(
        phase=phase,
        position=current,
        signed_pps=direction * v / 1000,
        elapsed_ms=elapsed,
        ramp_ms=duration,
        fraction=remain,
        stopping=stopping,
    )


def ramp_at(seg):
    """Continuous symmetric-end-speed E-point estimate, evaluated from the latched origin."""
    start, end, initial, peak = seg["start"], seg["target"], seg["initial"], seg["speed"]
    up, down = seg["accel_ms"], seg["decel_ms"]
    elapsed = seg["elapsed_ms"]
    check(
        _in_range(start, POSITION)
        and _in_range(end, POSITION)
        and start != end
        and _in_range(initial, SPEED)
        and _in_range(peak, SPEED)
        and initial <= peak
        and _in_range(up, ACCEL)
        and _in_range(down, ACCEL)
        and _in_range(elapsed, (0, 1 << 48))
        and type(seg["direction"]) is int
        and seg["direction"] == (1 if end > start else -1),
        "梯形定位参数或方向无效",
    )
    length = abs(end - start)
    # Times assume an uninterrupted ramp between the two programmed speeds.
    if initial == peak:
        up = down = 0
    elif (peak + initial) * (up + down) > 2000 * length:
        delta = peak - initial
        peak = math.sqrt(initial**2 + 2000 * length * delta / (up + down))
        ratio = (peak - initial) / delta
        up *= ratio
        down *= ratio
    cruise = max(0, (1000 * length - (peak + initial) * (up + down) / 2) / peak)
    total = up + cruise + down
    if elapsed >= total:
        phase, speed, travel = "done", 0, length
    elif elapsed < up:
        speed = initial + (peak - initial) * elapsed / up
        phase, travel = "accelerate", (initial + speed) * elapsed / 2000
    elif elapsed < up + cruise:
        phase, speed = "cruise", peak
        travel = ((initial + peak) * up / 2 + peak * (elapsed - up)) / 1000
    else:
        remain = total - elapsed
        speed = initial + (peak - initial) * remain / down
        phase, travel = "decelerate", length - (initial + speed) * remain / 2000
    count = length if phase == "done" else min(length - 1, max(0, math.floor(travel + 1e-9)))
    return dict(
        phase=phase,
        elapsed_ms=elapsed,
        expected_ms=total,
        peak_pps=peak,
        signed_pps=seg["direction"] * speed,
        position=start + seg["direction"] * count,
    )


class Axes:
    """One scan-local interpreter. Persist only explicit overrides, edges and active segments."""

    def __init__(self, program, native, state, inputs=None, cycles=1, watch=()):
        self.sites = {
            o["site"]: o for _, _, _, ops, _, _ in program for o in ops if o["mnemonic"] in MOTION
        }
        self.enabled = (
            bool(self.sites) or state is not None or inputs is not None or any(address(p) for p in watch)
        )
        self.pulse = any(op["mnemonic"] in PULSE for op in self.sites.values())
        if self.enabled and native is not None and not self.pulse:
            check(native.profile in PROFILES, "定位模拟仅支持 FP-XH")
        state = {} if state is None else state
        check(
            isinstance(state, dict)
            and state.keys() <= {"mode", "words", "held", "active", "pulse_jogs"},
            "position_state 接收 mode、words、held、active、pulse_jogs",
        )
        self.mode = state.get("mode", "requests")
        check(
            self.mode in ("requests", "linear", "trapezoid"),
            "定位模型须选 requests、linear 或 trapezoid",
        )
        self.profiles = {}
        words = state.get("words", {})
        _check_words(words)
        if self.pulse:
            check(
                all(op["mnemonic"] in PULSE for op in self.sites.values())
                and self.mode == "requests"
                and not words
                and inputs is None
                and not any(address(p) for p in watch),
                "FP0R 只支持 requests 请求记录，不接受 FP-XH 定位字、反馈或匀速段",
            )
        self.overrides = words.copy()
        self.image = settings(native) if self.enabled else {}
        self.image.update(words)
        self.frames = [{}] * cycles if inputs is None else inputs
        check(
            isinstance(self.frames, list) and len(self.frames) == cycles,
            "position_inputs 需与 scans 等长",
        )
        for frame in self.frames:
            _check_words(frame, True)
        held = state.get("held", [])
        check(
            isinstance(held, list)
            and all(
                isinstance(k, str) and k in self.sites and self.sites[k]["mnemonic"] not in TRANSFER
                for k in held
            )
            and len(set(held)) == len(held),
            "定位保持状态与所选指令不匹配",
        )
        self.held = set(held)
        jogs = state.get("pulse_jogs", [])
        check(
            isinstance(jogs, list)
            and all(
                isinstance(k, str) and k in self.held and self.sites[k]["mnemonic"] == "F172"
                for k in jogs
            )
            and len(jogs) == len(set(jogs)),
            "FP0R 点动保持状态与所选指令不匹配",
        )
        self.pulse_jogs = set(jogs)
        self.active = {}
        active = state.get("active", {})
        check(
            isinstance(active, dict) and (not active or self.mode != "requests"),
            "仅匀速或梯形模型接受在途段",
        )
        for key, segment in active.items():
            check(
                key in self.sites
                and isinstance(segment, dict)
                and segment.keys()
                == (
                    (JOG_KEYS if self.sites[key]["mnemonic"] == "F381" else RAMP_KEYS)
                    if self.mode == "trapezoid"
                    else {"speed", "direction", "target", "residue"}
                ),
                "定位在途段参数不完整",
            )
            op = self.sites[key]
            ch = op["layout"]["channel"]
            target = segment["target"]
            direction = segment["direction"]
            current = _pair(self.image, ch, 1, 2)
            if self.mode == "trapezoid":
                jog = op["mnemonic"] == "F381"
                profile = jog_at(segment) if jog else ramp_at(segment)
                check(
                    ch not in self.active
                    and (
                        (
                            jog
                            and direction == op["layout"]["direction"]
                            and segment["stopping"] == (key not in self.held)
                        )
                        or (op["mnemonic"] == "F380" and not op["layout"]["calculation_only"])
                    )
                    and profile["phase"] != "done"
                    and profile["position"] == current,
                    "梯形在途段与坐标或指令不符",
                )
                self.active[ch] = (key, segment.copy())
                self.profiles[key] = profile
                continue
            check(
                ch not in self.active
                and _in_range(current, POSITION)
                and _in_range(segment["speed"], SPEED)
                and _in_range(segment["residue"], (0, 999))
                and type(direction) is int
                and direction in (-1, 1)
                and (
                    op["mnemonic"] == "F381"
                    and key in self.held
                    and target is None
                    and direction == op["layout"]["direction"]
                    or op["mnemonic"] == "F380"
                    and not op["layout"]["calculation_only"]
                    and _in_range(target, POSITION)
                    and (target - current) * direction > 0
                ),
                "定位在途段与指令、方向或坐标不匹配",
            )
            self.active[ch] = (key, segment.copy())
        if self.mode != "requests":
            for site in self.held:
                op = self.sites[site]
                if op["mnemonic"] == "F381":
                    ch = op["layout"]["channel"]
                    check(ch in self.active and self.active[ch][0] == site, "保持点动缺少对应匀速段")
        self.counts = Counter()

    def read(self, key):
        check(key in self.image, f"缺少定位字 {key}，请提供 position_state.words 或外部反馈")
        return self.image[key]

    def _put(self, values):
        self.image.update(values)
        self.overrides.update(values)

    def begin(self, cycle, delta):
        self.seen = set()
        self.powered = {}
        frame = self.frames[cycle - 1]
        for ch, (key, seg) in list(self.active.items()):
            check(
                not any(f"PM{ch}.1.{i}" in frame for i in (2, 3)), f"CH{ch} 匀速段运行中不能同时强设坐标"
            )
            if self.mode == "trapezoid":
                seg["elapsed_ms"] += delta
                jog = seg["target"] is None
                self.profiles[key] = profile = jog_at(seg) if jog else ramp_at(seg)
                if profile["phase"] == "done":
                    del self.active[ch]
                    self.counts["jog_stopped" if jog else "trapezoid_arrival"] += 1
                self._put(_coordinate(ch, profile["position"]))
                continue
            current = _pair(self.image, ch, 1, 2)
            steps, seg["residue"] = divmod(seg["speed"] * delta + seg["residue"], 1000)
            target = seg["target"]
            if target is not None and steps >= abs(target - current):
                current = target
                del self.active[ch]
                self.counts["linear_arrival"] += 1
            else:
                current += seg["direction"] * steps
            self._put(_coordinate(ch, current))
        self._put(frame)

    def _jog_update(self, ch, key, seg):
        if seg["stopping"]:
            return
        stopping = key not in self.seen
        speed = _field(self.image, ch, "jog_speed")
        current = self.profiles[key]
        if not stopping:
            if speed == seg["speed"] or current["phase"] != "cruise":
                return
            if not _in_range(speed, (seg["initial"], SPEED[1])):
                self.counts["jog_speed_ignored"] += 1
                return
            seg["speed"] = speed
            self.counts["jog_speed_change"] += 1
        seg.update(
            start=current["position"],
            fraction=current["fraction"],
            from_mpps=round(abs(current["signed_pps"]) * 1000),
            elapsed_ms=0,
            stopping=stopping,
        )
        self.profiles[key] = jog_at(seg)
        if self.profiles[key]["phase"] == "done":
            del self.active[ch]
            self.counts["jog_stopped"] += 1

    def end(self):
        # A skipped process / CALL / MC cannot keep requesting a jog.
        for key in self.held - self.seen:
            if self.sites[key]["mnemonic"] == "F381" or key in self.pulse_jogs:
                self.counts["jog_stop"] += 1
                self.pulse_jogs.discard(key)
            elif self.sites[key]["mnemonic"] == "F173":
                self.counts["pwm_stop"] += 1
        for ch, (key, seg) in list(self.active.items()):
            if seg["target"] is not None:
                continue
            if self.mode == "trapezoid":
                self._jog_update(ch, key, seg)
                continue
            if key not in self.seen:
                del self.active[ch]
                continue
            # The idealized jog is already at constant speed. Apply a valid
            # F385 speed change to the interval following this scan.
            speed = _field(self.image, ch, "jog_speed")
            if speed != seg["speed"]:
                if _in_range(speed, SPEED):
                    seg["speed"] = speed
                    self.counts["jog_speed_change"] += 1
                else:
                    self.counts["jog_speed_ignored"] += 1
        self.held = self.seen

    def _transfer(self, name, spec, power, words):
        src, dest = spec["sources"], spec["destinations"]
        event = dict(**spec, device=dest[0], write=power)
        if not power:
            return event
        check(words is not None, f"{name} 需要显式 dt_values")
        if name == "F384":
            values = [self.read(k) for k in src]
            target = words
        else:
            for k in src:
                check(k in words, f"{name} 缺少 {k}")
            values = [words[k] for k in src]
            target = self.image
            check(
                spec["area"] != 1 or spec["channel"] not in self.active,
                "匀速段运行中不模拟 F385 改写当前坐标",
            )
        event.update(before_words=[target.get(k) for k in dest], after_words=values)
        update = dict(zip(dest, values, strict=True))
        if name == "F385":
            self._put(update)
        else:
            words.update(update)
        if len(values) == 2:
            event["signed32"] = signed((values[0] & 65535) | (values[1] << 16), 32)
        self.counts[name] += 1
        return event

    def _request(self, op):
        spec = op["layout"]
        ch = spec["channel"]
        name = op["mnemonic"]
        current = _pair(self.image, ch, 1, 2)
        event = dict(**spec, current=current, simulated_motion=False)
        if name == "F382":
            method = _field(self.image, ch, "home_method")
            origin = _field(self.image, ch, "home_coordinate")
            event.update(
                command="home", home_method=method, home_coordinate=origin, requires_feedback=True
            )
            if self.mode != "requests":
                check(ch not in self.active, f"CH{ch} 仍有在途段，不能同时回原")
                if method == 6:
                    # Data-set home uses no physical switch. The scan of
                    # application is a model assumption, not a timing claim.
                    update = _coordinate(ch, origin)
                    self._put(update)
                    event.update(
                        command="home_data_set",
                        requires_feedback=False,
                        write=True,
                        device=next(iter(update)),
                        destinations=list(update),
                        after_words=list(update.values()),
                        assumed=True,
                    )
            return event
        jog = name == "F381"
        if jog:
            speed = _field(self.image, ch, "jog_speed")
            direction, target = spec["direction"], None
            event.update(command="jog", speed_pps=speed)
        else:
            t = spec["table"]
            mode, pattern, speed, distance = (
                _field(self.image, ch, k, t)
                for k in ("position_mode", "control_pattern", "target_speed", "movement")
            )
            target = (
                distance
                if mode == 1
                else current + distance
                if mode == 0 and None not in (current, distance)
                else None
            )
            event.update(
                command="calculate" if spec["calculation_only"] else "start",
                position_mode=mode,
                pattern=pattern,
                speed_pps=speed,
                movement=distance,
                target=target if pattern == 0 else None,
            )
            if spec["calculation_only"]:
                return event
        if self.mode != "requests":
            check(ch not in self.active, f"CH{ch} 仍有在途段，请先停止再切换")
            check(not self.image.get("PM0.0.0", 0) & (0x100 << (ch // 2)), "匀速模型不接受插补轴")
            check(
                _in_range(current, POSITION) and _in_range(speed, SPEED),
                f"CH{ch} 匀速模型需要有效的当前坐标和目标速度",
            )
            if not jog:
                check(
                    pattern == 0
                    and _in_range(target, POSITION)
                    and _in_range(distance, POSITION)
                    and self.image.get(f"PM0.0.{ch + 1}", 0) in (0, 1),
                    "匀速模型只接受单次单轴 E 点和有效目标",
                )
                if target == current:
                    self.counts[self.mode + "_arrival"] += 1
                    return event | dict(already_at_target=True)
                direction = 1 if target > current else -1
            seg = dict(speed=speed, direction=direction, target=target)
            if self.mode == "trapezoid":
                seg.update(
                    start=current,
                    elapsed_ms=0,
                    initial=_field(self.image, ch, "startup_speed"),
                    accel_ms=_field(self.image, ch, "jog_accel_ms")
                    if jog
                    else _field(self.image, ch, "accel_ms", t),
                    decel_ms=_field(self.image, ch, "jog_decel_ms")
                    if jog
                    else _field(self.image, ch, "decel_ms", t),
                )
                if jog:
                    check(_in_range(seg["initial"], SPEED), "点动需有效启动速度")
                    seg.update(from_mpps=seg["initial"] * 1000, fraction=0, stopping=False)
                self.profiles[op["site"]] = jog_at(seg) if jog else ramp_at(seg)
                event.update(assumed=True, profile=self.profiles[op["site"]])
            else:
                seg["residue"] = 0
            self.active[ch] = (op["site"], seg)
            event.update(simulated_motion=True)
        return event

    def apply(self, op, power, words):
        name, key, spec = op["mnemonic"], op["site"], op["layout"]
        event = dict(operands=op["operands"], power=power, write=False)
        if name in TRANSFER:
            return event | self._transfer(name, spec, power, words)
        check(
            self.powered.setdefault(key, power) == power,
            f"定位指令 {key} 在同一扫描多次执行且使能不同，无法确定请求时序",
        )
        previous = key in self.held or key in self.seen
        event.update(**spec, rising=power and not previous)
        if "PM0.0.0" in self.image:
            event["configured_enabled"] = bool(self.image["PM0.0.0"] & (1 << spec["channel"]))
        if power:
            self.seen.add(key)
            if not previous:
                request = _pulse_request(name, spec, words) if name in PULSE else self._request(op)
                if name == "F172" and request["command"] == "jog":
                    self.pulse_jogs.add(key)
                self.counts[request["command"]] += 1
                event.update(request)
            else:
                if name == "F173":
                    event.update(_pulse_request(name, spec, words))
                event["command"] = "held"
        elif previous and (name == "F381" or key in self.pulse_jogs):
            event["command"] = "jog_stop"
        elif previous and name == "F173":
            event["command"] = "pwm_stop"
        return event

    def snapshot(self):
        return dict(
            mode=self.mode,
            words=self.overrides.copy(),
            held=sorted(self.held),
            active={k: seg.copy() for k, seg in self.active.values()},
            **(dict(pulse_jogs=sorted(self.pulse_jogs)) if self.pulse else {}),
        )

    def result(self):
        if not self.enabled:
            return {}
        return dict(
            position_state=self.snapshot(),
            position_events=dict(self.counts),
            **(dict(position_profiles=self.profiles) if self.mode == "trapezoid" else {}),
            position_note="FP0R 仅记录定位上升沿、点动释放和 PWM 参数请求。未验证硬件可执行性，不计算在途变速、坐标、脉冲或忙标志。"
            if self.pulse
            else "仅离线。trapezoid 估算 F380 单轴 E 点和 F381 点动。点动匀速后才响应变速，释放按锁定的减速时间降至启动速度后停止。未模拟真实脉冲、限位或硬件完成标志。"
            if self.mode == "trapezoid"
            else "仅离线。requests 记录请求和定位字传送。linear 近似单轴匀速及 H6 坐标设定，忽略加减速、通道使能及限位。其他回原方式需外部反馈，未生成硬件完成标志。",
        )
