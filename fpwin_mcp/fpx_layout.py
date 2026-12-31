"""GR7 sparse drawings and ordered instructions. No native file backend is used here.

The drawing can have more junctions, breaks, and continuation cells than a
canonical ladder tree. Preserve them, but derive every executable word and
active cell span from the instructions. A drawing without executable steps
may still contain historical cell spans. Never execute these as instructions.
"""

from __future__ import annotations

import struct

from .fpx import CELL, KINDS, STACK_HINTS, Network, ZeroStartRecord, integer, zero_start_allowed
from .fpx_instructions import (
    STRUCTURAL,
    _record,
    basic,
    decode,
    fixed_structure,
    flow,
    matches,
    structural_parts,
)
from .fpx_parallel import EMPTY
from .project import check

_STACK = {label: int(word, 16) for word, label in STACK_HINTS.items()}
_KEYS = ("value", "kind_code", "mode_code", "device_code", "links", "flags", "layout")
_LIMITS = (2**64, 256, 256, 256, 256, 65536, 65536)
_FIELDS = frozenset((*_KEYS, "row", "column"))
_MARKERS = {0x0200, 0x0100, 0x0201, 0x0001}
MAX_ROWS = 1024


def _int(value, maximum):
    check(type(value) is int and 0 <= value < maximum, "GR7 网格字段类型或范围不符")
    return value


def _index(item, rows):
    row = _int(item.get("row"), rows + 1)
    col = _int(item.get("column"), 11)
    check(row and col, "网格坐标从 1 开始")
    return (row - 1) * 10 + col - 1


def _order(ops):
    """Keep only the execution order, operation and anchor. No original words or spans."""
    keys = ("mnemonic", "row", "column", "logic", "structural_only", "padding_count", "ascii_literal")
    return [{k: op[k] for k in keys if k in op} for op in ops]


def _layout_supported(net, ops):
    """Structural records may round-trip only here, never through a native edit."""
    if not any(op.get("structural_only") for op in ops):
        return matches(net, ops)
    if any(op["source"] == "raw" for op in ops):
        return False
    # Check the known stack operations without assigning semantics to structural records.
    # The caller separately verifies the full drawing and instruction stream byte for byte.
    try:
        flow([op for op in ops if not op.get("structural_only")])
    except ValueError:
        return False
    return True


def describe_layout(net):
    marker = integer(net.image, 0)
    rows = integer(net.image, 10)
    if marker not in _MARKERS or rows > MAX_ROWS or net.count > 65535:
        return None
    if net.count and marker != 0x0200:
        return None
    ops = decode(net) if net.count else []
    if net.count and not _layout_supported(net, ops):
        return None
    cells = []
    for i, fields in enumerate(CELL.iter_unpack(net.image[12:])):
        if fields == EMPTY:
            continue
        entry = dict(row=i // 10 + 1, column=i % 10 + 1)
        entry.update(zip(_KEYS, fields[:7], strict=True))
        if not net.count and fields[-2:] != (65535, 65535):
            entry.update(stored_length=fields[-2], stored_offset=fields[-1])
        cells.append(entry)
    spec = dict(
        type_code=marker >> 8, flag=marker & 255, rows=rows, cells=cells, instructions=_order(ops)
    )
    if net.logical_start is not None:
        spec["zero_start"] = True
    try:
        words, grid, tag = compile_layout(spec)
    except ValueError:
        return None
    if (words, grid, tag) == (net.words, net.image[12:], marker):
        return spec
    return None


def _cells(spec, rows, marker):
    entries = spec["cells"]
    check(isinstance(entries, list) and len(entries) <= rows * 10, "网格元件数量错误")
    cells = [EMPTY] * (rows * 10)
    for item in entries:
        check(isinstance(item, dict), "每个网格元件必须为对象")
        keys = item.keys()
        stored = keys == _FIELDS | {"stored_length", "stored_offset"}
        check(keys == _FIELDS or (stored and marker != 0x0200), "元件字段错误或活动网络包含旧步号")
        i = _index(item, rows)
        check(cells[i] == EMPTY, "元件坐标重复")
        head = tuple(_int(item[k], bound) for k, bound in zip(_KEYS, _LIMITS, strict=True))
        check(head[1] in KINDS and head[4] in (0, 1, 2, 3, 6, 7, 8, 9, 10, 11), "未知图元或连接类型")
        span = (65535, 65535)
        if stored:
            span = (_int(item["stored_length"], 65535), _int(item["stored_offset"], 65535))
        cells[i] = (*head, *span)
        check(cells[i] != EMPTY, "空白格请省略")
    return cells


def _assemble(cells, rows, ops):
    words = []
    bound = set()
    for op in ops:
        check(isinstance(op, dict) and isinstance(op.get("mnemonic"), str), "GR7 指令缺少助记符")
        name = op["mnemonic"]
        if name in _STACK:
            check(set(op) == {"mnemonic"}, "栈指令不需要元件位置")
            words.append(_STACK[name])
            continue
        keys = {"mnemonic", "row", "column"}
        if op.get("structural_only") is True:
            keys.add("structural_only")
            if "padding_count" in op:
                keys.add("padding_count")
        elif name == "CMP":
            keys.add("logic")
            check(op.get("logic") in ("ST", "AN", "OR"), "比较指令需要 ST、AN 或 OR")
        elif name == "F95":
            keys.add("ascii_literal")
        check(set(op) == keys, "助记符或指令字段异常")
        i = _index(op, rows)
        head = cells[i]
        kind = head[1]
        width = (head[6] >> 8) & 15
        check(width and i % 10 + width <= 10, "指令跨越网格行边界")
        occupied = set(range(i, i + width))
        check(bound.isdisjoint(occupied), "网格指令重叠")
        bound.update(occupied)
        if (op.get("structural_only") and "padding_count" not in op) or name in ("ALT", "NOT"):
            fixed = fixed_structure(cells[i : i + width])
            check(fixed and name == fixed[0], "只读指令与图元或参数不符")
            block = fixed[2]
        elif op.get("structural_only"):
            parts = structural_parts(cells[i : i + width])
            check(
                parts and head[0] in STRUCTURAL and name == f"F{head[0]}",
                "只读 F 指令的编号或参数不符",
            )
            padding = _int(op["padding_count"], 65535)
            check(len(parts[0]) + padding < 65535, "指令长度超出网格范围")
            block = parts[0] + [0xFD00] * padding
        elif kind in (1, 2, 3):
            check(width == 1 and (kind != 1 or name[:2] in ("ST", "AN", "OR")), "触点或线圈不符")
            block = basic(head, name)
        else:
            check(kind in (9, 10, 11, 12), "指令起点不是可执行元件")
            block = _record(cells[i : i + width], logic=op.get("logic"), literal=op.get("ascii_literal"))
        check(block and len(words) + len(block) <= 65535, "指令编码、长度或操作数不符")
        cells[i] = (*head[:7], len(block), len(words))
        words.extend(block)
    check(
        all(i in bound or cell[1] in (0, 4, 5, 6) for i, cell in enumerate(cells)),
        "存在未绑定程序指令的元件",
    )
    check(len(words) <= 65535, "单个网络的程序过长")
    return struct.pack(f">{len(words)}H", *words)


def compile_layout(spec):
    """Build a standalone network only. These layouts are not splice permissions."""
    check(
        isinstance(spec, dict)
        and set(spec) - {"zero_start"} == {"type_code", "flag", "rows", "cells", "instructions"},
        "请提供完整的 GR7 网络布局",
    )
    marker = (_int(spec["type_code"], 256) << 8) | _int(spec["flag"], 256)
    rows = _int(spec["rows"], MAX_ROWS + 1)
    check(marker in _MARKERS and rows, "未知网络类型、标志或行数")
    ops = spec["instructions"]
    check(isinstance(ops, list) and len(ops) <= 65535, "网络指令数量错误")
    # Accept dev4's provisional spelling only on the same structural record.
    ops = [
        op | {"mnemonic": "NSTL"}
        if isinstance(op, dict)
        and op.get("mnemonic") == "NSTL/NSTP"
        and op.get("structural_only") is True
        else op
        for op in ops
    ]
    cells = _cells(spec, rows, marker)
    if marker == 0x0200:
        words = _assemble(cells, rows, ops)
    else:
        check(not ops, "特殊绘图记录不能包含可执行指令")
        words = b""
    grid = b"".join(CELL.pack(*cell) for cell in cells)
    if words:
        header = struct.pack(">HIIH", marker, 0, len(words) // 2, rows)
        net = Network(0, 0, words, header + grid)
        decoded = decode(net)
        # dev4 emitted structural_only even for connected NOT and ALT.
        if len(decoded) == len(ops):
            ops = [
                {k: v for k, v in old.items() if k != "structural_only"}
                if old.get("mnemonic") in ("NOT", "ALT") and not new.get("structural_only")
                else old
                for old, new in zip(ops, decoded, strict=True)
            ]
        check(
            _layout_supported(net, decoded) and _order(decoded) == ops,
            "指令顺序、布局、助记符或分支栈不一致",
        )
    if "zero_start" in spec:
        check(
            spec["zero_start"] is True and not words and zero_start_allowed(marker, grid),
            "起始步占位仅限零步图形",
        )
        return ZeroStartRecord(words, grid, marker)
    return words, grid, marker
