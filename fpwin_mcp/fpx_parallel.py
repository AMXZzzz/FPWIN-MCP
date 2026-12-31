"""Build nested series and parallel conditions and a common output bus.

Grid links describe the junction on the right of a cell. Adjacent parallel
groups can share a vertical bus, including its intermediate connections.
"""

from __future__ import annotations

import re
import struct

from . import fpx_catalog, fpx_motion
from .fpx import CELL, STACK_HINTS, device_address
from .fpx_data import DT_STEPS, direct_layout, indexed_end
from .fpx_instructions import (
    COMPARE,
    FUNCTIONS,
    TIMERS,
    _record,
    decode,
    fixed_structure,
    instruction_cells,
    matches,
    writable_basic,
)
from .project import check

EMPTY = (0, 0, 0, 0, 0, 0, 0, 65535, 65535)
WIRE = (0, 4, 0, 0, 1, 0, 0x1111, 65535, 65535)
STACK = {m: int(k, 16) for k, m in STACK_HINTS.items()}
LIMIT = 32
CONTACTS = {verb + s for verb in ("ST", "AN", "OR") for s in ("", "/", "↑", "↓")}
TIMER_CODES = {label: device for device, (label, _) in TIMERS.items()}
# Only measured instructions with one DT destination and homogeneous inputs.
WRITE_BITS = {0: 16, 1: 32, 20: 16, 22: 16, 23: 32, 25: 16, 27: 16, 28: 32, 35: 16, 36: 32}
WRITE_BITS.update(dict.fromkeys((2, 17, 32, 34, 37, 65, 66, 67, 68, 84, 85, 87), 16))
WRITE_BITS.update(dict.fromkeys((3, 21, 26, 38, 86, 88), 32))
# Measured operand combinations, independent of a particular CPU's instruction set.
PRODUCTS = {30: 16, 31: 32, 33: 32, 39: 32}
FLOAT_DT = (310, 311, 312, 313, 326, 328, 332)
EDGES = {"DF": 0, "DF/": 1}


def _argument(text, mode, bits, allowed=("DT", "K", "H")):
    check(isinstance(text, str), "指令操作数需要字符串")
    if bits == 16 and "I" in allowed and (r := re.fullmatch(r"I([0-9A-D])", text.upper())):
        return int(r[1], 16), mode, 29, 0
    if (
        bits == 16
        and "IDT" in allowed
        and (r := re.fullmatch(r"I([0-9A-D])DT(0|[1-9][0-9]{0,4})", text.upper()))
    ):
        check(int(r[2]) <= 65535, "变址 DT 超出范围")
        return int(r[2]), mode, 21, 0x100 + 16 * int(r[1], 16)
    if bits == 16 and "K" in allowed and re.fullmatch(r"[kK]-[1-9][0-9]{0,4}", text):
        value = int(text[1:])
        check(value >= -32768, "常量超出 16 位范围")
        return value % (1 << 64), mode, 40, 0x2000
    token = re.fullmatch(r"(DT|WR|WY|K|H)([0-9A-F]{1,10})", text.upper())
    check(token and token[1] in allowed, "操作数类型仅支持 " + "、".join(allowed))
    prefix = token[1]
    check(prefix == "H" or token[2].isdecimal(), "DT 和 K 使用十进制")
    number = int(token[2], 16 if prefix == "H" else 10)
    if prefix == "WY":
        check(number <= 99, "WY 应在已支持的 Y 位范围 WY0..WY99")
        return number, mode, 17, 0
    if prefix == "WR":
        check(number <= 255, "WR 地址超出已核对的范围")
        return number, mode, 18, 0
    if prefix == "DT":
        check(number <= 65535, "DT 地址超出范围")
        return number, mode, 21, 0
    check(number < 1 << bits, f"常量超出 {bits} 位范围")
    return number, mode, 40 if prefix == "K" else 42, 0x2000 if bits == 16 else 0x4000


def _comparison(stage):
    check(
        set(stage) == {"compare", "bits", "left", "right"}, "比较条件需要 compare、bits、left 和 right"
    )
    bits = stage["bits"]
    operator = stage["compare"]
    check(type(bits) is int and bits in (16, 32) and operator in COMPARE, "比较位宽或运算符错误")
    return [
        _argument(
            stage["left"],
            0,
            bits,
            ("DT", "K", "H", "I", "IDT") if bits == 16 else ("DT", "K", "H", "WR"),
        ),
        (0, 16 if bits == 16 else 20, COMPARE.index(operator), 0),
        _argument(stage["right"], 0, bits),
    ]


def _output_fields(branch):
    keys = branch.keys() - {"contacts"}
    if "timer" in branch:
        check(keys == {"timer", "mode", "preset"}, "定时器需要 timer、mode 和 preset")
        device, number = device_address(branch["timer"])
        mode = branch["mode"]
        check(
            device == 4 and isinstance(mode, str) and mode in TIMER_CODES,
            "定时器需要 T 地址和 TMX、TMY 或 TMR 模式",
        )
        preset = _argument(branch["preset"], 0, 16, ("DT", "K"))
        check(preset[0] <= 65535, "定时器预置值不能为负")
        return 11, [(number, 0, TIMER_CODES[mode], 3), preset]
    check(keys == {"function", "operands"}, "F 指令需要 function 和 operands")
    name, args = branch["function"], branch["operands"]
    check(isinstance(name, str) and re.fullmatch(r"F(?:0|[1-9][0-9]{0,2})", name), "F 指令编号错误")
    code = int(name[1:])
    check(
        code in WRITE_BITS
        or code in fpx_catalog.FORMATS
        or code in DT_STEPS
        or code in PRODUCTS
        or code in FLOAT_DT
        or code in (11, 64, 73, 74, 159)
        or name in fpx_motion.MOTION,
        "该 F 指令尚不支持新建",
    )
    check(isinstance(args, list) and len(args) == FUNCTIONS[code][1], "F 指令操作数数量错误")
    parts = [(code, 32, 31, 0)]
    if name in fpx_motion.MOTION:
        fpx_motion.layout(name, args)
        parts.extend(_argument(text, 32, 16) for text in args)
    elif code in fpx_catalog.FORMATS:
        parts.extend(fpx_catalog.fields(code, args, _argument))
    elif code in (10, 80, 81):
        kinds = ("DT", "IDT") if code == 10 else ("DT", "I")
        row = [_argument(text, 32, 16, kinds) for text in args]
        if any(p[2:] != (21, 0) for p in row):
            indexed_end(code, row)
        else:
            direct_layout(code, [p[0] for p in row])
        parts.extend(row)
    elif code in DT_STEPS:
        parts.extend(_argument(text, 32, 16, ("DT",)) for text in args)
        direct_layout(code, [p[0] for p in parts[1:]])
    elif code == 159:
        check(args[2] in ("K0", "K1", "K2", "K3"), "F159 端口请选择 K0..K3")
        parts.extend(
            [
                _argument(args[0], 32, 16, ("DT",)),
                _argument(args[1], 32, 16, ("K",) if args[1] == "K0" else ("DT",)),
                _argument(args[2], 32, 16, ("K",)),
            ]
        )
    elif code in (64, 73, 74):
        from . import fpx_text

        check(all(isinstance(arg, str) for arg in args), "F64/F73/F74 操作数应为字符串")
        fpx_text.layout(dict(mnemonic=name, operands=args))
        address = ("DT", "IDT")
        kinds = (("H",), address, address) if code == 64 else (address, ("H",), address)
        parts.extend(_argument(arg, 32, 16, kind) for arg, kind in zip(args, kinds, strict=True))
    elif code == 11:
        parts.append(_argument(args[0], 32, 16, ("K",)))
        start, end = [_argument(arg, 32, 16, ("DT", "WR", "IDT")) for arg in args[1:]]
        parts.extend([start, end])
        if start[3] or end[3]:
            indexed_end(code, parts[1:])
        else:
            check(start[2] == end[2] and start[0] <= end[0], "F11 目标应为同类且起点不大于终点")
    elif code in PRODUCTS:
        bits = PRODUCTS[code]
        parts.append(_argument(args[0], 32, bits, ("DT",)))
        right = _argument(args[1], 32, bits, ("K",) if code == 39 else ("DT", "K"))
        check(code != 33 or right[2] != 40 or right[0], "F33 常量除数不能为零")
        parts.append(right)
        parts.append(_argument(args[2], 32, bits, ("DT",)))
    elif code == 326:
        parts.append(_argument(args[0], 32, 32, ("DT", "K")))
        parts.append(_argument(args[1], 32, 32, ("DT",)))
    elif code in FLOAT_DT:
        parts.extend(_argument(text, 32, 32, ("DT",)) for text in args)
    else:
        allowed = ("DT", "K", "H", "I") if code == 0 else ("DT", "K", "H")
        parts.extend(_argument(text, 32, WRITE_BITS[code], allowed) for text in args[:-1])
        if code == 32:
            check(parts[2][2] == 21 or parts[2][0] != 0, "F32 常量除数不能为零")
        destinations = ("DT",)
        if code == 0 and parts[1][2] in (21, 40):
            destinations = ("DT", "WR", "I", "IDT") if parts[1][2] == 40 else ("DT", "I", "WY")
        elif code in (20, 25) and parts[1][2] == 21:
            destinations = ("DT", "I")
        elif code == 1 and parts[1][2] == 40:
            destinations = ("DT", "WR")
        parts.append(_argument(args[-1], 32, WRITE_BITS[code], destinations))
        if code == 0 and parts[-1][2] == 21 and parts[-1][3]:
            check(parts[1][0] <= 65535, "变址写入暂不使用负 K 值")
        if code == 1 and parts[-1][2] == 18:
            check(parts[-1][0] < 255, "双字 WR 需要连续两个已核实的字")
    return 9, parts


def compile_parallel(stages, outputs, *, process_output=None):
    """Strings are series contacts. A group is a list of parallel series paths."""
    check(isinstance(stages, list) and 1 <= len(stages) <= 9, "需要 1 至 9 个条件段")
    check(isinstance(outputs, list) and 1 <= len(outputs) <= LIMIT, "输出分支数超出范围")
    grid = [[EMPTY] * 10 for _ in range(LIMIT)]
    words = []
    vertical = set()

    def bus(x, top, bottom):
        if x >= 0:
            vertical.update((r, x) for r in range(top, bottom))

    def connect():
        # The FPX field is an enumeration, not a mask. Merge shared junctions
        # after drawing all paths, including any vertical pass-through cells.
        for y, x in vertical | {(r + 1, c) for r, c in vertical}:
            cell = grid[y][x]
            check((cell[6] >> 12) == ((cell[6] >> 8) & 15), "支路不能穿过多格指令")
            left = bool(cell[1])
            right = bool(grid[y][x + 1][1])
            if (y - 1, x) not in vertical:
                check(left and right, "并联起点缺少横向连接")
                link = 9
            elif (y, x) in vertical:
                link = {(False, False): 2, (True, False): 8, (False, True): 10, (True, True): 11}[
                    left, right
                ]
            else:
                check(left or right, "并联终点缺少横向连接")
                link = 7 if left and right else 3 if left else 6
            grid[y][x] = (*cell[:4], link, *cell[5:])

    def contact(y, x, text, op):
        check(isinstance(text, str) and x < 9, "触点格式错误或超过 9 列")
        mode = {"/": 1, "↑": 2, "↓": 3}.get(text[:1], 0)
        dev, v = device_address(text[1:] if mode else text)
        block = writable_basic((v, 1, mode, dev), op)
        check(block, "该触点组合的编码尚未验证")
        grid[y][x] = (v, 1, mode, dev, 1, 0, 0x1111, len(block), len(words))
        words.extend(block)

    def series(seq, y, x, first="ST", level=0):
        check(y < LIMIT and level <= 9, "并联网络超过 32 行或 9 层")
        height = 1
        for i, stage in enumerate(seq):
            op = first if not i else "AN"
            if isinstance(stage, str):
                contact(y, x, stage, op)
                x += 1
                continue
            if isinstance(stage, dict):
                if set(stage) == {"not"}:
                    check(op == "AN" and stage["not"] is True, "NOT 需要左侧条件和布尔值 true")
                    group = [(0, 7, 0, 127, 1, 0, 0x1111, 1, len(words))]
                    block = fixed_structure(group)[2]
                elif set(stage) == {"edge"}:
                    edge = stage["edge"]
                    check(
                        op == "AN" and isinstance(edge, str) and edge in EDGES, "DF 或 DF/ 需要左侧条件"
                    )
                    group, block = instruction_cells(10, [(0, EDGES[edge], 17, 0)], len(words))
                elif set(stage) == {"timer", "mode", "preset"}:
                    check(op == "AN", "串联定时器需要左侧条件")
                    kind, parts = _output_fields(stage)
                    group, block = instruction_cells(kind, parts, len(words))
                else:
                    group, block = instruction_cells(12, _comparison(stage), len(words), op)
                check(x + len(group) <= 9, "条件超过 9 列")
                grid[y][x : x + len(group)] = group
                words.extend(block)
                x += len(group)
                continue
            check(isinstance(stage, list) and 2 <= len(stage) <= LIMIT, "并联组需要 2 至 32 条支路")
            paths = []
            row = y
            for j, path in enumerate(stage):
                check(isinstance(path, list) and 1 <= len(path) <= 9, "支路需要 1 至 9 段")
                check(len(path) > 1 or isinstance(path[0], (str, dict)), "单独的并联组应合并到上级")
                direct = j and len(path) == 1
                end, depth = series(path, row, x, "OR" if direct else "ST", level + 1)
                if j and not direct:
                    words.append(STACK["ORS"])
                paths.append((row, end))
                row += depth
            if i or first == "AN":
                words.append(STACK["ANS"])
            right = max(end for _, end in paths)
            # Equal-width leading paths can close before a longer last path.
            # Carry only their joined result to the outer bus.
            prefix = 1
            while prefix < len(paths) and paths[prefix][1] == paths[0][1]:
                prefix += 1
            if prefix > 1 and paths[0][1] < right:
                bus(paths[0][1] - 1, y, paths[prefix - 1][0])
                paths = paths[:1] + paths[prefix:]
            for start, end in paths:
                for col in range(end, right):
                    grid[start][col] = WIRE
            bus(x - 1, y, paths[-1][0])
            bus(right - 1, y, paths[-1][0])
            height = max(height, row - y)
            x = right
        return x, height

    def output(b, y, x):
        if process_output is not None:
            check(len(outputs) == 1 and not b and y == 0, "控制指令必须为独立输出")
            group = process_output
            left = 10 - len(group)
            check(x <= left, "控制输出和条件超过 10 列")
            fixed = fixed_structure(group)
            block = fixed[2] if fixed else _record(group)
            check(block, "无法生成控制指令")
            grid[y][x:left] = [WIRE] * (left - x)
            grid[y][left:] = [(*group[0][:7], len(block), len(words)), *group[1:]]
            words.extend(block)
            return
        if "timer" in b or "function" in b:
            kind, parts = _output_fields(b)
            group, block = instruction_cells(kind, parts, len(words))
            left = 10 - len(group)
            check(x <= left, "输出指令和条件超过 10 列")
            grid[y][x:left] = [WIRE] * (left - x)
            grid[y][left:] = group
            words.extend(block)
            return
        check(set(b) <= {"coil", "contacts", "mode"}, "线圈参数错误")
        dev, v = device_address(b.get("coil"))
        mode = b.get("mode", "OT")
        check(mode in ("OT", "SET", "RST", "ALT"), "输出模式仅支持 OT、SET、RST 和 ALT")
        check(dev in (1, 2) or (dev == 3 and mode == "OT"), "输出仅支持 R、Y 及普通 L 线圈")
        check(dev != 2 or v < 8192, "输出 R 字编号范围为 0 至 511")
        kind = 3 if mode == "OT" else 2
        code = {"RST": 4, "ALT": 8}.get(mode, 0)
        check(mode != "ALT" or dev == 2, "目前仅核对了 ALT R 线圈")
        block = writable_basic((v, kind, code, dev), mode)
        check(block, "线圈编码超出范围")
        for col in range(x, 9):
            grid[y][col] = WIRE
        grid[y][9] = (v, kind, code, dev, 1, 0, 0x1111, len(block), len(words))
        words.extend(block)

    def outputs_at(items, top, x):
        check(
            isinstance(items, list)
            and 1 <= len(items) <= LIMIT
            and all(isinstance(b, dict) and isinstance(b.get("contacts", []), list) for b in items),
            "输出应为分支列表",
        )
        saved = any(b.get("contacts") for b in items)
        check(len(items) > 1 or not saved, "单输出附加触点请放到条件段末尾")
        row = top
        for j, b in enumerate(items):
            tail = b.get("contacts", [])
            if saved:
                words.append(STACK["PSHS" if not j else "POPS" if j == len(items) - 1 else "RDS"])
            end, depth = series(tail, row, x, "AN")
            if "branches" in b:
                check(
                    set(b) == {"contacts", "branches"}
                    and tail
                    and isinstance(b["branches"], list)
                    and len(b["branches"]) >= 2,
                    "嵌套输出需要条件和至少两个子分支",
                )
                depth = max(depth, outputs_at(b["branches"], row, end))
            else:
                output(b, row, end)
            last = row
            row += depth
        bus(x - 1, top, last)
        return row - top

    x, height = series(stages, 0, 0)
    height = max(height, outputs_at(outputs, 0, x))
    connect()
    return struct.pack(f">{len(words)}H", *words), b"".join(
        CELL.pack(*cell) for line in grid[:height] for cell in line
    )


def _paths(seq):
    if len(seq) == 1 and isinstance(seq[0], list):
        return seq[0]
    check(seq, "支路条件为空")
    return [seq]


def _tree(ops, *, process_sink=False):
    """Reduce expression joins separately from the saved-condition stack."""
    pos = 0

    def group(depth):
        nonlocal pos
        check(depth <= 9, "分支层数超限")
        curr = []
        previous = []
        while pos < len(ops):
            item = ops[pos]
            op = item.get("logic", item["mnemonic"])
            if op in ("ANS", "ORS"):
                if previous:
                    left = previous.pop()
                    curr = left + curr if op == "ANS" else [_paths(left) + _paths(curr)]
                else:
                    check(depth and op == "ANS", "缺少父条件")
            elif op in EDGES:
                curr.append(dict(edge=op))
            elif op == "NOT":
                curr.append({"not": True})
            elif op in TIMER_CODES and item["column"] < 9:
                timer, preset = item["operands"]
                curr.append(dict(timer=timer, mode=op, preset=preset))
            elif op in CONTACTS:
                if item["mnemonic"] == "CMP":
                    left, right = item["operands"]
                    operand = dict(compare=item["operator"], bits=item["bits"], left=left, right=right)
                else:
                    operand = op[2:] + item["operands"][0]
                if op.startswith("ST") and curr:
                    previous.append(curr)
                    curr = []
                curr = [_paths(curr) + [[operand]]] if op.startswith("OR") else curr + [operand]
            else:
                break
            pos += 1
        check(not previous and pos < len(ops), "条件未闭合或缺少输出")
        if process_sink:
            check(
                pos == len(ops) - 1 and ops[pos]["mnemonic"] in ("NSTL", "SCLR", "CALL", "LOOP"),
                "控制逻辑需要单一输出",
            )
            args = ops[pos]["operands"]
            if ops[pos]["mnemonic"] == "CALL":
                return dict(stages=curr, call=int(args[0]))
            if ops[pos]["mnemonic"] == "LOOP":
                return dict(stages=curr, loop=int(args[0]), counter=args[1])
            return (
                dict(stages=curr, next_process=int(args[0]))
                if len(args) == 1
                else dict(stages=curr, clear_processes=[int(v[1:]) for v in args])
            )
        branches = []
        if ops[pos]["mnemonic"] == "PSHS":
            while True:
                check(pos < len(ops), "支路栈未闭合")
                delimiter = ops[pos]["mnemonic"]
                check(delimiter in (("RDS", "POPS") if branches else ("PSHS",)), "分支标志错误")
                pos += 1
                tail, children = group(depth + 1)
                if len(children) == 1:
                    branches.append(dict(children[0], contacts=tail))
                else:
                    branches.append(dict(contacts=tail, branches=children))
                if delimiter == "POPS":
                    break
        else:
            while pos < len(ops):
                item = ops[pos]
                mode, args = item["mnemonic"], item["operands"]
                if mode in ("OT", "SET", "RST", "ALT"):
                    branch = dict(coil=args[0], mode=mode)
                elif mode in TIMER_CODES:
                    branch = dict(timer=args[0], mode=mode, preset=args[1])
                elif "function" in item:
                    branch = dict(function=mode, operands=args)
                else:
                    break
                branches.append(dict(branch, contacts=[]))
                pos += 1
        check(branches, "未知输出形式")
        return curr, branches

    if process_sink:
        return group(0)
    stages, outputs = group(0)
    check(pos == len(ops), "有未处理的指令")
    return dict(stages=stages, outputs=outputs)


def recover(net):
    """Demand an exact drawing and code match before enabling replacement."""
    if net.image[:2] != b"\x02\x00" or not net.count or len(net.image) > 12 + 200 * LIMIT:
        return None
    ops = decode(net)
    if not matches(net, ops):
        return None
    try:
        result = _tree(ops)
        if compile_parallel(**result) == (net.words, net.image[12:]):
            return result
    except ValueError:
        return None
    return None


def replace(native, name, number, stages, outputs):
    old = native.select(name, number)
    before = old.series() or recover(old)
    check(before is not None, "目标需要空行或可逐字重建的普通网络")
    words, grid = compile_parallel(stages, outputs)
    raw, new = native.edit_network(name, number, words, grid)
    after = recover(new.select(name, number))
    check(after is not None, "分支程序和网格复核失败")
    return raw, new, dict(pb=name, network=number, before=before, after=after)
