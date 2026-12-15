"""Group linked GR7 cells and executable words into ordered instruction records.

Unknown encodings are retained verbatim. A hit on an opcode alone never grants
write access. The grid layout, operand encodings and exact span must agree.
"""

from __future__ import annotations

import re
import struct
from collections import Counter

from .fpx import CELL, STACK_HINTS
from .project import check

# (name, argument count, total words) from observed FP-XH 16-bit program blocks.
FUNCTIONS = {
    0: ("MV", 2, 5),
    1: ("DMV", 2, 7),
    11: ("COPY", 3, 7),
    20: ("ADD", 2, 5),
    22: ("ADD2", 3, 7),
    23: ("DADD2", 3, 11),
    25: ("SUB", 2, 5),
    27: ("SUB2", 3, 7),
    28: ("DSUB2", 3, 11),
    30: ("MUL", 3, 7),
    31: ("DMUL", 3, 11),
    33: ("DDIV", 3, 11),
    35: ("INC", 1, 3),
    36: ("DINC", 1, 3),
    39: ("DMULD", 3, 11),
    311: ("FSUB", 3, 14),
    312: ("FMUL", 3, 14),
    313: ("FDIV", 3, 14),
    326: ("DFLT", 2, 8),
    328: ("DINT", 2, 8),
    332: ("DROFF", 2, 8),
    380: ("Positioning_Start", 3, 8),
    381: ("Positioning_Jog", 2, 6),
    382: ("Positioning_Home", 1, 4),
    384: ("POS_READ_DATA", 4, 10),
    385: ("POS_WRITE_DATA", 4, 10),
}
TIMERS = {2: ("TMX", 100), 3: ("TMY", 1000), 4: ("TMR", 10)}
COMPARE = ("=", "<>", ">", "<", ">=", "<=")
CONTROL = {
    (17, 0): ("DF", 0xFFB0, False),
    (17, 1): ("DF/", 0xFFB8, False),
    (19, 0): ("MC", 0xF8F0, True),
    (20, 0): ("MCE", 0xF8F1, True),
    (24, 0): ("CALL", 0xF8F6, True),
    (27, 0): ("ED", 0xF8FA, False),
    (11, 0): ("SUB", 0xFF00, True),
    (10, 0): ("LBL", 0xFE00, True),
    (30, 0): ("RET", 0xF8FD, False),
}


def field(value, device, flags):
    if device == 21 and flags in (0, 0x100, 0x150):
        return {0: "", 0x100: "I0", 0x150: "I5"}[flags] + f"DT{value}"
    if device in (17, 18, 29, 40, 42, 45):
        return {17: "WY", 18: "WR", 29: "I", 40: "K", 42: "H", 45: "float_bits:"}[device] + (
            f"{value:X}" if device in (42, 45) else str(value)
        )
    return ""


def operand_code(v, d, f):
    """The common low-byte/high-byte word pairs and the observed extended forms."""
    lo, hi = v & 255, (v >> 8) & 255
    if d in (40, 42, 45) and f in (0x2000, 0x4000):
        size = 2 if f == 0x2000 else 4
        if not 0 <= v < 1 << (size * 8):
            return None
        a, b = {40: (0xFA00, 0xFC00), 42: (0xFA00, 0xFD00), 45: (0xFD00, 0xFB00)}[d]
        return [(a if not j % 2 else b) | ((v >> (j * 8)) & 255) for j in range(size)]
    if d == 21 and v <= 65535:
        pair = {0: (0xFA00, 0xFB00), 0x100: (0xFB00, 0xFB00), 0x150: (0xFD00, 0xD900)}.get(f)
        if pair:
            return [pair[0] | lo, pair[1] | hi]
    if not f and d in (17, 18) and v <= 255:
        return [0xFA00 | lo, 0xFA02 if d == 17 else 0xFA01]
    if d == 29 and v <= 9 and not f:
        return [0xFA00, 0xFA0F | (v << 4)]
    return None


def _describe(group):
    """Return mnemonic, metadata, opcode prefix, operand indices, and bounded word count."""
    v, k, m, d, _, flags, _, size, _ = group[0]
    if k == 10 and not flags and len(group) == 1 and (d, m) in CONTROL:
        label, opcode, has_arg = CONTROL[d, m]
        if v > 255 or (not has_arg and v):
            return None
        code = [opcode]
        if d in (10, 11):
            code = [opcode + v]
        elif has_arg:
            code.append(0xFA00 + v)
        return label, {"operands": [str(v)] if has_arg else []}, code, [], len(code)
    if k == 9 and d == 31 and m == 32 and v in FUNCTIONS:
        alias, argc, length = FUNCTIONS[v]
        if flags or len(group) != argc + 1 or any(c[2] != 32 for c in group[1:]):
            return None
        prefix = [0xF800 + v] if v < 200 else [0xF8FF, 0xFA42 + v]
        return f"F{v}", {"function": f"F{v}_{alias}"}, prefix, list(range(1, len(group))), length
    if k == 9 and d == 25 and not m and not flags and len(group) == 2 and not group[1][2] and v < 256:
        return "LOOP", {"operands": [str(v)]}, [0xF8F7, 0xFA00 + v], [1], 4
    if k == 11 and d in TIMERS and len(group) == 2 and flags == 3 and v < 1024:
        if m or group[1][2] or group[1][3] not in (21, 40):
            return None
        label, unit = TIMERS[d]
        if d == 3:
            prefix = [0xF8F9, 0xFA00 + v]
        else:
            prefix = ([0xFFFF - (v >> 8)] if v > 255 else []) + [
                (0xDD00 if d == 2 else 0xDC00) + (v & 255)
            ]
        return label, {"operands": ["T" + str(v)], "time_base_ms": unit}, prefix, [1], len(prefix) + 2
    if k == 12 and len(group) == 3:
        op = group[1]
        if m or group[2][2] or op[0] or op[5] or op[2] not in (16, 20) or op[3] >= 6:
            return None
        bits = 16 if op[2] == 16 else 32
        return "CMP", {"operator": COMPARE[op[3]], "bits": bits}, [], [0, 2], 5 if bits == 16 else 9
    return None


def _record(group, words=None, *, logic=None):
    spec = _describe(group)
    if not spec:
        return None
    name, meta, prefix, args, expected = spec
    if words is not None and len(words) != expected:
        return None
    if name == "CMP":
        operand = meta["operator"]
        op = ("=", "<>", ">", ">=", "<", "<=").index(operand)
        base = 0xF8C9 + op + (6 if meta["bits"] == 32 else 0)
        codes = {"ST": base, "AN": base + 12, "OR": base + 24}
        if words is not None:
            logic = {v: k for k, v in codes.items()}.get(words[0])
        if not logic:
            return None
        meta["logic"] = logic
        prefix = [codes[logic]]
    operands = meta.setdefault("operands", [])
    data = list(prefix)
    spans = []
    for index in args:
        v, _, _, d, _, flags, *_ = group[index]
        text = field(v, d, flags)
        block = operand_code(v, d, flags)
        if not text or block is None:
            return None
        if d in (21, 40, 42) and flags in (0, 0x2000, 0x4000) and name != "LOOP":
            spans.append(dict(index=len(operands) + 1, cell=index, start=len(data), size=len(block)))
        operands.append(text)
        data.extend(block)
    data.extend([0xFD00] * (expected - len(data)))
    if words is None:
        return data
    if words != data:
        return None
    return dict(mnemonic=name, fields=spans, **meta)


def basic(cell, mnemonic):
    """Validate the encoded bank, device, bit and mode against the grid."""
    value, kind, mode, dev, *_ = cell
    if kind == 2:
        if dev not in (1, 2) or mode not in (0, 4) or value > 8191:
            return None
        return [
            0xF8EE if mode == 0 else 0xF8EF,
            0xFD00 + (value & 255),
            (0xFA60 if dev == 1 else 0xFA40) + (value >> 8),
        ]
    if dev not in range(5):
        return None
    base, width = ((0x1800, 0x800), (0x1000, 0x800), (0x900, 0x700), (0, 0x800), (0x800, 0x100))[dev]
    bank, v = divmod(value, width)
    if bank > 15:
        return None
    prefix = [0xFFFF - bank] if bank else []
    if mode in (2, 3):
        prefix = [(0xE8EF if mode == 2 else 0xE8FF) - bank]
    if kind == 3:
        high = 0xC000
    else:
        high = {"ST": 0x8000, "AN": 0x4000, "OR": 0}[mnemonic[:2]] | (0 if mode == 1 else 0x2000)
    return [*prefix, high + base + v]


def decode(net):
    """Each program word is consumed exactly once. Overlapping anchor spans are opaque."""
    cells = list(CELL.iter_unpack(net.image[12:]))
    anchors = sorted(
        (r[-1], r[-2], i) for i, r in enumerate(cells) if r[-1] != 65535 and r[-2] and r[-2] != 65535
    )
    if not net.count:
        return []
    rows = list(net.rows())
    values = list(struct.unpack(f">{net.count}H", net.words))
    result = []
    cursor = 0
    a = 0
    while cursor < net.count:
        start = cursor
        details = None
        pos = {}
        evidence = "grid"
        if a < len(anchors) and anchors[a][0] == start:
            _, size, i = anchors[a]
            a += 1
            cursor += size
            overlap = False
            while a < len(anchors) and anchors[a][0] < cursor:
                overlap = True
                cursor = max(cursor, anchors[a][0] + anchors[a][1])
                a += 1
            v, k, m, d, links, flags, layout, _, _ = cells[i]
            pos = dict(row=i // 10 + 1, column=i % 10 + 1)
            row = rows[i]
            width = (layout >> 8) & 15
            if (
                not overlap
                and layout == 0x1111
                and k in (1, 2, 3)
                and not flags
                and row.get("mnemonic")
                and row.get("operand")
                and basic(cells[i], row["mnemonic"]) == values[start:cursor]
            ):
                details = dict(mnemonic=row["mnemonic"], operands=[row["operand"]])
            elif not overlap and width and i % 10 + width <= 10 and k >= 9:
                group = cells[i : i + width]
                if all(
                    c[1] == k
                    and c[6] == ((j + 1) << 12 | width << 8 | 0x11)
                    and (not j or c[7:] == (65535, 65535))
                    for j, c in enumerate(group)
                ):
                    details = _record(group, values[start:cursor])
        else:
            cursor += 1
            mnemonic = STACK_HINTS.get(f"{values[start]:04X}")
            if mnemonic:
                details = dict(mnemonic=mnemonic, operands=[])
                evidence = "inferred_stack"
        if not details:
            evidence = "raw"
            details = dict(mnemonic=None, operands=[])
        result.append(
            dict(
                step=net.start + start,
                offset=start,
                source=evidence,
                words=[f"{v:04X}" for v in values[start:cursor]],
                **pos,
                **details,
            )
        )
    return result


def flow(ops):
    """Return an acyclic graph of incoming conditions. Nodes refer to network word offsets."""
    nodes = []
    sinks = []
    expr = []
    saved = []
    for item in ops:
        op = item.get("logic", item["mnemonic"])
        check(op, "存在未知指令，无法恢复条件关系")
        pos = item["offset"]
        if op in ("ANS", "ORS"):
            check(len(expr) >= 2, "串并联条件不足")
            right = expr.pop()
            left = expr.pop()
            nodes.append(dict(offset=pos, join="AND" if op == "ANS" else "OR", inputs=[left, right]))
            expr.append(pos)
        elif op == "PSHS":
            check(expr, "分支前没有条件")
            saved.append(expr.copy())
        elif op in ("RDS", "POPS"):
            check(saved and len(saved[-1]) == len(expr), "分支栈下溢或条件未合并")
            expr = saved[-1].copy()
            if op == "POPS":
                saved.pop()
        elif op.startswith("ST"):
            nodes.append(dict(offset=pos, join="START", inputs=[]))
            expr.append(pos)
        elif op.startswith(("AN", "OR")) or op in ("DF", "DF/"):
            check(expr, "缺少左侧条件")
            join = {"AN": "AND", "OR": "OR", "DF": "EDGE"}[op[:2]]
            nodes.append(dict(offset=pos, join=join, inputs=[expr.pop()]))
            expr.append(pos)
        else:
            sinks.append(dict(offset=pos, condition=expr[-1] if expr else None))
    check(not saved and len(expr) <= 1, "程序条件栈未闭合")
    return dict(nodes=nodes, outputs=sinks)


def assemble(image, ops):
    """Rebuild words from the drawing, ordered mnemonics and comparison modes, without raw instruction words."""
    cells = list(CELL.iter_unpack(image[12:]))
    code = []
    flow(ops)
    stack = {m: int(w, 16) for w, m in STACK_HINTS.items()}
    for item in ops:
        name = item["mnemonic"]
        check(name and len(code) == item["offset"], "未识别的指令或不连续的程序步")
        if item["source"] == "inferred_stack":
            code.append(stack[name])
            continue
        start = (item["row"] - 1) * 10 + item["column"] - 1
        cell = cells[start]
        width = (cell[6] >> 8) & 15
        if cell[1] in (1, 2, 3):
            block = basic(cell, name)
        else:
            block = _record(cells[start : start + width], logic=item.get("logic"))
        check(block and len(block) == cell[7] and cell[8] == len(code), "程序步与网格边界不一致")
        code.extend(block)
    return struct.pack(f">{len(code)}H", *code)


def matches(net, ops):
    if not net.count:
        return False
    try:
        return assemble(net.image, ops) == net.words
    except ValueError:
        return False


def copy_network(native, name, source_number, number):
    source = native.select(name, source_number)
    target = native.select(name, number)
    check(target.series() == dict(contacts=[], coil=""), "目标必须是普通空行")
    check(source.image[:2] == b"\x02\x00" and source.count, "仅复制带程序步的普通网络")
    ops = decode(source)
    check(
        not any(
            op["mnemonic"] in ("MC", "MCE", "ED", "SUB", "CALL", "LBL", "LOOP", "RET") for op in ops
        ),
        "含跨网络控制指令，不支持单网复制",
    )
    words = assemble(source.image, ops)
    check(words == source.words, "源网络未通过程序字重建")
    raw, new = native.edit_network(name, number, words, source.image[12:])
    saved = new.select(name, number)
    check(matches(saved, decode(saved)), "复制网络重建复核失败")
    return (
        raw,
        new,
        dict(
            pb=name,
            source_number=source_number,
            network=number,
            steps=saved.count,
            source_sha256=source.sha,
            note="保留原地址。请复核重复线圈、定时器和写入目标。",
        ),
    )


def summary(networks):
    counts = Counter()
    rebuilt = 0
    words = Counter(grid=0, inferred_stack=0, raw=0)
    for nets in networks:
        for net in nets:
            ops = decode(net)
            rebuilt += matches(net, ops)
            for op in ops:
                counts[op["mnemonic"] or "raw"] += 1
                words[op["source"]] += len(op["words"])
    return dict(
        instruction_count=counts.total(),
        instruction_counts=dict(counts),
        instruction_words=dict(words),
        reassembled_networks=rebuilt,
    )


def set_operand(native, name, number, offset, index, operand):
    net = native.select(name, number)
    rows = decode(net)
    check(matches(net, rows), "网络有未验证的指令，拒绝局部改写")
    item = next((op for op in rows if op["offset"] == offset), None)
    check(item, "需指定网络内一条指令的首字偏移")
    part = next((p for p in item.get("fields", []) if p["index"] == index), None)
    check(part, "操作数只读或编号不符")
    before = item["operands"][index - 1]
    pos = (item["row"] - 1) * 10 + item["column"] - 1 + part["cell"]
    origin = CELL.unpack_from(net.image, 12 + 20 * pos)
    dev, flags = origin[3], origin[5]
    prefix = {21: "DT", 40: "K", 42: "H"}[dev]
    check(
        re.fullmatch(prefix + (r"[0-9A-F]{1,8}" if dev == 42 else r"[0-9]{1,10}"), operand.upper()),
        "仅替换同类 DT、K 或 H 操作数",
    )
    value = int(operand[len(prefix) :], 16 if dev == 42 else 10)
    block = operand_code(value, dev, flags)
    check(block and len(block) == part["size"] and value != origin[0], "超出原位宽或操作数没有变化")
    grid, words = bytearray(net.image[12:]), bytearray(net.words)
    struct.pack_into(">Q", grid, pos * 20, value)
    struct.pack_into(f">{len(block)}H", words, 2 * (offset + part["start"]), *block)
    raw, new = native.edit_network(name, number, bytes(words), bytes(grid))
    item["operands"][index - 1] = field(value, dev, flags)
    item["words"][part["start"] : part["start"] + part["size"]] = [f"{v:04X}" for v in block]
    check(decode(new.select(name, number)) == rows, "操作数回读与指令边界不一致")
    return (
        raw,
        new,
        dict(
            pb=name,
            network=number,
            offset=offset,
            mnemonic=item["mnemonic"],
            index=index,
            before=before,
            after=item["operands"][index - 1],
        ),
    )
