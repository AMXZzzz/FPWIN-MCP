"""Reversible contact groups and measured Pro7 LD_GR data boxes."""

import re
from collections import defaultdict

from . import ld_gr_catalog
from .fpx_parallel import _output_fields
from .project import body_span, check, network_type

HEIGHT = re.compile(r"(?m)^[ \t]*NETWORK_HEIGHT\s*:=\s*(\d+)\s*;")
# Measured Pro7 pin types in program argument order. The prefix determines
# both the spelling of an address and the number of words it occupies.
BOXES = {
    "F0": ("F0_MV", 6, ("", "")),
    "F1": ("F1_DMV", 6, ("D", "D")),
    "F11": ("F11_COPY", 7, ("", "", "")),
    "F23": ("F23_DADD2", 7, ("D", "D", "D")),
    "F27": ("F27_SUB2", 6, ("", "", "")),
    "F28": ("F28_DSUB2", 7, ("D", "D", "D")),
    "F30": ("F30_MUL", 6, ("", "", "D")),
    "F31": ("F31_DMUL", 7, ("D", "D", "D")),
    "F33": ("F33_DDIV", 6, ("D", "D", "D")),
    "F35": ("F35_INC", 6, ("",)),
    "F36": ("F36_DINC", 6, ("D",)),
    "F39": ("F39_DMULD", 7, ("D", "D", "D")),
    "F310": ("F310_FADD", 7, ("R", "R", "R")),
    "F311": ("F311_FSUB", 7, ("R", "R", "R")),
    "F312": ("F312_FMUL", 7, ("R", "R", "R")),
    "F313": ("F313_FDIV", 6, ("R", "R", "R")),
    "F326": ("F326_DFLT", 7, ("D", "R")),
    "F332": ("F332_DROFF", 7, ("R", "D")),
}
# Exact LD_GR converter pin order. F385's offset is an input despite the
# lowercase d in its pin name. Only F384 has a right-side DT destination.
POSITIONING = {
    "F380": (
        "F380_Positioning_Start",
        14,
        "?DEN?Ds1_Channel?Ds2_TableNumber?Ds3_OutputCalculationOnly?AENO",
        ("H", "K", "K"),
    ),
    "F381": ("F381_Positioning_Jog", 12, "?DEN?Ds1_Channel?Ds3_DirectionReverse?AENO", ("KH", "K")),
    "F382": ("F382_Positioning_Home", 12, "?DEN?Ds1_Channel?AENO", ("K",)),
    "F384": (
        "F384_POS_READ_DATA",
        13,
        "?DEN?Ds1_ChannelAndArea?Ds2_Offset?Dn_Number?AENO?Cd_Start",
        ("H", "K", "K", "DT"),
    ),
    "F385": (
        "F385_POS_WRITE_DATA",
        12,
        "?DEN?Ds1_ChannelAndArea?Ds2_Start?Dn_Number?Dd_Offset?AENO",
        ("H", "DT", "K", "KH"),
    ),
}
TIMERS = {"TMX": ("TM_100ms", 7), "TMY": ("TM_1s", 5), "TMR": ("TM_10ms", 6)}
TIMER_MODES = {name: mode for mode, (name, _) in TIMERS.items()}


SYSTEM_CONTACTS = {
    "sys_bTrue",
    "sys_bFalse",
    "sys_bIsFirstScanOfSfcStep",
    "sys_bIsFirstScan",
    "sys_bPulse100ms",
    "sys_bPulse200ms",
    "sys_bPulse1s",
    "sys_bPulse2s",
}
COMPARISON = re.compile(r"(D?)DT([0-9]{1,5}) (<>|<=|>=|=|<|>) ((?:D?DT)?[0-9]{1,10}|-[0-9]{1,10})")


def _comparison(stage):
    check(set(stage) == {"compare", "bits", "left", "right"}, "比较条件字段不完整")
    bits = stage["bits"]
    op = stage["compare"]
    check(
        type(bits) is int and bits in (16, 32) and op in ("=", "<>", "<", ">", "<=", ">="),
        "比较参数错误",
    )
    values = []
    for i, arg in enumerate((stage["left"], stage["right"])):
        check(isinstance(arg, str), "比较条件需要字符串")
        if i and re.fullmatch(r"K(?:0|-?[1-9][0-9]{0,9})", arg):
            check(-(1 << (bits - 1)) <= int(arg[1:]) < (1 << (bits - 1)), "比较常量越界")
            values.append(arg[1:])
        else:
            check(
                re.fullmatch(r"DT(?:0|[1-9][0-9]{0,4})", arg) and int(arg[2:]) + bits // 16 <= 65536,
                "比较条件需要有效 DT",
            )
            values.append(("D" if bits == 32 else "") + arg)
    return f"{values[0]} {op} {values[1]}"


def _timer(out, x, y=0):
    check(set(out) == {"timer", "mode", "preset"}, "定时器需要 timer、mode 和 preset")
    _output_fields(out)
    title, width = TIMERS[out["mode"]]
    timer = out["timer"]
    preset = out["preset"]
    check(re.fullmatch(r"T(?:0|[1-9][0-9]{0,3})", timer), "定时器地址格式错误")
    check(re.fullmatch(r"(?:K|DT)(?:0|[1-9][0-9]{0,4})", preset), "定时器需要非负 K 或 DT")
    if preset.startswith("K"):
        check(int(preset[1:]) <= 32767, "K 常量超出已验证范围")
        preset = preset[1:]
    return [
        f"B(B_F,{title}!,,{x},{y},{x + width},{y + 5},,?Dstart?HNum?DSV?AT);",
        f"B(B_VARIN,,{timer[1:]},{x - 2},{y + 2},{x},{y + 4},);",
        f"B(B_VARIN,,{preset},{x - 2},{y + 3},{x},{y + 5},);",
    ]


def _positioning(out, x, y):
    fn = out["function"]
    title, width, pins, types = POSITIONING[fn]
    _output_fields(out)  # Includes the FP-XH table, direction, area and offset checks.
    args = out["operands"]
    height = 3 + len(args) - (fn == "F384")
    right = x + width
    records = [f"B(B_F,{title}!,,{x},{y},{right},{y + height},,{pins});"]
    for i, (arg, allowed) in enumerate(zip(args, types, strict=True)):
        if allowed == "DT":
            check(
                re.fullmatch(r"DT(?:0|[1-9][0-9]{0,4})", arg)
                and int(arg[2:]) + int(args[2][1:]) <= 32765,
                "FP-XH 定位传送须在 DT0..DT32764 内",
            )
            value = arg
        elif "H" in allowed and re.fullmatch(r"H(?:0|[1-9A-F][0-9A-F]{0,3})", arg):
            value = "16#" + arg[1:]
        else:
            check(
                "K" in allowed and re.fullmatch(r"K(?:0|[1-9][0-9]{0,4})", arg),
                f"{fn} 第 {i + 1} 个操作数不符合已核对的常量类型",
            )
            value = arg[1:]
        if fn == "F384" and i == 3:
            records.append(f"B(B_VAROUT,,{value},{right},{y + 2},{right + 2},{y + 4},);")
        else:
            records.append(f"B(B_VARIN,,{value},{x - 2},{y + 2 + i},{x},{y + 4 + i},);")
    return height, records


def _box(out, x, y=0):
    fn = out.get("function")
    check(
        isinstance(fn, str)
        and (fn in BOXES or fn in POSITIONING or fn in ld_gr_catalog.PINS)
        and set(out) == {"function", "operands"},
        "该 LD_GR 框不在可核对的引脚表内，请按 redraw 返回值核对参数",
    )
    if fn in POSITIONING:
        return _positioning(out, x, y)
    args = out["operands"]
    if fn in ld_gr_catalog.PINS:
        _output_fields(out)
        return ld_gr_catalog.box(fn, args, x, y)
    if fn == "F310":
        # This is a Pro7 RDT box, independent of the native .fpx authoring subset.
        check(
            isinstance(args, list)
            and len(args) == 3
            and all(isinstance(a, str) and re.fullmatch(r"DT(?:0|[1-9][0-9]{0,4})", a) for a in args),
            "F310 需要三个直接 DT 双字首地址",
        )
    else:
        _output_fields(out)
    title, width, prefixes = BOXES[fn]
    right = x + width
    inputs = 1 if fn == "F11" else len(prefixes) - 1
    pins = (
        "?DEN?Ds?AENO?Cd1_Start?Cd2_End"
        if fn == "F11"
        else ("?DEN?AENO?Cd", "?DEN?D@'s'?AENO?Cd", "?DEN?D@'s1'?Ds2?AENO?Cd")[inputs]
    )
    height = 5 if len(prefixes) == 3 else 4
    result = [f"B(B_F,{title}!,,{x},{y},{right},{y + height},,{pins});"]
    for i, (arg, prefix) in enumerate(zip(args, prefixes, strict=True)):
        check(
            re.fullmatch(r"(?:(?:DT|WR|K)(?:0|[1-9][0-9]{0,9})|K-[1-9][0-9]{0,4})", arg),
            "LD_GR 仅支持直接 DT、WR 和 K 整数",
        )
        reading = i < inputs
        kind, left, row = ("B_VARIN", x - 2, 2 + i) if reading else ("B_VAROUT", right, 2 + i - inputs)
        row += y
        if arg.startswith("K"):
            check(
                (0 if prefix else -32768) <= int(arg[1:]) < (1 << (31 if prefix else 15)),
                "K 常量超出已验证范围",
            )
            operand = arg[1:]
        else:
            words = 4 if fn == "F31" and not reading else 2 if prefix else 1
            check(int(arg[2:]) + words <= (256 if arg.startswith("WR") else 65536), "操作数范围不完整")
            operand = prefix + arg
        result.append(f"B({kind},,{operand},{left},{row},{left + 2},{row + 2},);")
    return height, result


def _coil(out, x, y):
    from .gr7_ladder import _device

    flag = out.get("flags", "")
    check(
        (set(out) == {"coil"} or set(out) == {"coil", "flags"} and flag in ("S", "E"))
        and isinstance(out["coil"], str)
        and _device("B_COIL", flag, out["coil"]),
        "LD_GR 输出支持普通、置位 S、复位 E 的 Y、R、L 线圈",
    )
    return f"B(B_COIL,,{out['coil']},{x},{y - 1},{x + 2},{y + 1},{flag});"


def _contact(name, x, y):
    from .gr7_ladder import _device

    if isinstance(name, dict):
        check(
            set(name) == {"contact", "flags"}
            and isinstance(name["contact"], str)
            and name["flags"] in ("R", "F"),
            "边沿触点需要 contact 和 R 或 F 标志",
        )
        value, flag = name["contact"], name["flags"]
    else:
        check(isinstance(name, str), "LD_GR 触点需要地址字符串")
        value = name.removeprefix("/")
        flag = "N" if value != name else ""
    check(value in SYSTEM_CONTACTS or _device("B_CONTACT", flag, value), "LD_GR 触点格式错误")
    return f"B(B_CONTACT,,{value},{x},{y - 1},{x + 2},{y + 1},{flag});"


def _leaf(out, left, y):
    if "coil" in out:
        x = left + 2
        return x, 3, [_coil(out, x, y + 2)]
    x = left + 6
    height, records = (5, _timer(out, x, y)) if "timer" in out else _box(out, x, y)
    return x, height, records


def _parallel(stages, outputs, newline):
    """Left-rail branches in native converter order, with variable row heights."""
    paths = stages[0]["parallel"]
    shared = set(outputs[0]) == {"branches"}
    check(
        set(stages[0]) == {"parallel"}
        and isinstance(paths, list)
        and 2 <= len(paths) <= (8 if shared else 4)
        and all(isinstance(path, list) and 1 <= len(path) <= 9 for path in paths)
        and len(outputs) == 1,
        "紧凑并联需要 2..4 条非空支路及一个输出，共用总线时最多 8 条输入支路",
    )
    width = max(map(len, paths))
    suffix = stages[1:]
    check(width + len(suffix) <= 9, "LD_GR 条件总宽度超过 9 列")
    bus = 1 + 6 * width
    blocks, wires = [], []

    def path(names, start, y, end):
        last = start
        for i, name in enumerate(names):
            x = start + 2 + 6 * i
            blocks.append(_contact(name, x, y))
            wires.append(f"L({last},{y},{x},{y});")
            last = x + 2
        wires.append(f"L({last},{y},{end},{y});")

    if shared:
        branches = outputs[0]["branches"]
        check(
            not suffix
            and isinstance(branches, list)
            and 2 <= len(branches) <= 16
            and all(isinstance(b, dict) for b in branches),
            "汇合总线需 2..16 个独立输出",
        )
    else:
        branches = [dict(outputs[0], contacts=suffix)]
    height = 0
    last = 2
    for i in range(max(len(paths), len(branches))):
        y = height + 2
        if i < len(paths):
            path(paths[i], 1, y, bus)
        if i:
            wires.append(f"L({bus},{last},{bus},{y});")
        last = y
        if i < len(branches):
            out = branches[i].copy()
            names = out.pop("contacts", [])
            check(isinstance(names, list) and width + len(names) <= 9, "输出触点超出条件总宽度")
            x, h, records = _leaf(out, bus + 6 * len(names), height)
            path(names, bus, y, x)
            blocks.extend(records)
        else:
            h = 3
        height += h
    return height, newline.join([*blocks, *wires, f"L(1,0,1,{height});", ""])


def _stack(branches, left, previous, blocks, wires):
    """Pro7 advances by the preceding block height on a shared enable bus."""
    check(isinstance(branches, list) and 2 <= len(branches) <= 16, "紧凑输出需要 2..16 条支路")
    y, last = 0, 2
    for out in branches:
        check(isinstance(out, dict), "输出支路格式错误")
        x, height, records = _leaf(out, left, y)
        blocks.extend(records)
        split = "coil" in out or "timer" in out
        if y:
            wires.append(f"L({left},{last},{left},{y + 2});")
        elif split:
            wires.append(f"L({previous},2,{left},2);")
        else:
            wires.append(f"L({previous},2,{x},2);")
        if y or split:
            wires.append(f"L({left},{y + 2},{x},{y + 2});")
        last = y + 2
        y += height
    return y


def _step(stages, outputs, newline):
    step = stages[0]["step_start"]
    check(
        len(stages) == len(outputs) == 1
        and set(stages[0]) == {"step_start"}
        and type(step) is int
        and 0 <= step < 1000
        and set(outputs[0]) == {"coil"}
        and isinstance(outputs[0]["coil"], str)
        and outputs[0]["coil"].startswith("R"),
        "SSTP 前缀仅支持原位普通 R 线圈",
    )
    return 7, newline.join(
        [
            "B(B_F,SSTP_STEP_START!,,7,0,17,4,,?DEN?HStepNumber?AENO);",
            f"B(B_VARIN,,{step},5,2,7,4,);",
            _coil(outputs[0], 3, 6),
            "L(1,2,7,2);",
            "L(1,6,3,6);",
            "L(1,0,1,7);",
            "",
        ]
    )


def _first(stages):
    return stages[0] if isinstance(stages[0], dict) else {}


def _draw_rows(stages, outputs, newline):
    """A row group can only share the left rail. Never join its output to the next row."""
    from .gr7_ladder import BLOCK, WIRE

    groups = stages[0]["rows"]
    check(
        len(stages) == 1
        and set(stages[0]) == {"rows"}
        and outputs == []
        and isinstance(groups, list)
        and 2 <= len(groups) <= 16,
        "独立行需要 2..16 个完整子网和空 outputs",
    )
    height = 0
    blocks, wires = [], []
    for group in groups:
        check(
            isinstance(group, dict)
            and set(group) == {"stages", "outputs"}
            and isinstance(group["stages"], list)
            and group["stages"]
            and not ({"rows", "step_start", "fixed_graph"} & _first(group["stages"]).keys()),
            "每行应为普通独立网络",
        )
        h, content = _draw(group["stages"], group["outputs"], newline)
        check(not _motion_slots(group), "独立行不支持定位指令")
        for line in content.splitlines()[:-1]:
            if m := BLOCK.fullmatch(line):
                fields = list(m.groups())
                for i in (4, 6):
                    fields[i] = str(int(fields[i]) + height)
                blocks.append("B(" + ",".join(fields) + ");")
            else:
                a, b, c, d = map(int, WIRE.fullmatch(line).groups())
                wires.append(f"L({a},{b + height},{c},{d + height});")
        height += h
    return height, newline.join([*blocks, *wires, f"L(1,0,1,{height});", ""])


def _draw(stages, outputs, newline):
    check(isinstance(stages, list) and 1 <= len(stages) <= 9, "LD_GR 需 1..9 个条件段")
    if "fixed_graph" in _first(stages):
        check(
            len(stages) == 1 and set(stages[0]) == {"fixed_graph"} and outputs == [],
            "固定图仅接受原位编辑",
        )
        return _draw_fixed(stages[0]["fixed_graph"], newline)
    if "rows" in _first(stages):
        return _draw_rows(stages, outputs, newline)
    check(
        isinstance(outputs, list)
        and 1 <= len(outputs) <= 4
        and all(isinstance(o, dict) for o in outputs),
        "LD_GR 需 1..4 个线圈或一个功能指令",
    )
    if isinstance(stages[0], dict) and "step_start" in stages[0]:
        return _step(stages, outputs, newline)
    if isinstance(stages[0], dict) and "parallel" in stages[0]:
        return _parallel(stages, outputs, newline)
    blocks, wires, buses = [], [], {}
    previous = 1
    col = 0
    height = 3
    edge = stages[-1] in ({"edge": "DF"}, {"edge": "DFN"})
    if edge:
        check(
            len(stages) == 2
            and isinstance(stages[0], str)
            and len(outputs) == 1
            and "coil" in outputs[0],
            "DF、DFN 仅支持单触点及单个线圈",
        )
        edge = stages[-1]["edge"]
        stages = stages[:-1]

    def wire(a, b, y):
        if a != b:
            wires.append(f"L({a},{y},{b},{y});")

    def bus(x, rows):
        if x != 1 and rows > 1:
            buses[x] = max(buses.get(x, 0), 2 + 4 * (rows - 1))

    shift = 0
    for index, stage in enumerate(stages):
        if isinstance(stage, dict) and "timer" in stage:
            check(
                index
                and all(isinstance(s, str) for j, s in enumerate(stages) if j != index)
                and len(outputs) == 1
                and "coil" in outputs[0]
                and stage.get("mode") in ("TMX", "TMY"),
                "定时器输出串接线圈时，仅支持普通串联触点和一个 TMX 或 TMY",
            )
            x = 7 + 6 * col
            blocks.extend(_timer(stage, x))
            wire(previous, x, 2)
            previous = x + TIMERS[stage["mode"]][1]
            # Distance from TMX/TMY to the next element in measured Pro7 rows.
            shift = 24 if stage["mode"] == "TMX" else 18
            height = 5
            continue
        if isinstance(stage, dict) and "contact" not in stage:
            check(not any(isinstance(s, list) for s in stages), "LD_GR 比较条件限串联")
            value = _comparison(stage)
            x = 7 + 6 * col + shift
            blocks.append(f"B(B_CONTACT,,{value},{x},1,{x + 2},3,);")
            wire(previous, x, 2)
            previous = x + 2
            col += 1
            shift += 8
            continue
        parallel = isinstance(stage, list)
        if parallel:
            check(
                2 <= len(stage) <= 4
                and all(isinstance(path, list) and 1 <= len(path) <= 9 for path in stage),
                "每个并联段需要 2..4 条非空串联支路",
            )
        paths = stage if parallel else [[stage]]
        width = max(map(len, paths))
        check(col + width <= 9, "LD_GR 条件总宽度超过 9 列")
        left = 1 + 6 * col + shift
        right = left + 6 * width
        if parallel:
            wire(previous, left, 2)
            bus(left, len(paths))
            bus(right, len(paths))
        for j, path in enumerate(paths):
            last = left if parallel else previous
            y = 2 + 4 * j
            height = max(height, y + 1)
            for i, contact in enumerate(path):
                x = left + 2 + 6 * i
                blocks.append(_contact(contact, x, y))
                wire(last, x, y)
                last = x + 2
            if parallel:
                wire(last, right, y)
        previous = right if parallel else last
        col += width
    if edge:
        blocks.append(f"B(B_F,{edge}!,,8,0,13,3,,?Di?Co);")
        wire(previous, 8, 2)
        col, previous = 3, 13
    if len(outputs) == 1 and set(outputs[0]) == {"branches"}:
        check(not any(isinstance(s, list) for s in stages), "紧凑输出仅支持串联条件")
        height = _stack(outputs[0]["branches"], 1 + 6 * col + shift, previous, blocks, wires)
    elif len(outputs) == 1 and ("function" in outputs[0] or "timer" in outputs[0]):
        x = 7 + 6 * col + shift
        out = outputs[0]
        h, records = (5, _timer(out, x)) if "timer" in out else _box(out, x)
        blocks.extend(records)
        height = max(h, height)
        wire(previous, x, 2)
    else:
        left = 1 + 6 * col + shift
        if len(outputs) > 1:
            wire(previous, left, 2)
            bus(left, len(outputs))
            previous = left
        for j, o in enumerate(outputs):
            x, y = left + 2, 2 + 4 * j
            height = max(height, y + 1)
            blocks.append(_coil(o, x, y))
            wire(previous, x, y)
    wires.extend(f"L({x},2,{x},{end});" for x, end in sorted(buses.items()))
    return height, newline.join([*blocks, *wires, f"L(1,0,1,{height});", ""])


def _read(rows):
    # A lower path begins at the first occupied column and terminates at
    # the right bus (x = 1 + 6*n). Canonical redraw verifies every link.
    grid = {}
    serial = []
    outputs = []
    args = None
    edge = None
    compact = False
    ends = []
    below = {}
    bus = None
    timer_at = None
    top_coil = False
    layout = []
    starts = []
    for r in rows:
        kind = r["kind"]
        if kind == "B_CONTACT":
            x, y = r["rect"][:2]
            check(3 <= x <= 119 and 1 <= y <= 112, "触点在范围外")
            contact = ("/" if r["flags"] == "N" else "") + r["operand"]
            if r["flags"] in ("R", "F"):
                contact = dict(contact=r["operand"], flags=r["flags"])
            layout.append((x, y + 1, contact))
            if outputs and y > 1:
                below.setdefault(y, []).append(contact)
                continue
            if isinstance(contact, str) and (m := COMPARISON.fullmatch(contact)):
                right = m[4]
                contact = dict(
                    compare=m[3],
                    bits=32 if m[1] else 16,
                    left="DT" + m[2],
                    right=right.removeprefix("D")
                    if right.startswith("DDT")
                    else right
                    if right.startswith("DT")
                    else "K" + right,
                )
            grid[(y - 1) // 4, (x - 3) // 6] = contact
            if y == 1:
                serial.append(contact)
        elif kind == "wire":
            x, y, right, end = r["points"]
            if x == right and x > 1 and x % 6 == 1 and y == 2 and end > y:
                bus = (x - 1) // 6
            if y == end == 6 and x % 6 == 5 and right % 6 == 1 and right > x:
                ends.append((right - 1) // 6)
        elif kind == "B_COIL":
            starts.append(r["rect"][1] + 1)
            top_coil = r["rect"][1] == 1
            if outputs and r["rect"][1] == 4:
                compact = True
            outputs.append(dict(coil=r["operand"]))
            if r["flags"]:
                outputs[-1]["flags"] = r["flags"]
        elif kind == "B_F":
            name = r.get("mnemonic", r["instruction"])
            if name in TIMER_MODES:
                timer_at = len(serial)
            if name in ("DF", "DFN"):
                edge = name
            else:
                starts.append(r["rect"][1] + 2)
                args = []
                outputs.append(dict(function=name, operands=args))
                compact = True
        elif kind in ("B_VARIN", "B_VAROUT"):
            check(args is not None, "功能指令缺失")
            value = r["operand"]
            if re.fullmatch(r"16#[0-9A-F]{1,4}", value):
                args.append("H" + value[3:])
                continue
            args.append(
                value[1:]
                if value.startswith(("DDT", "DWR", "RDT"))
                else ("K" + value if re.fullmatch(r"-?[0-9]+", value) else value)
            )
        else:
            return None
    for i, out in enumerate(outputs):
        if out.get("function") in ld_gr_catalog.PINS:
            out["operands"] = ld_gr_catalog.from_pins(out["function"], out["operands"])
        if out.get("function") in TIMER_MODES:
            args = out["operands"]
            check(len(args) == 2 and args[0].startswith("K"), "定时器参数无效")
            outputs[i] = dict(timer="T" + args[0][1:], mode=TIMER_MODES[out["function"]], preset=args[1])
    if len(outputs) == 2 and outputs[0].get("function") == "SSTP_STEP_START" and "coil" in outputs[1]:
        args = outputs[0]["operands"]
        check(len(args) == 1 and re.fullmatch(r"K[0-9]{1,3}", args[0]), "SSTP 步号错误")
        return dict(stages=[{"step_start": int(args[0][1:])}], outputs=outputs[1:])
    if below and bus and len(outputs) >= 2 and not edge and not top_coil:
        split = 1 + 6 * bus
        paths = {}
        tails = {}
        for x, y, contact in layout:
            side = paths if x < split else tails
            side.setdefault(y, []).append(contact)
        for out, y in zip(outputs, starts, strict=True):
            if y in tails:
                out["contacts"] = tails[y]
        return dict(stages=[{"parallel": list(paths.values())}], outputs=[dict(branches=outputs)])
    if timer_at and top_coil and len(outputs) == 2 and "timer" in outputs[0] and "coil" in outputs[1]:
        serial.insert(timer_at, outputs.pop(0))
    elif compact and len(outputs) > 1:
        outputs = [dict(branches=outputs)]
    top = [col for row, col in grid if row == 0]
    check(top, "缺少主支路")
    if below:
        check(bus is not None and not edge, "无法确定紧凑并联汇合点")
        paths = [[grid[0, j] for j in top if j < bus], *below.values()]
        stages = [{"parallel": paths}, *(grid[0, j] for j in top if j >= bus)]
        return dict(stages=stages, outputs=outputs)
    stages = []
    start = 0
    for end in sorted(ends):
        lower = [col for row, col in grid if row == 1 and start <= col < end]
        check(lower and end <= 9, "缺少并联支路")
        left = min(lower)
        stages.extend(grid[0, j] for j in range(start, left))
        paths = [[grid[i, j] for j in range(left, end) if (i, j) in grid] for i in range(4)]
        stages.append([p for p in paths if p])
        start = end
    stages.extend((grid[0, j] for j in range(start, max(top) + 1)) if ends else serial)
    if edge:
        stages.append({"edge": edge})
    return dict(stages=stages, outputs=outputs)


def _read_rows(rows):
    """Choose cut lines only where no component or non-rail conductor crosses."""
    starts = set()
    parts = []
    for row in rows:
        if row["kind"] == "wire":
            x, y, u, v = row["points"]
            if x == u == 1:
                continue
            if x == 1 and y == v and u > 1:
                starts.add(y - 2)
            key = "points"
        else:
            if "rect" not in row or row.get("mnemonic") in POSITIONING:
                return None
            key = "rect"
        p = row[key]
        parts.append((row, key, min(p[1], p[3]), max(p[1], p[3])))
    if 0 not in starts or len(starts) < 2:
        return None
    cuts = [s for s in sorted(starts) if not any(lo < s < hi for _, _, lo, hi in parts)]
    check(2 <= len(cuts) <= 16 and cuts[0] == 0, "无法确认独立行边界")
    groups = []
    for i, offset in enumerate(cuts):
        records = []
        for row, key, lo, _ in parts:
            if lo < offset or i + 1 < len(cuts) and lo >= cuts[i + 1]:
                continue
            x, y, u, v = row[key]
            records.append(row | {key: [x, y - offset, u, v - offset]})
        group = _read(records)
        check(group, "无法识别独立行")
        groups.append(group)
    return dict(stages=[dict(rows=groups)], outputs=[])


# These control records may be reproduced in place but never introduced,
# reordered or retargeted. SSTP has its own, more restrictive prefix editor.
CONTROL = {
    "NSTL_NEXT_STEP": (10, "?DEN?HStepNumber?AENO", 1),
    "MC": (6, "?DEN?HNum?AENO", 1),
    "SCLR_CLEAR_MULTIPLE_STEPS": (15, "?DEN?HStepNumberFirst?HStepNumberLast?AENO", 2),
}
WR_EQUAL = re.compile(r"WR(0|[1-9][0-9]{0,2}) = (0|[1-9][0-9]{0,4})")


def _fixed_function(name, args):
    if name in CONTROL:
        check(all(re.fullmatch(r"0|[1-9][0-9]{0,2}", a) for a in args), "控制编号格式错误")
        return dict(control=name, numbers=list(map(int, args)))
    if name in ("DF", "DFN"):
        check(not args, "边沿框含未知引脚")
        return dict(edge=name)
    if name in TIMER_MODES:
        check(len(args) == 2 and args[0].isdigit(), "定时器参数无效")
        preset = args[1]
        return dict(
            timer="T" + args[0],
            mode=TIMER_MODES[name],
            preset="K" + preset if preset.isdigit() else preset,
        )
    fn = name.split("_")[0]
    check(fn in BOXES and name == BOXES[fn][0], "固定图包含未知指令")
    values = []
    for v in args:
        if re.fullmatch(r"-?[0-9]+", v):
            values.append("K" + v)
        else:
            values.append(v[1:] if v.startswith(("DDT", "DWR", "RDT")) else v)
    return dict(function=fn, operands=values)


def _read_fixed(rows):
    """Decode a fixed layout without retaining raw source lines or untyped boxes."""
    cells = []
    wires = []
    i = 0
    while i < len(rows):
        part = rows[i]
        i += 1
        kind = part["kind"]
        if kind == "wire":
            wires.append(part["points"])
            continue
        if kind not in ("B_CONTACT", "B_COIL", "B_F"):
            return None
        x, top = part["rect"][:2]
        cell = dict(x=x, y=top + (2 if kind == "B_F" else 1))
        if kind == "B_F":
            args = []
            while i < len(rows) and rows[i]["kind"] in ("B_VARIN", "B_VAROUT"):
                args.append(rows[i]["operand"])
                i += 1
            cell.update(_fixed_function(part["instruction"], args))
        else:
            cell["contact" if kind == "B_CONTACT" else "coil"] = part["operand"]
            if part["flags"]:
                cell["flags"] = part["flags"]
        cells.append(cell)
    check(wires and wires[-1][:3] == [1, 0, 1], "缺少左母线")
    wires.pop()
    # Strict fallback only for measured controls, through-pins and bridges.
    # Never use a generic layout to repair a malformed simple rung.
    check(
        any("control" in c or "edge" in c or WR_EQUAL.fullmatch(c.get("contact", "")) for c in cells)
        or any(x == u and x > 1 for x, _, u, _ in wires)
        or sum("contact" in c for c in cells) == 10
        or any(
            "timer" in a and b.get("function") == "F0" for a, b in zip(cells, cells[1:], strict=False)
        ),
        "非固定图",
    )
    for c in cells:
        if (
            "contact" in c
            and c["contact"] not in SYSTEM_CONTACTS
            and not COMPARISON.fullmatch(c["contact"])
            and not WR_EQUAL.fullmatch(c["contact"])
        ):
            c["editable"] = "contact"
        elif "coil" in c:
            c["editable"] = "coil"
        elif "timer" in c:
            c["editable"] = "preset"
        elif "function" in c:
            c["editable"] = "operands"
    check(any("editable" in c for c in cells), "没有可编辑元件")
    return dict(stages=[dict(fixed_graph=dict(cells=cells, wires=wires))], outputs=[])


def _fixed_cell(c):
    x, y = c["x"], c["y"]
    flag = c.get("flags", "")
    if "contact" in c:
        value = c["contact"]
        if word := WR_EQUAL.fullmatch(value):
            check(not flag and int(word[1]) <= 255 and int(word[2]) <= 32767, "WR 比较范围异常")
            record = f"B(B_CONTACT,,{value},{x},{y - 1},{x + 2},{y + 1},);"
        elif m := COMPARISON.fullmatch(value):
            right = m[4]
            if right.startswith("DDT"):
                right = right[1:]
            elif not right.startswith("DT"):
                right = "K" + right
            typed = dict(compare=m[3], bits=32 if m[1] else 16, left="DT" + m[2], right=right)
            check(not flag and _comparison(typed) == value, "无法复原比较条件")
            record = f"B(B_CONTACT,,{value},{x},{y - 1},{x + 2},{y + 1},);"
        else:
            name = (
                dict(contact=value, flags=flag)
                if flag in ("R", "F")
                else ("/" if flag == "N" else "") + value
            )
            record = _contact(name, x, y)
        return x + 2, 3, [record]
    if "coil" in c:
        out = dict(coil=c["coil"])
        if flag:
            out["flags"] = flag
        return x + 2, 3, [_coil(out, x, y)]
    if "edge" in c:
        return x + 5, 3, [f"B(B_F,{c['edge']}!,,{x},{y - 2},{x + 5},{y + 1},,?Di?Co);"]
    if "control" in c:
        name = c["control"]
        width, pins, count = CONTROL[name]
        args = c["numbers"]
        check(len(args) == count and (count == 1 or args[0] <= args[1]), "控制框编号或参数数量异常")
        h = count + 3
        records = [f"B(B_F,{name}!,,{x},{y - 2},{x + width},{y - 2 + h},,{pins});"]
        for j, value in enumerate(args):
            records.append(f"B(B_VARIN,,{value},{x - 2},{y + j},{x},{y + j + 2},);")
        return x + width, h, records
    if "timer" in c:
        out = {k: c[k] for k in ("timer", "mode", "preset")}
        return x + TIMERS[c["mode"]][1], 5, _timer(out, x, y - 2)
    fn = c["function"]
    height, records = _box(dict(function=fn, operands=c["operands"]), x, y - 2)
    return x + BOXES[fn][1], height, records


def _fixed_links(spans, wires):
    """Follow rails, contacts and through-pins. Wires may not bridge a component."""
    forward = defaultdict(set)
    backward = defaultdict(set)
    origins = set()
    terminals = set()
    horizontal = defaultdict(list)
    vertical = defaultdict(list)
    junctions = defaultdict(set)
    upper = set()
    pins = set()
    sockets = set()

    def link(a, b):
        forward[a].add(b)
        backward[b].add(a)

    for x, y, u, v in wires:
        check(1 <= x <= u <= 256 and y in spans and v in spans, "导线超出有效行列")
        if y == v and x < u:
            check(all(u <= a or x >= b for a, b, _ in spans[y]), "导线穿过元件")
            check(all(u <= a or x >= b for a, b in horizontal[y]), "水平导线重叠")
            horizontal[y].append((x, u))
            if x == 1:
                origins.add((x, y))
        else:
            check(x == u and x > 1 and y < v, "非法跨行导线")
            check(all(v <= a or y >= b for a, b in vertical[x]), "垂直导线重叠")
            vertical[x].append((y, v))
            for row in spans:
                if y <= row <= v:
                    check(
                        all(
                            x < a or x > b or (row == y and x == b and c.get("edge") == "DFN")
                            for a, b, c in spans[row]
                        ),
                        "跨行导线穿过元件",
                    )
            junctions[y].add(x)
            junctions[v].add(x)
            upper.add((x, y))
    # A long vertical bus can have a tap on an intervening row. Only a
    # horizontal endpoint on the bus is unambiguous. Never join crossings.
    for x, segments in vertical.items():
        for y, v in segments:
            previous = y
            for row, lines in sorted(horizontal.items()):
                if not y < row < v:
                    continue
                check(not any(a < x < b for a, b in lines), "交叉点连接关系不明确")
                if any(x in line for line in lines):
                    junctions[row].add(x)
                    link((x, previous), (x, row))
                    link((x, row), (x, previous))
                    previous = row
            link((x, previous), (x, v))
            link((x, v), (x, previous))
    for y, items in spans.items():
        for a, b, c in items:
            pin = (a, y)
            pins.add(pin)
            if (
                "contact" in c
                or "edge" in c
                or ("timer" in c and any(start == b for start, _ in horizontal[y]))
            ):
                link(pin, (b, y))
                sockets.add((b, y))
            else:
                terminals.add(pin)
    for y, points in junctions.items():
        for x in points:
            check(any(a <= x <= b for a, b in horizontal[y]), "跨行连线没有水平连接点")
    for y, lines in horizontal.items():
        for x, u in lines:
            check(x == 1 or x in junctions[y] or (x, y) in sockets, "未知的输出接点")
            check(u in junctions[y] or (u, y) in pins, "未知的输入接点")
            previous = x
            for j in sorted(junctions[y]):
                if x < j < u:
                    if (j, y) in upper:
                        check(
                            any(a == u and "function" in c for a, _, c in spans[y]), "未确认的上方分接点"
                        )
                    link((previous, y), (j, y))
                    previous = j
            link((previous, y), (u, y))

    def reachable(start, links):
        seen = set()
        stack = list(start)
        while stack:
            point = stack.pop()
            if point not in seen:
                seen.add(point)
                stack.extend(links.get(point, ()))
        return seen

    points = forward.keys() | backward.keys() | pins | sockets
    check(
        origins
        and terminals
        and reachable(origins, forward) == points
        and reachable(terminals, backward) == points,
        "存在悬空、无输出或无法从左母线到达的图元",
    )


def _draw_fixed(graph, newline):
    cells, wires = graph["cells"], graph["wires"]
    check(1 <= len(cells) <= 96 and 1 <= len(wires) <= 256, "固定图过大")
    spans = defaultdict(list)
    height = 0
    blocks = []
    for cell in cells:
        x, y = cell["x"], cell["y"]
        check(1 < x <= 256 and 2 <= y <= 128, "图元超出范围")
        if y not in spans:
            check(y == height + 2, "固定图行距无法核对")
        check(not spans[y] or spans[y][-1][1] < x, "图元重叠或顺序异常")
        right, h, records = _fixed_cell(cell)
        height = max(height, y - 2 + h)
        spans[y].append((x, right, cell))
        blocks.extend(records)
    _fixed_links(spans, wires)
    lines = [f"L({x},{y},{u},{v});" for x, y, u, v in wires]
    return height, newline.join([*blocks, *lines, f"L(1,0,1,{height});", ""])


def definition(block):
    from .gr7_ladder import scan

    if network_type(block) != "LD_GR":
        return None
    a, b = body_span(block)
    if b - a > 8192:
        return None
    try:
        rows = list(scan(block))
    except ValueError:
        return None
    for reader in (_read, _read_rows, _read_fixed):
        try:
            spec = reader(rows)
            if spec and _render(block, **spec) == block:
                return spec
        except (KeyError, ValueError):
            pass
    return None


def _render(block, stages, outputs):
    start, end = body_span(block)
    heading = block[:start]
    matches = list(HEIGHT.finditer(heading))
    check(len(matches) == 1, "LD_GR 网络高度不唯一")
    height, body = _draw(stages, outputs, "\r\n" if block[start:end].endswith("\r\n") else "\n")
    a, b = matches[0].span(1)
    return heading[:a] + str(height) + heading[b:] + body + block[end:]


def _branches(spec):
    outputs = spec["outputs"]
    return outputs[0].get("branches", outputs) if outputs else []


def _motion_slots(spec):
    return [
        (i, out["function"])
        for i, out in enumerate(_branches(spec))
        if out.get("function") in POSITIONING
    ]


def _check_edit(before, after):
    old, new = (_first(spec["stages"]) for spec in (before, after))
    if "rows" in old or "rows" in new:
        a, b = old.get("rows", []), new.get("rows", [])
        check(len(a) == len(b), "不能增删独立行")
        changed = [(x, y) for x, y in zip(a, b, strict=True) if x != y]
        check(len(changed) == 1, "一次只能编辑一个独立行，禁止重排")
        _check_edit(*changed[0])
        return
    check(old.get("step_start") == new.get("step_start"), "SSTP 步号和前缀必须保留")
    slots = _motion_slots(before)
    check(slots == _motion_slots(after), "禁止添加、移除或调换定位指令")
    a, b = _branches(before), _branches(after)
    if slots:
        check(
            before["stages"] == after["stages"] and len(a) == len(b),
            "定位指令须保留原触发条件和输出数量",
        )
        changed = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
        check(len(changed) == 1, "定位网络每次只允许原位修改一个输出")
        i = changed[0]
        check(
            a[i].get("function") in POSITIONING and a[i].get("contacts") == b[i].get("contacts"),
            "仅可修改定位框操作数，须保留支路触点",
        )
    if ("parallel" in old and len(a) > 1) or ("parallel" in new and len(b) > 1):
        x, y = old.get("parallel", []), new.get("parallel", [])
        check(
            len(x) == len(y)
            and len(a) == len(b)
            and sum(u != v for u, v in zip(x + a, y + b, strict=True)) == 1,
            "共用总线每次只允许修改一条支路，禁止重排",
        )


def _fixed_edit(original, stages, outputs):
    before = _first(original["stages"]).get("fixed_graph")
    candidate = _first(stages) if isinstance(stages, list) and stages else {}
    if before is None and "fixed_graph" not in candidate:
        return
    after = candidate.get("fixed_graph")
    check(
        before
        and len(stages) == 1
        and set(candidate) == {"fixed_graph"}
        and outputs == []
        and isinstance(after, dict)
        and after.keys() == before.keys()
        and after["wires"] == before["wires"]
        and isinstance(after["cells"], list)
        and len(before["cells"]) == len(after["cells"]),
        "不能添加、移除或改变固定图连线",
    )
    changed = [(a, b) for a, b in zip(before["cells"], after["cells"], strict=True) if a != b]
    check(len(changed) == 1, "一次仅可修改一个固定图元")
    a, b = changed[0]
    key = a.get("editable")
    check(
        key and isinstance(b, dict) and b.keys() == a.keys() and a | {key: b[key]} == b,
        "固定图只可修改原图标记的参数，步号、引脚、顺序与坐标必须保持",
    )
    x, y = a[key], b[key]
    if key == "operands":
        check(isinstance(y, list) and len(x) == len(y), "操作数数量须保持")
        values = [(old, new) for old, new in zip(x, y, strict=True) if old != new]
        check(len(values) == 1, "一次仅可修改一个操作数")
        x, y = values[0]
    check(isinstance(y, str) and y, "操作数应为地址或常量")
    if key in ("contact", "coil"):
        from .gr7_ladder import _device

        check(
            x[0] == y[0]
            and _device("B_CONTACT" if key == "contact" else "B_COIL", a.get("flags", ""), y),
            "固定图仅允许同类直接地址替换",
        )
    else:
        check(y.startswith("K" if x.startswith("K") else x[:2]), "操作数类型不能改变")


def replace(block, stages, outputs):
    original = definition(block)
    check(original is not None, "只能重画可精确复原的 LD_GR 网络")
    _fixed_edit(original, stages, outputs)
    new = _render(block, stages, outputs)
    check(
        block != new and definition(new) == dict(stages=stages, outputs=outputs),
        "网络未变化或重画回读不符",
    )
    _check_edit(original, dict(stages=stages, outputs=outputs))
    return new
