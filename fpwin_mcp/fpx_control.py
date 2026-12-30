"""Cross-network control references. Reassemble all affected words before publishing."""

from __future__ import annotations

import re
import struct
from dataclasses import replace

from .fpx_instructions import CONTROL, assemble, decode, matches
from .fpx_layout import describe_layout
from .fpx_project import _blocks, rebuild
from .project import check

FAMILY = {
    "MC": "master",
    "MCE": "master",
    "CALL": "subroutine",
    "SUB": "subroutine",
    "LBL": "loop",
    "LOOP": "loop",
}


def groups(native):
    """Only report operands verified against BOTH the grid and the instruction words."""
    refs = {}
    opaque = []
    retained = []
    unpaired = set()
    for i, nets in enumerate(native.networks):
        pending = []
        for n, net in enumerate(nets, 1):
            # Inactive retained drawings may contain stale references. Never retarget them.
            if not net.count:
                layout = describe_layout(net)
                if layout is None:
                    opaque.append([i + 1, n])
                    continue
                for cell in layout["cells"]:
                    if (cell["kind_code"], cell["device_code"], cell["mode_code"]) == (9, 25, 0):
                        retained.append(
                            dict(
                                pb=i + 1,
                                network=n,
                                family="loop",
                                identifier=cell["value"],
                                mnemonic="LOOP",
                            )
                        )
                        continue
                    if cell["kind_code"] != 10:
                        continue
                    known = CONTROL.get((cell["device_code"], cell["mode_code"]))
                    if not known:
                        opaque.append([i + 1, n])
                        break
                    if known[0] in FAMILY:
                        retained.append(
                            dict(
                                pb=i + 1,
                                network=n,
                                family=FAMILY[known[0]],
                                identifier=cell["value"],
                                mnemonic=known[0],
                            )
                        )
                continue
            ops = decode(net)
            if net.image[:2] != b"\x02\x00" or not matches(net, ops, step_ladder=True):
                opaque.append([i + 1, n])
                continue
            for op in ops:
                m = op["mnemonic"]
                if m not in FAMILY:
                    continue
                key = (FAMILY[m], int(op["operands"][0]))
                refs.setdefault(key, []).append(
                    dict(pb=i + 1, network=n, offset=op["offset"], mnemonic=m)
                )
                if m == "MC":
                    pending.append(key)
                elif m == "MCE":
                    if not pending or pending.pop() != key:
                        unpaired.add(key)
        unpaired.update(pending)
    loop_verified = False
    if any(family == "loop" for family, _ in refs) and not opaque:
        from .fpx_calls import validate_project

        try:
            loop_verified = bool(validate_project(native).get("loops"))
        except ValueError:
            pass
    items = []
    for (family, value), rows in refs.items():
        tags = [r["mnemonic"] for r in rows]
        if family == "master":
            valid = tags == ["MC", "MCE"] and rows[0]["pb"] == rows[1]["pb"] and not unpaired
        elif family == "loop":
            valid = tags.count("LBL") == 1 and "LOOP" in tags and len({r["pb"] for r in rows}) == 1
        else:
            valid = tags.count("SUB") == 1 and "CALL" in tags
        enabled = all(native.programs[r["pb"] - 1]["enabled"] for r in rows)
        items.append(
            dict(
                family=family,
                identifier=value,
                references=rows,
                paired=valid,
                can_renumber=valid
                and native.editable
                and enabled
                and (family != "loop" or (loop_verified and not native.special_comments))
                and not (family == "subroutine" and (0x0218, value) in native.special_comments)
                and not opaque
                and not any(g["family"] == family and g["identifier"] == value for g in retained),
            )
        )
    return dict(items=items, unverified_networks=opaque, retained_controls=retained)


def renumber(native, name, number, offset, index, operand):
    """Change an existing link ID and all its references without moving any network."""
    native.select(name, number)
    check(
        index == 1
        and type(offset) is int
        and isinstance(operand, str)
        and re.fullmatch(r"0|[1-9][0-9]{0,2}", operand)
        and int(operand) <= 255,
        "联动编号必须为第一个操作数，使用 0..255 十进制数",
    )
    i = native.index(name)
    report = groups(native)
    target = next(
        (
            g
            for g in report["items"]
            if any(
                (r["pb"], r["network"], r["offset"]) == (i + 1, number, offset) for r in g["references"]
            )
        ),
        None,
    )
    check(target and target["can_renumber"], "需要唯一匹配且可完整回读的 MC/MCE 或 CALL/SUB 组")
    mapping = [dict(family=target["family"], before=target["identifier"], after=int(operand))]
    binary, other, change = _apply_mapping(native, report, mapping)
    return (
        binary,
        other,
        mapping[0] | dict(references=target["references"], changed_networks=change["changed_networks"]),
    )


def remap(native, mapping):
    """Remap a permutation or chain of complete groups in one pass, without scratch IDs."""
    return _apply_mapping(native, groups(native), mapping)


def move_mce(native, name, number, position):
    """Move one existing end marker across ordinary rungs, preserving its identity and drawing."""
    from .fpx_program import _definition

    i = native.index(name)
    nets = native.networks[i]
    check(
        all(type(n) is int and 1 <= n <= len(nets) for n in (number, position)) and number != position,
        "MCE 原网络号和目标网络号应为不同的有效位置",
    )
    report = groups(native)
    pair = next(
        (
            item
            for item in report["items"]
            if item["family"] == "master"
            and item["can_renumber"]
            and item["references"][1]["pb"] == i + 1
            and item["references"][1]["network"] == number
        ),
        None,
    )
    check(pair, "未找到可编辑的 MC/MCE 配对")
    opening, closing = pair["references"]
    check(position > opening["network"] + 1, "不能跨越起点或留下空控制区")
    check([x["mnemonic"] for x in decode(nets[number - 1])] == ["MCE"], "只移动独立 MCE 网络")
    blocks = _blocks(native)
    block = blocks[i]
    check(all(block.local[k] == bytes(32) for k in (60, 61, 63)), "存在未知局部表，不能改变 MCE 位置")
    crossed = range(min(number, position), max(number, position) + 1)
    for n in crossed:
        if n != number:
            check(
                nets[n - 1].count and _definition(nets[n - 1]) is not None,
                "不能跨过其他控制指令、保留图、注释或非标准网络",
            )
    block.records.insert(position - 1, block.records.pop(number - 1))
    binary, updated = rebuild(native, blocks)
    closing["network"] = position
    check(
        groups(updated) == report and _blocks(updated)[i].records == block.records,
        "MCE 移动后复查不一致",
    )
    return (
        binary,
        updated,
        dict(
            pb=name,
            identifier=pair["identifier"],
            start=opening["network"],
            before=number,
            after=position,
            affected=[n for n in crossed if n != number],
        ),
    )


def _apply_mapping(native, report, mapping):
    check(isinstance(mapping, list) and 1 <= len(mapping) <= 512, "控制组映射需要 1..512 项")
    existing = {(g["family"], g["identifier"]): g for g in report["items"]}
    reserved = {(g["family"], g["identifier"]) for g in report["retained_controls"]}
    replacements = {}
    destinations = set()
    for item in mapping:
        check(
            isinstance(item, dict)
            and set(item) == {"family", "before", "after"}
            and item["family"] in ("master", "subroutine", "loop")
            and all(type(item[k]) is int and 0 <= item[k] <= 255 for k in ("before", "after")),
            "映射需指定 master、subroutine 或 loop 以及 0..255 整数 before、after",
        )
        source = (item["family"], item["before"])
        dest = (item["family"], item["after"])
        check(source in existing and existing[source]["can_renumber"], "控制组缺失、未配对或含只读引用")
        check(
            source != dest and source not in replacements and dest not in destinations,
            "编号未变化或控制组映射重复",
        )
        check(dest not in reserved, "目标编号在保留绘图中仍有引用")
        check(
            dest[0] != "subroutine" or (0x0218, dest[1]) not in native.special_comments,
            "目标子程序编号已有特殊注释",
        )
        replacements[source] = item["after"]
        destinations.add(dest)
    check(not (destinations & existing.keys()) - replacements.keys(), "目标控制编号已使用")
    edits = {}
    references = []
    for source, value in replacements.items():
        group = existing[source]
        for r in group["references"]:
            edits.setdefault((r["pb"] - 1, r["network"] - 1), {})[r["offset"]] = value
            references.append(r | dict(before=source[1], after=value))
        group["identifier"] = value
    blocks = _blocks(native)
    for (j, n), offsets in edits.items():
        net = native.networks[j][n]
        ops = decode(net)
        image = bytearray(net.image)
        for op in ops:
            if op["offset"] in offsets:
                pos = (op["row"] - 1) * 10 + op["column"] - 1
                struct.pack_into(">Q", image, 12 + 20 * pos, offsets[op["offset"]])
                op["operands"] = [str(offsets[op["offset"]]), *op["operands"][1:]]
        data = bytes(image)
        words = assemble(data, ops, step_ladder=True)
        changed = replace(net, words=words, image=data)
        actual = decode(changed)
        check(
            len(words) == len(net.words) and matches(changed, actual, step_ladder=True), "控制组复核失败"
        )
        for a, b in zip(ops, actual, strict=True):
            check(a | {"words": b["words"]} == b, "联动修改改变了其他指令")
        blocks[j].records[n] = (words, data[12:], blocks[j].records[n][2])
    binary, other = rebuild(native, blocks)
    check(other.refs == native.refs and groups(other) == report, "控制引用或工程索引发生非预期变化")
    return binary, other, dict(mapping=mapping, references=references, changed_networks=len(edits))
