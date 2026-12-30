"""Transactional GR7 network edits. Only a validated ladder can produce new code."""

from __future__ import annotations

from copy import deepcopy

from .fpx import ZeroStartRecord, encoded_text, integer
from .fpx_instructions import decode, matches
from .fpx_layout import describe_layout
from .fpx_parallel import _tree, compile_parallel, recover
from .fpx_program import _definition
from .fpx_project import _blocks, _comment_table, _new_networks, _notes, rebuild
from .project import check

_CONTROL = {
    "MC",
    "MCE",
    "ED",
    "SUB",
    "CALL",
    "LBL",
    "LOOP",
    "RET",
    "JMP",
    "CJ",
    "JP",
    "NEXT",
    "SSTP",
    "NSTL",
    "SCLR",
    "STPE",
}


def _movable(net):
    """Unmodified retained drawings can travel, never become executable."""
    layout = describe_layout(net)
    if layout is None:
        return False
    if not net.count:
        return net.image[:2] in (b"\x02\x01", b"\x00\x01")
    return not any(op["mnemonic"] in _CONTROL for op in layout["instructions"])


def _editable(net):
    if _definition(net) is not None:
        return True
    if not net.count or net.image[:2] != b"\x02\x00":
        return False
    ops = decode(net)
    return (
        not any(op["mnemonic"] in _CONTROL or op.get("structural_only") for op in ops)
        and matches(net, ops)
        and describe_layout(net) is not None
    )


def redraw_retained(native, name, number, stages, outputs):
    """Replace only the drawing of an existing disabled network. Keep its code empty."""
    i = native.index(name)
    net = native.select(name, number)
    check(net.retained_drawing, "只允许重画可复原的零步保留网络")
    blocks = _blocks(native)
    block = blocks[i]
    check(all(block.local[k] == bytes(32) for k in (60, 61, 63)), "保留网络存在未知局部表")
    _, grid = compile_parallel(stages, outputs)
    check(grid != net.image[12:], "保留网络未改变")
    record = block.records[number - 1]
    block.records[number - 1] = (
        record._replace(grid=grid) if isinstance(record, ZeroStartRecord) else (b"", grid, record[2])
    )
    binary, updated = rebuild(native, blocks)
    result = updated.select(name, number)
    check(
        not result.words
        and result.image[:10] == net.image[:10]
        and result.logical_start == net.logical_start
        and result.image[12:] == grid
        and describe_layout(result) is not None
        and native.snapshot()["3"] == updated.snapshot()["3"]
        and _blocks(updated) == blocks,
        "保留网络复核失败或可执行程序发生变化",
    )
    return (
        binary,
        updated,
        dict(
            pb=name,
            network=number,
            drawing_only=True,
            executable_changed=False,
            rows_before=len(net.image[12:]) // 200,
            rows_after=len(grid) // 200,
        ),
    )


def _rows(native, blocks, i, allow_relocation):
    check(native.programs[i]["enabled"], "仅能编辑已启用的程序块")
    block = blocks[i]
    notes = _notes(block.local[62], block.records)
    rows = [(r, notes.get(j)) for j, r in enumerate(block.records)]
    fixed = False
    for net, (_, entry) in zip(native.networks[i], rows, strict=True):
        if entry is not None or _definition(net) is not None:
            continue
        if not allow_relocation or not _movable(net):
            fixed = True
            break
    # Do not guess about index references in unrecognised local tables.
    fixed |= any(block.local[k] != bytes(32) for k in (60, 61, 63))
    return rows, fixed


def _set(block, rows):
    check(1 <= len(rows) <= 65535, "程序块应保留 1 至 65535 个网络")
    block.records = [record for record, _ in rows]
    block.local[62] = _comment_table({j: note for j, (_, note) in enumerate(rows) if note is not None})


def _range(value, minimum, maximum):
    check(type(value) is int and minimum <= value <= maximum, "网络位置或数量越界")


def splice(native, name, number, remove_count, networks, allow_relocation=False):
    """Replace a contiguous range. Opaque neighbours default to fixed offsets."""
    check(type(allow_relocation) is bool, "allow_relocation 必须是布尔值")
    i = native.index(name)
    old = native.networks[i]
    _range(number, 1, len(old) + 1)
    pos = number - 1
    _range(remove_count, 0, len(old) - pos)
    check(isinstance(networks, list) and len(networks) <= 256, "每次最多编写 256 个网络")
    blocks = _blocks(native)
    rows, fixed = _rows(native, blocks, i, allow_relocation)
    records, notes = _new_networks(networks) if networks else ([], {})
    added = [(r, notes.get(j)) for j, r in enumerate(records)]
    removed = rows[pos : pos + remove_count]
    check(removed != added, "网络没有变化")
    if fixed:
        check(remove_count == len(added), "混合 PB 仅支持相同网络数量的原位替换")
    for j, ((words, grid, _), note) in enumerate(removed):
        net = old[pos + j]
        check(note is not None or _editable(net), "不可整网覆盖特殊绘图或未验证的指令")
        if note is not None and j < len(added) and added[j][1] is not None:
            # Edit language 1 and keep the other two verbatim.
            end = 12 + 4 * integer(note, 10)
            # The drawing record can carry the zero start used by an upload.
            added[j] = (removed[j][0], note[:10] + encoded_text(networks[j]["comment"]) + note[end:])
        if fixed:
            new_record, new_note = added[j]
            check(
                len(words) == len(new_record[0])
                and len(grid) == len(new_record[1])
                and len(note or b"") == len(new_note or b""),
                "混合 PB 原位替换必须保留每个网络的步数、行数和注释长度",
            )
    rows[pos : pos + remove_count] = added
    _set(blocks[i], rows)
    binary, new = rebuild(native, blocks)
    if fixed:
        check(native.refs == new.refs, "混合 PB 原位替换移动了工程索引")
        for j, (before, after) in enumerate(zip(old, new.networks[i], strict=True)):
            if j < pos or j >= pos + remove_count:
                check(before == after, "其他网络的偏移或数据发生变化")
    inserted = new.networks[i][pos : pos + len(added)]
    for net, (_, note) in zip(inserted, added, strict=True):
        check(note is not None or _definition(net) is not None, "新网络不能逐字重建")
    return (
        binary,
        new,
        dict(
            pb=name,
            network=number,
            fixed_positions=fixed,
            removed=[net.sha for net in old[pos : pos + remove_count]],
            inserted=[net.sha for net in inserted],
            networks_before=len(old),
            networks_after=len(rows),
            steps_before=native.programs[i]["steps"],
            steps_after=new.programs[i]["steps"],
            definitions=networks,
            relocated_comments=len(blocks[i].local[62]) > 32 or any(note for _, note in removed),
        ),
    )


def transfer(native, action, name, number, count, target, position, allow_relocation=False):
    """Move or copy an intact range; position is measured after removal, starting at 1."""
    check(
        action in ("move", "copy") and type(allow_relocation) is bool,
        "使用 move 或 copy 及布尔型 allow_relocation",
    )
    i, j = native.index(name), native.index(target)
    blocks = _blocks(native)
    source, blocked = _rows(native, blocks, i, allow_relocation)
    dest, locked = (source, blocked) if i == j else _rows(native, blocks, j, allow_relocation)
    check(not locked and (not blocked or action == "copy"), "源或目标 PB 含不可重定位的记录")
    _range(number, 1, len(source))
    _range(count, 1, min(256, len(source) - number + 1))
    start = number - 1
    selected = source[start : start + count]
    check(
        all(
            note is not None
            or _editable(native.networks[i][start + k])
            or (
                allow_relocation
                and not native.networks[i][start + k].count
                and _movable(native.networks[i][start + k])
            )
            for k, (_, note) in enumerate(selected)
        ),
        "不能移动或复制特殊绘图、控制指令或未知网络",
    )
    if action == "move":
        del source[start : start + count]
    _range(position, 1, len(dest) + 1)
    dest[position - 1 : position - 1] = selected
    if i != j and action == "move":
        _set(blocks[i], source)
    _set(blocks[j], dest)
    binary, new = rebuild(native, blocks)
    return (
        binary,
        new,
        dict(
            action=action,
            pb=name,
            network=number,
            count=count,
            target=target,
            position=position,
            moved_comments=sum(note is not None for _, note in selected),
            before=[native.programs[x] for x in sorted({i, j})],
            after=[new.programs[x] for x in sorted({i, j})],
            note="按原地址保留整组网络和注释。请检查重复线圈、定时器和执行次序。",
        ),
    )


def _apply(tree, edit):
    check(
        isinstance(edit, dict) and set(edit) == {"path", "index", "remove_count", "items"},
        "每个局部修改需要 path、index、remove_count 和 items",
    )
    path = edit["path"]
    check(isinstance(path, list) and 1 <= len(path) <= 32, "需要列表路径")
    current = tree
    for key in path:
        if isinstance(current, dict):
            check(isinstance(key, str) and key in current, "支路路径字段不存在")
            current = current[key]
        else:
            check(isinstance(current, list), "路径只能经过数组或对象")
            _range(key, 1, len(current))
            current = current[key - 1]
    items = edit["items"]
    check(
        isinstance(current, list) and isinstance(items, list) and len(items) <= 32,
        "路径应指向数组，单次最多插入 32 项",
    )
    _range(edit["index"], 1, len(current) + 1)
    start = edit["index"] - 1
    _range(edit["remove_count"], 0, len(current) - start)
    current[start : start + edit["remove_count"]] = deepcopy(items)


def redraw_topology(net):
    """A noncanonical drawing may be redrawn only if the full original program matches."""
    if not net.count or net.count > 65535 or not _editable(net):
        return None
    try:
        tree = _tree(decode(net))
        words, drawing = compile_parallel(**tree)
        if words == net.words and drawing != net.image[12:]:
            return tree
    except ValueError:
        return None
    return None


def patch_network(native, name, number, edits, allow_relocation=False, redraw=False):
    """Patch branch lists in order and compile once, so the transaction is atomic."""
    _range(number, 1, len(native.networks[native.index(name)]))
    original = native.select(name, number)
    before = recover(original)
    check(type(redraw) is bool, "redraw 必须为布尔值")
    redrawn = False
    if before is None:
        series = original.series()
        if series and series["coil"]:
            before = dict(stages=series["contacts"], outputs=[dict(coil=series["coil"])])
        else:
            before = redraw_topology(original)
            check(before is not None, "局部编辑需要能够重建拓扑的活动网络")
            check(redraw, "只匹配程序字，使用 redraw_topology 需要明确提供 redraw=true 重新布线")
            redrawn = True
    check(isinstance(edits, list) and 1 <= len(edits) <= 64, "请提供 1..64 项局部修改")
    tree = deepcopy(before)
    for edit in edits:
        _apply(tree, edit)
    binary, new, details = splice(native, name, number, 1, [tree], allow_relocation=allow_relocation)
    details.update(before=before, edits=edits, redrawn=redrawn)
    return binary, new, details
