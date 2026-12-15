"""Build nested series and parallel contact groups and a common output bus.

Grid links describe the junction on the right of a cell. Adjacent parallel
groups can share a vertical bus, including its intermediate connections.
"""

from __future__ import annotations

import re
import struct

from .fpx import BASES, CELL, STACK_HINTS
from .fpx_instructions import basic, decode, matches
from .project import check

EMPTY = (0, 0, 0, 0, 0, 0, 0, 65535, 65535)
WIRE = (0, 4, 0, 0, 1, 0, 0x1111, 65535, 65535)
STACK = {m: int(k, 16) for k, m in STACK_HINTS.items()}
LIMIT = 32
CONTACTS = {verb + s for verb in ("ST", "AN", "OR") for s in ("", "/", "↑", "↓")}


def _address(text):
    check(isinstance(text, str), "地址应为字符串")
    upper = text.upper()
    if re.fullmatch(r"T(?:0|[1-9][0-9]{0,3})", upper) and int(upper[1:]) < 1024:
        return 4, int(upper[1:])
    m = re.fullmatch(r"([XYRL])([1-9][0-9]{0,2})?([0-9A-F])", upper)
    check(m, "地址格式错误")
    dev = "XYRL".index(m[1])
    v = int(m[2] or 0) * 16 + int(m[3], 16)
    check(dev == 2 or v < 1600, "X、Y、L 仅支持字编号 0 至 99")
    return dev, v


def compile_parallel(stages, outputs):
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
        dev, v = _address(text[1:] if mode else text)
        if dev == 4:
            check(not mode or mode == 1 and op == "AN", "T 触点仅支持常开和串联常闭")
        elif dev == 3:
            check(op == "ST" and not mode, "L 触点仅支持起始常开")
        elif dev != 2:
            check((1, mode, dev) in BASES, "触点类型未验证")
        block = basic((v, 1, mode, dev), op)
        check(block, "触点编码超出范围")
        if dev in (0, 1):
            check(block[-1] - v in BASES[1, mode, dev], "该触点组合的编码尚未验证")
        grid[y][x] = (v, 1, mode, dev, 1, 0, 0x1111, len(block), len(words))
        words.extend(block)

    def series(seq, y, x, first="ST", level=0):
        check(y < LIMIT and level <= 9, "并联网络超过 32 行或 9 层")
        height = 1
        for i, stage in enumerate(seq):
            if isinstance(stage, str):
                contact(y, x, stage, first if not i else "AN")
                x += 1
                continue
            check(isinstance(stage, list) and 2 <= len(stage) <= LIMIT, "并联组需要 2 至 32 条支路")
            paths = []
            row = y
            for j, path in enumerate(stage):
                check(isinstance(path, list) and 1 <= len(path) <= 9, "支路需要 1 至 9 段")
                check(len(path) > 1 or isinstance(path[0], str), "单独的并联组应合并到上级")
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

    def coil(b, y, x):
        check(set(b) <= {"coil", "contacts", "mode"}, "线圈参数错误")
        dev, v = _address(b.get("coil"))
        mode = b.get("mode", "OT")
        check(mode in ("OT", "SET", "RST"), "输出模式仅支持 OT、SET 和 RST")
        check(dev in (1, 2) or (dev == 3 and mode == "OT"), "输出仅支持 R、Y 及普通 L 线圈")
        check(dev != 2 or v < 8192, "输出 R 字编号范围为 0 至 511")
        kind = 3 if mode == "OT" else 2
        code = 4 if mode == "RST" else 0
        block = basic((v, kind, code, dev), mode)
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
                coil(b, row, end)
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


def _tree(ops):
    """Reduce expression joins separately from the saved-condition stack."""
    pos = 0

    def group(depth):
        nonlocal pos
        check(depth <= 9, "分支层数超限")
        curr = []
        previous = []
        while pos < len(ops):
            item = ops[pos]
            op = item["mnemonic"]
            if op in ("ANS", "ORS"):
                if previous:
                    left = previous.pop()
                    curr = left + curr if op == "ANS" else [_paths(left) + _paths(curr)]
                else:
                    check(depth and op == "ANS", "缺少父条件")
            elif op in CONTACTS:
                operand = op[2:] + item["operands"][0]
                if op.startswith("ST") and curr:
                    previous.append(curr)
                    curr = []
                curr = [_paths(curr) + [[operand]]] if op.startswith("OR") else curr + [operand]
            else:
                break
            pos += 1
        check(not previous and pos < len(ops), "条件未闭合或缺少输出")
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
            while pos < len(ops) and ops[pos]["mnemonic"] in ("OT", "SET", "RST"):
                branches.append(
                    dict(coil=ops[pos]["operands"][0], mode=ops[pos]["mnemonic"], contacts=[])
                )
                pos += 1
        check(branches, "未知输出形式")
        return curr, branches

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
