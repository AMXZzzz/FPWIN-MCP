"""Read-only FP0R F171 trapezoidal and F172 JOG tables. No transport or execution."""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from typing import Literal

from pydantic import StrictBool, StrictInt

from .asc import clean
from .fp0r import MODELS
from .manual import page
from .project import LADDERS, check, sections

Instruction = Literal["F171", "F172"]
Mode = Literal["forward", "reverse", "relative", "absolute"]
Output = Literal["cw_ccw", "forward_off", "forward_on"]
Variant = Literal["standard", "jog_positioning"]
OUTPUTS = ("cw_ccw", "forward_off", "forward_on")
JOG = ("forward", "reverse")
POSITION = ("relative", "absolute")
LIMIT = 2**31
HEX = re.compile(r"(?:(?:DWORD#)?16#|H|0x)([0-9A-F](?:_?[0-9A-F]){0,7})", re.I)


def _channel(ch):
    check(type(ch) is int and 0 <= ch <= 3, "FP0R 通道范围为 0..3")
    base = 90400 + ch * 10
    return dict(
        channel=ch,
        cw_or_pulse=f"Y{ch * 2}",
        ccw_or_sign=f"Y{ch * 2 + 1}",
        busy=f"R{9120 + ch}",
        elapsed_words=[f"DT{base}", f"DT{base + 1}"],
        target_words=[f"DT{base + 2}", f"DT{base + 3}"],
        control_monitor=f"DT{90380 + ch}",
        busy_variable=f"sys_bIsPulseChannel{ch}Active",
        elapsed_variable=f"sys_diPulseChannel{ch}ElapsedValue",
    )


def _modes(instruction, motion_type):
    check(instruction in ("F171", "F172"), "仅解读 FP0R F171 梯形定位或 F172 JOG")
    check(type(motion_type) is int and motion_type in (0, 1), "motion_type 应为 0 或 1")
    return JOG if instruction == "F172" and motion_type == 0 else POSITION


def _parse(value):
    if type(value) is int:
        check(0 <= value <= 0xFFFFFFFF, "控制字超出 DWORD")
        return value
    check(isinstance(value, str) and len(value) <= 32, "需要 DWORD 或带 16#、H、0x 前缀的十六进制值")
    match = HEX.fullmatch(value.strip())
    check(match, "控制字须为无符号整数或 1..8 位带前缀的十六进制数")
    return int(match[1].replace("_", ""), 16)


def decode(instruction, control_code, channel=0, motion_type=None, *, variant="standard"):
    """The full machine word and Pro7's low three DUT digits are separate inputs."""
    pins = _channel(channel)
    value = _parse(control_code)
    check(variant in ("standard", "jog_positioning"), "未知的运动变体")
    positioning = variant == "jog_positioning"
    dut_only = value < 0x1000
    if positioning:
        check(
            instruction == "F171" and value >> 20 == 0x101, "JOG 定位需要 F171 完整 H1010/H1011 控制字"
        )
    elif dut_only:
        check(motion_type is not None, "Pro7 低三位控制字需显式提供 DUT 的 motion_type")
        _modes(instruction, motion_type)
        value |= 0x10000000 | motion_type << 16
    else:
        check(value >> 20 == 0x100, "FP0R 梯形定位或 JOG 的完整控制字高三位应为 100")
    digits = [(value >> (4 * i)) & 15 for i in range(8)]
    out, selection, calc, interrupt, kind = digits[:5]
    if positioning:
        check(
            not selection and not interrupt and out <= 2,
            "F171 JOG 定位仅支持主程序、相对位移和 0/1/2 输出方式",
        )
    modes = _modes(instruction, kind)
    check(
        motion_type is None or (type(motion_type) is int and motion_type == kind),
        "完整控制字与 DUT 类型不一致",
    )
    check(0 <= out <= 2 and selection <= 1 and calc <= 1, "输出方式、方向或计算模式超出取值范围")
    check(
        interrupt == 0 or (interrupt == 1 and instruction == "F171"),
        "F172 第 3 位固定为 0，F171 仅允许 0 或 1",
    )
    wire = OUTPUTS[out]
    mode = modes[selection]
    operation = "trapezoidal" if instruction == "F171" else "jog"
    labels = (
        ("output", wire),
        ("direction" if modes == JOG else "position_mode", mode),
        ("operation", "calculation_only" if calc else "pulse_output"),
        ("execution", "interrupt" if interrupt else "main") if instruction == "F171" else ("fixed", "0"),
        ("motion_type", f"type{kind}"),
        ("control", "jog_positioning" if positioning else operation),
        ("fixed", "0"),
        ("fixed", "1"),
    )
    return dict(
        instruction=instruction,
        variant=variant,
        code=f"16#{value:08X}",
        value=value,
        binary=f"{value:032b}",
        input_form="pro7_low_digits" if dut_only else "full",
        pro7_low_digits=f"16#{value & 0xFFF:03X}" if not (interrupt or positioning) else None,
        motion_type=kind,
        mode=mode,
        output=wire,
        calculation_only=bool(calc),
        interrupt=bool(interrupt),
        digits=[
            dict(
                index=i,
                bits=[4 * i, 4 * i + 3],
                value=digits[i],
                field=labels[i][0],
                meaning=labels[i][1],
            )
            for i in range(7, -1, -1)
        ],
        mapping=pins,
        forward_pulse=pins["cw_or_pulse"],
        reverse_pulse=pins["ccw_or_sign"] if not out else pins["cw_or_pulse"],
        forward_sign=out == 2 if out else None,
        reverse_sign=out == 1 if out else None,
        note="FP0R 晶体管型通道定义。控制字描述指令参数，不能据此判断轴正在运行或机械实际方向。",
    )


def decode_jog_positioning(control_code, channel=0):
    """FP0R §8.4.13. Keep the F171 JOG table separate from trapezoidal motion."""
    return decode("F171", control_code, channel, variant="jog_positioning")


def encode(
    instruction,
    mode,
    output="cw_ccw",
    motion_type=0,
    calculation_only=False,
    interrupt=False,
    channel=0,
    *,
    variant="standard",
):
    modes = _modes(instruction, motion_type)
    check(mode in modes, f"该指令和类型仅可选择 {modes[0]} 或 {modes[1]}")
    check(type(calculation_only) is bool and type(interrupt) is bool, "标志须为布尔值")
    check(output in OUTPUTS, "脉冲输出方式无效")
    value = (
        0x10000000
        | (variant == "jog_positioning") << 20
        | motion_type << 16
        | interrupt << 12
        | calculation_only << 8
        | modes.index(mode) << 4
        | OUTPUTS.index(output)
    )
    return decode(instruction, value, channel, variant=variant)


def configuration(project, channel):
    if project is not None:
        check(
            project.plc in MODELS and getattr(project, "config", None) and project.config.known_layout,
            "请打开已识别的 FP0R .pro 工程，或在空会话查看参考映射",
        )
    rows = []
    for ch in range(4) if channel is None else [channel]:
        row = _channel(ch)
        if project is not None:
            key = f"system:{454 + ch}"
            setting = project.config.field(key)
            row.update(project_field=key, name=setting["name"], raw=setting["value"])
        rows.append(row)
    return dict(
        plc=project.plc if project else "FP0R",
        source="project" if project else "reference",
        channels=rows,
        note="只显示工程字段原值和手册映射。请核对系统寄存器 402、晶体管输出机型、通道分配和端子复用；控制监视字与 F171/F172 表头不同。",
    )


# Names of typed local DUTs distinguish identical F171 and F172 bit patterns.
CALL = re.compile(r"(?<![\w.])(?:E_)?(F171_PulseOutput_Trapezoidal|F172_PulseOutput_Jog)\s*\(", re.I)
DUT = re.compile(
    r"(?:F171_PulseOutput_Trapezoidal_Type([01])_DUT|F172_PulseOutput_Jog_Type([01])_DUT_1)", re.I
)
ASSIGN = re.compile(
    r"(?<![\w.])(\w+(?:\s*\.\s*\w+)*)\s*\.\s*"
    r"(dwControlCode|diInitialAndFinalSpeed|diTargetSpeed|diAccelerationTime|diDecelerationTime|diTargetValue)"
    r"\s*:=\s*([^;]{1,1024});",
    re.I,
)
REF = re.compile(
    r"(?<!\w)sys_(?:bIsPulseChannel([0-3])Active|diPulseChannel([0-3])ElapsedValue)\b", re.I
)


def _call_args(code, start):
    # Ignore commas in multidimensional subscripts and nested function calls.
    args = {}
    names = ("s_dutdatatable", "n_ipulseoutputchannel")
    depth = index = 0
    for sep in re.compile(r"[\[\](),;]").finditer(code, start, start + 2048):
        c = sep[0]
        if c == ";":
            break
        if c in "([":
            depth += 1
        elif c in ")]" and depth:
            depth -= 1
        elif not depth and c in ",)":
            name, eq, val = code[start : sep.start()].partition(":=")
            key = name.strip().lower() if eq else (names[index] if index < 2 else "")
            if key not in names or key in args:
                break
            args[key] = " ".join((val if eq else name).split())
            if c == ")":
                return tuple(args.get(n, "") for n in names)
            index += 1
            start = sep.end()
    return "", ""


def _logic_rows(obj, source):
    types = {}
    for var in obj.get("variables", []):
        if m := DUT.fullmatch(var["type"]):
            types[var["name"].casefold()] = ("F171", int(m[1])) if m[1] else ("F172", int(m[2]))
    # A table may be prepared in an earlier ST network, even without a local declaration.
    candidates = set(types)
    events = []
    for kind, part, where in sections(obj["language"], source):
        if kind != "ST":
            if kind in LADDERS:
                for match in re.finditer(
                    r"(?m)^\s*B\(B_F,@?(?:E_)?(F171_PulseOutput_Trapezoidal|F172_PulseOutput_Jog)(?:-\d+)?!?,",
                    part,
                    re.I,
                ):
                    events.append(
                        dict(
                            pou=obj["name"],
                            language=kind,
                            **where,
                            event="graphic_call",
                            instruction=match[1][:4].upper(),
                        )
                    )
            continue
        code = clean(part, True)
        lines = [m.start() for m in re.finditer(r"\r\n|\n|\r", code)]

        def site(m, event, kind=kind, where=where, lines=lines):
            return dict(
                pou=obj["name"],
                language=kind,
                **where,
                line=1 + bisect_right(lines, m.start()),
                event=event,
            )

        rows = []
        for call in CALL.finditer(code):
            table, expr = _call_args(code, call.end())
            candidates.add(re.sub(r"\s+", "", table).casefold())
            inst = call[1][:4].upper()
            literal = int(expr) if re.fullmatch(r"(?:[+-]?[0-9]{1,10})", expr) else None
            channel = literal if literal in range(4) else None
            row = site(call, "call") | dict(
                instruction=inst, table=table, channel=channel, channel_expression=expr
            )
            if declared := types.get(table.casefold()):
                row.update(motion_type=declared[1], dut_matches=inst == declared[0])
            if literal is not None and channel is None:
                row["issue"] = "FP0R 通道范围为 0..3"
            rows.append(row)
        for m in ASSIGN.finditer(code):
            table = re.sub(r"\s+", "", m[1])
            field = m[2]
            expr = " ".join(m[3].split())
            row = site(m, "assignment") | dict(table=table, field=field, expression=expr)
            if field.lower() == "dwcontrolcode" and (declared := types.get(table.casefold())):
                inst, kind_id = declared
                row.update(instruction=inst, motion_type=kind_id)
                if HEX.fullmatch(expr) or re.fullmatch(r"[0-9]{1,10}", expr):
                    try:
                        info = decode(inst, int(expr) if expr.isdecimal() else expr, motion_type=kind_id)
                        row.update(
                            code=info["code"],
                            mode=info["mode"],
                            output=info["output"],
                            calculation_only=info["calculation_only"],
                        )
                    except ValueError as e:
                        row["issue"] = str(e)
            rows.append(row)
        for ref in REF.finditer(code):
            rows.append(
                site(ref, "feedback_reference") | dict(variable=ref[0], channel=int(ref[1] or ref[2]))
            )
        events.extend(sorted(rows, key=lambda x: x["line"]))
    for event in events:
        if event["event"] != "assignment" or event["table"].casefold() in candidates:
            yield event


def analyze(project, pou, offset, limit):
    check(1 <= limit <= 100 and offset >= 0, "offset 从 0 开始，limit 为 1..100")
    # List candidate assignments separately. Branch and preprocessor paths are not evaluated.
    rows = []
    names = []
    for key, source in project.sources.items():
        obj = project.entries[key]
        if pou and obj["name"].casefold() != pou.casefold():
            continue
        names.append(obj["name"])
        if not re.search(r"F17[12]_PulseOutput|PulseChannel[0-3]|dwControlCode", source, re.I):
            continue
        rows.extend(_logic_rows(obj, source))
    check(not pou or names, "未找到该 POU 的正文")
    return page(rows, offset, limit) | dict(
        plc=project.plc,
        scanned=len(names),
        note="列出 ST 和内嵌 ST 中的候选调用、赋值与反馈引用。图形块只定位调用。未计算运行分支、预处理条件、别名和动态表达式，不能按文本顺序推断生效值。",
    )


def simulate(
    instruction,
    control_code,
    times_ms,
    initial_hz,
    target_hz,
    acceleration_ms,
    deceleration_ms,
    start_position=0,
    target_value=None,
    stop_ms=None,
    channel=0,
    motion_type=None,
):
    """Continuous time idealization of FP0R §8.4.17, not the PLC's 30-step tables."""
    control = decode(instruction, control_code, channel, motion_type)
    check(
        1 <= len(times_ms) <= 256
        and all(0 <= t <= 2_147_483_647 for t in times_ms)
        and times_ms == sorted(set(times_ms)),
        "采样时间须为 1..256 个递增的非负整数毫秒",
    )
    check(
        1 <= initial_hz <= target_hz <= 50000 and (initial_hz >= 46 or target_hz <= 10000),
        "速度需满足 1 ≤ 初速 ≤ 目标速度 ≤ 50000 Hz，初速低于 46 Hz 时目标上限 10000 Hz",
    )
    check(
        1 <= acceleration_ms <= 32760 and 1 <= deceleration_ms <= 32760, "加减速时间范围为 1..32760 ms"
    )
    check(-LIMIT <= start_position < LIMIT, "初始坐标超出 DINT")
    mode = control["mode"]
    jog = mode in JOG
    if jog:
        check(target_value is None, "F172 0 型没有目标位置")
        check(stop_ms is None or 0 <= stop_ms < LIMIT, "点动松开时间须为非负毫秒")
        sign = 1 if mode == "forward" else -1
        distance = None
    else:
        check(
            target_value is not None and -LIMIT <= target_value < LIMIT, "需要 DINT 范围的 target_value"
        )
        check(stop_ms is None, "stop_ms 仅适用于 F172 0 型")
        delta = target_value - start_position if mode == "absolute" else target_value
        check(
            -LIMIT <= start_position + delta < LIMIT and -LIMIT <= delta < LIMIT,
            "距离或目标位置超出 DINT",
        )
        distance = abs(delta)
        sign = (delta > 0) - (delta < 0)

    # With no speed delta this is a rectangular profile, including 50000/50000.
    reference = target_hz if instruction == "F171" and control["motion_type"] == 0 else 50000
    ramp = reference - initial_hz
    up = ramp / acceleration_ms
    down = ramp / deceleration_ms
    peak = float(target_hz)
    rise = (peak - initial_hz) / up if up else 0.0
    fall = (peak - initial_hz) / down if down else 0.0
    if jog:
        if stop_ms is not None and stop_ms < rise:
            rise = stop_ms
            peak = initial_hz + rise * up
            fall = (peak - initial_hz) / down
        flat = None if stop_ms is None else stop_ms - rise
    else:
        ramps = (initial_hz + peak) * (rise + fall) / 2000
        if ramps > distance:
            # A short point-to-point move cannot reach the requested cruise speed.
            peak = math.sqrt(initial_hz**2 + 2000 * distance / (1 / up + 1 / down))
            rise = (peak - initial_hz) / up
            fall = (peak - initial_hz) / down
            flat = 0.0
        else:
            flat = (distance - ramps) * 1000 / peak
    end = None if flat is None else rise + flat + fall

    def at(t):
        if end is not None and t >= end:
            total = (
                distance
                if distance is not None
                else (initial_hz + peak) * (rise + fall) / 2000 + peak * flat / 1000
            )
            return "done", 0.0, total
        if t < rise:
            hz = initial_hz + up * t
            return "accelerate", hz, (initial_hz + hz) * t / 2000
        base = (initial_hz + peak) * rise / 2000
        if flat is None or t < rise + flat:
            return "cruise", peak, base + peak * (t - rise) / 1000
        dt = t - rise - flat
        hz = peak - down * dt
        return "decelerate", hz, base + peak * flat / 1000 + (peak + hz) * dt / 2000

    calc = control["calculation_only"]

    def position(count):
        value = start_position + sign * math.floor(count + 1e-9)
        check(-LIMIT <= value < LIMIT, "该采样或结束时的脉冲位置超出 DINT")
        return value

    samples = []
    for t in times_ms:
        phase, hz, count = at(t)
        pos = position(count)
        samples.append(
            dict(
                time_ms=t,
                phase=phase,
                planned_signed_hz=round(sign * hz, 6),
                planned_position=pos,
                position=start_position if calc else pos,
                emitting=not calc and phase != "done",
            )
        )
    return dict(
        control=control,
        model="continuous_linear_ramps",
        offline=True,
        samples=samples,
        planned_end_position=None if end is None else position(at(end)[2]),
        planned_end_ms=None if end is None else round(end, 6),
        peak_hz=round(peak, 6),
        ramp_reference_hz=reference,
        note="仅估算一次启动的单轴理想脉冲曲线，指令已使能。未模拟硬件速度表、扫描延迟、速度校正、传感器或外部停止。仅计算时保留初始坐标。",
    )


def register(tool, read, ws):
    @tool(read)
    def decode_motion_control(
        instruction: Instruction,
        control_code: StrictInt | str,
        channel: StrictInt = 0,
        motion_type: StrictInt | None = None,
        variant: Variant = "standard",
    ) -> dict[str, object]:
        """解读 FP0R F171 梯形定位或 F172 JOG 的 32 位控制字，如 16#10000010。若传 Pro7 DUT 低三位须另传 motion_type=0/1。F171 的 JOG 定位需 variant=jog_positioning 和完整 H1010/H1011 表头。"""
        return decode(instruction, control_code, channel, motion_type, variant=variant)

    @tool(read)
    def encode_motion_control(
        instruction: Instruction,
        mode: Mode,
        output: Output = "cw_ccw",
        motion_type: StrictInt = 0,
        calculation_only: StrictBool = False,
        interrupt: StrictBool = False,
        channel: StrictInt = 0,
        variant: Variant = "standard",
    ) -> dict[str, object]:
        """离线生成 FP0R 控制字。F172 0 型用 forward/reverse，其余用 relative/absolute。cw_ccw 双脉冲，forward_off 或 forward_on 选择正向时的方向电平。F171 的 variant=jog_positioning 仅支持 relative 主程序。"""
        return encode(
            instruction, mode, output, motion_type, calculation_only, interrupt, channel, variant=variant
        )

    @tool(read)
    def inspect_axis_configuration(channel: StrictInt | None = None) -> dict[str, object]:
        """读 FP0R .pro 的脉冲通道原始配置、Y 端子、忙标志和经过值地址。未打开文件时仅返回参考映射。channel=0..3，默认全部。"""
        return configuration(ws.current if ws.project is not None else None, channel)

    @tool(read)
    def analyze_axis_logic(
        pou: str = "", offset: StrictInt = 0, limit: StrictInt = 50
    ) -> dict[str, object]:
        """从当前 Pro7 工程定位 FP0R F171 梯形定位、F172 JOG 的调用、ST 参数表赋值和反馈引用。按 POU 筛选，limit 1..100。仅解码已知局部 DUT 常量，不执行源码。"""
        return analyze(ws.current, pou, offset, limit)

    @tool(read)
    def simulate_axis_motion(
        instruction: Instruction,
        control_code: StrictInt | str,
        times_ms: list[StrictInt],
        initial_hz: StrictInt,
        target_hz: StrictInt,
        acceleration_ms: StrictInt,
        deceleration_ms: StrictInt,
        start_position: StrictInt = 0,
        target_value: StrictInt | None = None,
        stop_ms: StrictInt | None = None,
        channel: StrictInt = 0,
        motion_type: StrictInt | None = None,
    ) -> dict[str, object]:
        """按启动后的累计毫秒 times_ms 估算 FP0R 单轴理想加减速曲线。F172 0 型可用 stop_ms 指定松开时刻，其他类型需 target_value（脉冲）。不模拟硬件时序或机构反馈，不连接 PLC。"""
        return simulate(
            instruction,
            control_code,
            times_ms,
            initial_hz,
            target_hz,
            acceleration_ms,
            deceleration_ms,
            start_position,
            target_value,
            stop_ms,
            channel,
            motion_type,
        )
