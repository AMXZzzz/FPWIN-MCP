"""Pro7 SFC graph edits. Preserve record framing, empty rows and unrelated bodies."""

from __future__ import annotations

import re
import struct
import zlib
from collections import defaultdict

from . import sfc
from .additions import _name, _text
from .analysis import hash_json
from .asc import clean
from .catalog import Catalog
from .project import MAX_DATA, GraphicProjectRequired, Project, check, digest, ladder_count, string, uint
from .structure import _source

FREE_ROW = b"\xff" * 16 + bytes(4)
DIRECTIONS = ("previous", "next", "right", "left")
OPS = {
    "rename_step": (2, 6),
    "rename_label": (9,),
    "set_actions": (2, 6),
    "set_condition": (8,),
    "redirect_jump": (9, 10),
    "insert_jump": (2, 6),
    "remove_jump": (10,),
    "swap_branches": (13,),
    "reorder_branches": (11,),
    "insert_pair": (2, 6),
    "move_pair": (8,),
    "move_segment": (8,),
    "transfer_segment": (8,),
    "exchange_segments": (8,),
    "reorder_segment": (8,),
    "remove_pair": (8,),
    "set_body": (2, 6, 8),
}


class ChartProject(Project):
    """The standard POU and variable writers must leave this mixed project alone."""

    inspection = True

    def __init__(self, data):
        super().__init__(data)
        self.charts = {}
        for key, e in self.entries.items():
            if e.get("language") == "SFC":
                body = e["body_id"]
                nodes, _ = sfc.decode(self.content(body))
                child = {}
                for kind in (9, 10):
                    for k, name in sfc._sections(self, body, kind).items():
                        child[k] = (name, self.objects[k][2], digest(self.content(k)))
                self.charts[key] = hash_json([nodes, child])
        check(self.charts, "IL 工程请使用 inspect_project_structure 单独检查")

    def render(self, changes, locations=None, settings=None):
        check(
            not changes and not locations and not self.legacy,
            "含 SFC 的工程仅允许暂存配置，图形请用 inspect_pro7_sfc 预检并另存",
        )
        return super().render({}, settings=settings)


def read_project(data):
    try:
        return Project(data)
    except GraphicProjectRequired:
        return ChartProject(data)


def _record(prefix, n):
    text = n["name"]
    raw = prefix + struct.pack("<II", n["id"], n["type_code"]) + _text(text + "\0")
    if "body_id" in n:
        raw += struct.pack("<II", 1, n["body_id"]) + _text(n["body_language"] + "\0")
    else:
        raw += bytes(4)
    if "actions" in n:
        actions = "".join("\t".join([a["name"], *a["fields"]]) + "\r\n" for a in n["actions"])
        raw += struct.pack("<I", 1) + _text(actions + "\0")
    else:
        raw += bytes(4)
    return raw


def _row(seq):
    return 60 + 20 * (seq - 2)


def _extend(raw, spans, count, dense):
    """Grow a dense row table or keep the two native trailing control rows at its end."""
    check(count + 2 <= sfc.MAX_ROWS, "SFC 连接表已满")
    end = _row(count + 2)
    if dense:
        start = end
    else:
        start = _row(count)
        check(
            max(spans) < count
            and raw[start : start + 20] == FREE_ROW
            and raw[start + 20 : start + 32] == struct.pack("<3I", 2, 1, 2)
            and raw[end - 4 : end] == bytes(4),
            "图形表空间不足，未识别末尾控制记录",
        )
    data = bytearray(raw[:start])
    struct.pack_into("<I", data, 16, count + 2)
    data += FREE_ROW * 2 + raw[start:]
    offset = (start - 60) // 20 + 2
    return bytes(data), {i: (a + 40, b + 40) for i, (a, b) in spans.items()}, [offset, offset + 1]


def _chart(raw, nodes, spans):
    first = min(a for a, _ in spans.values())
    last = max(b for _, b in spans.values())
    out = bytearray(raw[:first])
    prefix = sfc.OLD_HEADER if raw.startswith(sfc.OLD_HEADER, first) else sfc.MARKER + bytes(4)
    # A serialized pointer is opaque, the four link IDs in each row are authoritative.
    for i in sorted(spans.keys() - nodes.keys()):
        out[_row(i) : _row(i) + 20] = FREE_ROW
    for seq, n in sorted(nodes.items()):
        struct.pack_into("<4I", out, _row(seq), *(n[key] for key in DIRECTIONS))
        if seq not in spans:
            struct.pack_into("<I", out, _row(seq) + 16, seq)
        out += _record(prefix, n)
    out += raw[last:]
    return bytes(out)


def _check_graph(nodes):
    seen = set()
    labels = set()
    for i, node in nodes.items():
        kind = node["type_code"]
        check(kind in sfc.KINDS, "未知 SFC 元素，无法修改")
        if kind in (2, 6):
            name = node["name"].casefold()
            check(name and name not in seen, "SFC 步名称缺失或重复")
            seen.add(name)
        if kind == 8:
            check(node["linked"], f"转移 {i} 前后步未闭合")
        if kind in (9, 10) and node["kind"] != "step_reference":
            check(
                nodes.get(node["previous"], {}).get("type_code") == 8
                and not node["left"]
                and not node["right"],
                f"SFC 标签或跳转 {i} 应紧跟转移",
            )
        if kind == 9 and node["kind"] == "label":
            name = node["name"].casefold()
            check(name and name not in labels, "SFC 标签缺失或重复")
            labels.add(name)
            check(node.get("target") and node.get("jump_ids"), "SFC 标签未关联普通步或未被跳转使用")
        if kind == 10 or node["kind"] == "step_reference":
            check(node.get("target") and not node["next"], "跳转目标未找到或跳转后仍连有图元")
        for j, direction in enumerate(DIRECTIONS):
            other = node[direction]
            if not other or (kind == 1 and direction == "previous" and other == 2):
                continue
            check(
                other != i and other in nodes and nodes[other][DIRECTIONS[j ^ 1]] == i,
                f"SFC 元素 {i} 的 {direction} 连线不一致",
            )
    if labels:
        check(not (seen & labels), "SFC 标签与步重名")
        check(any(n["type_code"] == 3 for n in nodes.values()), "含跳转的 SFC 必须保留终步")


def _lane_paths(nodes, groups=None):
    """Recover structured lanes from the wires, independently of row numbering.

    A choice with jump exits has only one onward edge, so that edge stays in
    its parent sequence. All other splits must reach the same merge bus.
    """
    starts = [k for k, n in nodes.items() if n["type_code"] == 1]
    check(len(starts) == 1, "SFC 起点不唯一")
    paths = {}

    def kind(i):
        return nodes[i]["type_code"] if i in nodes else None

    def take(i, path):
        check(i in nodes and i not in paths, "SFC 路径有环、重复入口或悬空连线")
        paths[i] = path
        return nodes[i]["next"]

    def walk(i, path):
        check(len(path) <= 32, "SFC 结构嵌套过深")
        while kind(i) not in (3, 14):
            if kind(i) != 11:
                check(kind(i) in (1, 2, 6, 8, 9), "无法确认 SFC 所在支路")
                i = take(i, path)
                continue
            split = i
            check(not take(split, path), "分支总线同时含直连出口")
            lane = nodes[split]["right"]
            entries = {}
            while lane:
                check(kind(lane) == 13, "SFC 分支入口类型错误")
                entries[lane] = take(lane, path)
                lane = nodes[lane]["right"]
            kinds = {kind(j) for j in entries.values()}
            choice = kinds == {8}
            check(len(entries) > 1 and (choice or kinds <= {6, 11}), "分支类型不一致")
            jumps = [j for j in entries.values() if choice and kind(nodes[j]["next"]) == 10]
            if jumps:
                check(len(jumps) + 1 == len(entries), "跳转组应保留唯一顺序出口")
                for j in jumps:
                    take(take(j, path), path)
                i = next(j for j in entries.values() if j not in jumps)
                continue
            tails = set()
            paired = {}
            for lane, j in entries.items():
                tail = walk(j, path + ((split, lane, choice),))
                check(kind(tail) == 14 and tail not in tails, "分支未在同一组闭合")
                tails.add(tail)
                paired[lane] = tail
                check(not take(tail, path), "分支终点有多余出口")
            first = [k for k in tails if not nodes[k]["left"]]
            check(len(first) == 1, "分支汇合总线起点不唯一")
            k = first[0]
            while k in tails:
                tails.remove(k)
                k = nodes[k]["right"]
            check(not tails and kind(k) == 12 and not nodes[k]["right"], "分支汇合总线不完整")
            if groups is not None:
                groups[split] = paired
            i = take(k, path)
        return i

    end = walk(starts[0], ())
    check(
        kind(end) == 3 and not take(end, ()) and paths.keys() == nodes.keys(), "SFC 终点或图元范围异常"
    )
    return paths


def _reorder_branches(nodes, split, order):
    """Move both ends of each lane while preserving bus slots and nested paths."""
    groups = {}
    _lane_paths(nodes, groups)
    check(split in groups, "只能排序完整汇合的选择或并行组")
    pairs = groups[split]
    check(
        isinstance(order, list)
        and len(order) == len(pairs)
        and all(type(k) is int for k in order)
        and set(order) == pairs.keys()
        and order != list(pairs),
        "order 须为该组所有入口编号的新排列",
    )
    heads = {lane: nodes[lane]["next"] for lane in pairs}
    ends = {lane: nodes[tail]["previous"] for lane, tail in pairs.items()}
    for (lane, tail), src in zip(pairs.items(), order, strict=True):
        head, end = heads[src], ends[src]
        nodes[lane]["next"], nodes[head]["previous"] = head, lane
        nodes[tail]["previous"], nodes[end]["next"] = end, tail
    _lane_paths(nodes)
    return dict(order=order.copy(), before=list(heads.values()), after=[heads[k] for k in order])


def _exchange_segments(nodes, first, other, count, other_count):
    """Exchange complete runs in two sibling branches without moving the buses."""
    paths = _lane_paths(nodes)

    def run(head, size):
        check(type(head) is int and head in nodes and nodes[head]["type_code"] == 8, "片段须从转移开始")
        check(type(size) is int and 1 <= size <= len(nodes) // 2, "请指定有效的片段长度")
        prev = nodes[head]["previous"]
        check(prev in nodes and nodes[prev]["type_code"] == 6, "片段前须保留一个支路步")
        ids = []
        cur = head
        for _ in range(size):
            check(cur in nodes and nodes[cur]["type_code"] == 8, "不能跨分支、标签或汇合点")
            step = nodes[cur]["next"]
            check(step in nodes and nodes[step]["type_code"] == 6, "片段需要成对的转移和步")
            ids.extend((cur, step))
            cur = nodes[step]["next"]
        check(cur in nodes and nodes[cur]["type_code"] == 8, "末步后须保留一个支路转移")
        check(all(paths[n] == paths[head] for n in (prev, *ids, cur)), "不能跨不同的支路")
        return prev, ids, cur

    a, left, b = run(first, count)
    c, right, d = run(other, other_count)
    src, dst = paths[first], paths[other]
    check(
        src and dst and src[:-1] == dst[:-1] and src[-1][0] == dst[-1][0] and src[-1][1] != dst[-1][1],
        "片段必须位于同组不同的兄弟支路",
    )
    moved = set(left + right)
    check(
        not any(n.get("target") in moved for n in nodes.values() if n["type_code"] in (9, 10)),
        "不交换被跳转或标签引用的片段",
    )
    for prev, run_ids, tail in ((a, right, b), (c, left, d)):
        nodes[prev]["next"], nodes[run_ids[0]]["previous"] = run_ids[0], prev
        nodes[run_ids[-1]]["next"], nodes[tail]["previous"] = tail, run_ids[-1]
    expected = paths | dict.fromkeys(left, dst) | dict.fromkeys(right, src)
    check(_lane_paths(nodes) == expected, "交换后其他图元所属支路异常")
    return dict(
        other=other,
        split=src[-1][0],
        lanes=[src[-1][1], dst[-1][1]],
        before=[left, right],
        after=[right, left],
    )


def _insert_jump(nodes, source, label, test, ids):
    """Insert a first-choice jump, retaining the original outgoing transition."""
    split, first, transition, jump, onward = ids
    tail = nodes[source]["next"]
    check(
        tail in nodes and nodes[tail]["type_code"] == 8 and nodes[tail]["previous"] == source,
        "新增跳转需要步后的普通转移",
    )
    check(test.casefold() != nodes[tail]["name"].strip().casefold(), "跳转和顺序出口条件重复")

    def add(i, code, before=0, after=0, left=0, right=0, name=""):
        nodes[i] = dict(
            id=i,
            type_code=code,
            kind=sfc.KINDS[code],
            name=name,
            previous=before,
            next=after,
            left=left,
            right=right,
        )

    add(split, 11, before=source, right=first)
    add(first, 13, after=transition, left=split, right=onward)
    add(transition, 8, before=first, after=jump, name=test)
    add(jump, 10, before=transition, name=nodes[label]["name"])
    add(onward, 13, after=tail, left=first)
    nodes[source]["next"], nodes[tail]["previous"] = split, onward
    return dict(
        jump=jump, transition=transition, condition=test, label_id=label, continuation=tail, split=split
    )


def _remove_jump(nodes, jump, remove_label):
    """Collapse exactly the two-lane pattern above. Never discard a separate body."""
    check(type(remove_label) is bool, "remove_label 须为布尔值")

    def expect(i, code):
        check(i in nodes and nodes[i]["type_code"] == code, "只能删除一条跳转和一条顺序出口的选择组")
        return nodes[i]

    trans = expect(jump["previous"], 8)
    left = expect(trans["previous"], 13)
    split = expect(left["left"], 11)
    right = expect(left["right"], 13)
    tail = expect(right["next"], 8)
    source = nodes.get(split["previous"])
    check(
        source
        and source["type_code"] in (2, 6)
        and not right["right"]
        and not split["next"]
        and not left["previous"]
        and not right["previous"]
        and not trans["left"]
        and not trans["right"]
        and nodes.get(tail["next"], {}).get("type_code") != 10,
        "缺少唯一顺序出口或选择组还带有其他连接",
    )
    removed = [split, left, trans, jump, right]
    labels = [
        n
        for n in nodes.values()
        if n["type_code"] == 9 and n["name"].casefold() == jump["name"].casefold()
    ]
    check(len(labels) == 1, "找不到唯一目标标签")
    label = labels[0]
    shared = any(
        n is not jump and n["type_code"] == 10 and n["name"].casefold() == jump["name"].casefold()
        for n in nodes.values()
    )
    check(not shared or not remove_label, "目标标签仍被其他跳转引用")
    check(shared or remove_label, "删除最后一次引用需明确指定 remove_label=true")
    if remove_label:
        before, after = expect(label["previous"], 8), expect(label["next"], 6)
        before["next"], after["previous"] = after["id"], before["id"]
        removed.append(label)
    check(
        all("body_id" not in n and not n.get("actions") for n in removed), "删除跳转将丢失独立正文或动作"
    )
    source["next"], tail["previous"] = tail["id"], source["id"]
    for n in removed:
        del nodes[n["id"]]
    return dict(
        removed=[n["id"] for n in removed],
        condition=trans["name"],
        continuation=tail["id"],
        removed_label=remove_label,
        label_id=label["id"],
    )


def _check_redirect(nodes, jump, scope="backward"):
    """A backward jump must neither enter nor leave a sibling path.

    On the forward graph (ignoring jumps), every route to the source must
    pass the target, and every route from the target to an end must pass
    the source. This also permits fully rejoined groups between the steps.
    """
    sources = nodes[jump["previous"]]["from_steps"]
    starts = [k for k, n in nodes.items() if n["type_code"] == 1]
    ends = {k for k, n in nodes.items() if n["type_code"] == 3}
    check(len(sources) == len(starts) == 1, "无法确认回跳所在序列")
    source, target = sources[0], jump["target"]
    if scope != "backward":
        paths = _lane_paths(nodes)
        a, b = paths[source], paths[target]
        check(paths[jump["id"]] == a, "无法确认跳转入口")
        check(
            tuple(k for k in a if not k[2]) == tuple(k for k in b if not k[2]),
            "SFC 跳转不能进入、离开或横跨并行支路",
        )
        check(scope == "choice" or a == b, "SFC 跨选择支路跳转需 jump_scope=choice")
        return

    def forward(start, skip=None):
        stack = [start]
        seen = set()
        while stack:
            i = stack.pop()
            if not i or i == skip or i in seen:
                continue
            seen.add(i)
            stack.extend((nodes[i]["next"], nodes[i]["right"]))
        return seen

    check(
        target in forward(starts[0])
        and source in forward(target)
        and source not in forward(starts[0], target)
        and ends & forward(source)
        and not ends & forward(target, source),
        "只允许回跳到同一序列中已有标签的步",
    )


def _actions(p, body, values):
    check(isinstance(values, list) and len(values) <= 64, "actions 应为至多 64 个已有动作名")
    names = list(sfc._sections(p, body, 9).values())
    result = []
    for row in values:
        check(
            isinstance(row, str) and names.count(row) == 1 and not re.search(r"[\0\t\r\n]", row),
            "动作不存在或重名",
        )
        result.append(dict(name=row, fields=[]))
    return result


def _body(p, key, code):
    _, _, lang, _ = _source(p, f"#{key}")
    check(
        isinstance(code, str) and code.strip() and len(code) <= 250000 and "\0" not in code,
        "SFC 子程序正文为空或太长",
    )
    code = re.sub(r"\r\n?|\n", "\r\n", code)
    raw = p.content(key)
    if lang == "ST":
        tail = raw[string(raw)[1] :]
        check(tail in (b"", b"\0", b"\1"), "未知 ST 尾标记")
        return _text(code) + tail
    check(
        lang in ("LD", "FBD")
        and code.strip().startswith("BODY")
        and code.strip().endswith("END_BODY")
        and ladder_count(code, lang, p.version) > 0,
        "SFC 子程序须为完整 LD/FBD BODY 或 ST 正文",
    )
    return code.encode("utf-16le") + raw[len(raw) // 2 * 2 :]


def graph(p, e, changes):
    body = e["body_id"]
    raw = p.content(body)
    count = uint(raw, 16)
    nodes, _ = sfc.decode(raw)
    _check_graph(nodes)
    spans = {}
    sfc._elements(raw, count, False, spans)
    check(_chart(raw, nodes, spans) == raw, "SFC 图形含未识别字段，无法无损重建")
    dense = count + 1 in spans
    limit = count + 2 if dense else count
    free = [i for i in range(4, limit) if i not in nodes and raw[_row(i) : _row(i) + 20] == FREE_ROW]
    vars_ = defaultdict(list)
    for row in e["variables"]:
        vars_[row["name"].casefold()].append(row)
    body_names = {name.casefold() for kind in (9, 10) for name in sfc._sections(p, body, kind).values()}

    def unique_name(name, current=None):
        key = _name(name)
        check(
            key not in vars_
            and key not in body_names
            and all(
                j == current or other["name"].casefold() != key
                for j, other in nodes.items()
                if other["type_code"] in (2, 6) or other.get("kind") == "label"
            ),
            "SFC 步或标签名称与已有名称重复",
        )

    def condition(value):
        check(isinstance(value, str) and len(value) <= 63, "缺少转移条件")
        obj = dict(body_resolved=False, name=value)
        check(
            sfc._condition(obj, vars_)["kind"] in ("variable", "constant", "address"),
            "请指定 BOOL、常量或位地址",
        )
        return value.strip()

    def allocate(size):
        nonlocal count, raw, spans
        while len(free) < size:
            raw, spans, extra = _extend(raw, spans, count, dense)
            count += 2
            free.extend(extra)
        return [free.pop(0) for _ in range(size)]

    updates = {}
    edits = []
    edited_bodies = set()
    for item in changes:
        check(
            isinstance(item, dict)
            and isinstance(item.get("op"), str)
            and item["op"] in OPS
            and type(item.get("id")) is int,
            "无效的 SFC 操作或元素编号",
        )
        op, i = item["op"], item["id"]
        node = nodes.get(i)
        check(node and node["type_code"] in OPS[op], "操作与 SFC 元素类型不符")
        allowed = {"op", "id"} | {
            "rename_step": {"name"},
            "rename_label": {"name"},
            "redirect_jump": {"target", "jump_scope"},
            "insert_jump": {"target", "label", "condition", "jump_scope"},
            "remove_jump": {"remove_label"},
            "set_actions": {"actions"},
            "set_condition": {"condition"},
            "insert_pair": {"name", "condition", "actions"},
            "move_pair": {"after_step"},
            "move_segment": {"after_step", "count"},
            "transfer_segment": {"after_step", "count"},
            "exchange_segments": {"other", "count", "other_count"},
            "reorder_segment": {"order"},
            "remove_pair": set(),
            "swap_branches": {"other"},
            "reorder_branches": {"order"},
            "set_body": {"body_id", "code"},
        }[op]
        check(item.keys() <= allowed, "SFC 操作含未知参数")
        detail = dict(op=op, id=i)
        if op in ("rename_step", "rename_label"):
            new = item.get("name")
            unique_name(new, i)
            old = node["name"]
            if op == "rename_label":
                check(node["kind"] == "label", "请选择标签图元")
            reference = "jump" if op == "rename_label" else "step_reference"
            affected = []
            for other in nodes.values():
                if other.get("kind") == reference and other["name"].casefold() == old.casefold():
                    other["name"] = new
                    affected.append(other["id"])
            if op == "rename_label":
                detail["jump_ids"] = affected
            detail.update(before=old, after=new)
            node["name"] = new
        elif op == "remove_jump":
            _lane_paths(nodes)
            detail.update(_remove_jump(nodes, node, item.get("remove_label", False)))
            _lane_paths(nodes)
        elif op == "insert_jump":
            _lane_paths(nodes)
            target = item.get("target")
            scope = item.get("jump_scope", "backward")
            check(scope in ("backward", "sequence", "choice"), "无效的跳转范围")
            check(
                type(target) is int and target in nodes and nodes[target]["type_code"] == 6,
                "跳转目标须为普通步",
            )
            previous = nodes[target]["previous"]
            check(previous in nodes, "目标步缺少入口")
            if nodes[previous]["type_code"] == 9:
                check(
                    nodes[previous].get("kind") == "label" and "label" not in item,
                    "目标步已有标签，请省略 label",
                )
                label = previous
            else:
                check(nodes[previous]["type_code"] == 8, "新标签必须紧跟转移")
                name = item.get("label")
                unique_name(name)
                (label,) = allocate(1)
                nodes[label] = dict(
                    id=label,
                    type_code=9,
                    kind="label",
                    name=name,
                    previous=previous,
                    next=target,
                    left=0,
                    right=0,
                )
                nodes[previous]["next"], nodes[target]["previous"] = label, label
            detail.update(_insert_jump(nodes, i, label, condition(item.get("condition")), allocate(5)))
            detail.update(target=target, jump_scope=scope)
            _lane_paths(nodes)
        elif op == "redirect_jump":
            target = item.get("target")
            scope = item.get("jump_scope", "backward")
            check(
                scope in ("backward", "sequence", "choice"),
                "jump_scope 仅允许 backward、sequence、choice",
            )
            check(scope == "backward" or node["type_code"] == 10, "前跳需要已有标签跳转")
            detail["jump_scope"] = scope
            check(
                type(target) is int and target in nodes and nodes[target]["type_code"] in (2, 6),
                "跳转目标必须是步",
            )
            if node["type_code"] == 10:
                label = nodes.get(nodes[target]["previous"])
                check(label and label.get("kind") == "label", "目标步必须带有标签")
                detail.update(target=target, label_id=label["id"])
                new = label["name"]
            else:
                check(node["kind"] == "step_reference", "请指定跳转图元，不能重定向标签")
                new = nodes[target]["name"]
            detail.update(before=node["name"], after=new)
            node["name"] = new
        elif op == "set_condition":
            check("body_id" not in node, "有独立正文的转移请用 set_body")
            new = condition(item.get("condition"))
            detail.update(before=node["name"], after=new)
            node["name"] = new
        elif op == "set_actions":
            check(i not in edited_bodies, "请先设置动作列表，再修改动作正文")
            actions = _actions(p, body, item.get("actions"))
            detail.update(before=node.get("actions", []), after=actions)
            node["actions"] = actions
        elif op == "reorder_branches":
            detail.update(_reorder_branches(nodes, i, item.get("order")))
        elif op == "swap_branches":
            j = item.get("other")
            check(
                type(j) is int
                and j in nodes
                and nodes[j]["type_code"] == 13
                and j in (node["left"], node["right"]),
                "仅可交换相邻分支入口",
            )
            a, b = node["next"], nodes[j]["next"]
            check(
                a in nodes and b in nodes and nodes[a]["type_code"] == nodes[b]["type_code"],
                "分支类型不同",
            )
            node["next"], nodes[j]["next"] = b, a
            nodes[b]["previous"], nodes[a]["previous"] = i, j
            detail.update(other=j, before=[a, b], after=[b, a])
        elif op == "insert_pair":
            nxt = node["next"]
            check(nxt in nodes and nodes[nxt]["type_code"] == 8, "需连接在步与转移间")
            name = item.get("name")
            unique_name(name)
            a, b = allocate(2)
            node["next"], nodes[nxt]["previous"] = a, b
            nodes[a] = dict(
                id=a,
                type_code=8,
                name=condition(item.get("condition")),
                previous=i,
                next=b,
                left=0,
                right=0,
            )
            nodes[b] = dict(
                id=b,
                type_code=6,
                name=name,
                previous=a,
                next=nxt,
                left=0,
                right=0,
                actions=_actions(p, body, item.get("actions", [])),
            )
            detail.update(transition=a, step=b, after=name, condition=nodes[a]["name"])
        elif op == "exchange_segments":
            detail.update(
                _exchange_segments(
                    nodes, i, item.get("other"), item.get("count"), item.get("other_count")
                )
            )
        elif op == "reorder_segment":
            # Reconnect complete (incoming transition, step) pairs within one linear lane.
            order = item.get("order")
            check(
                isinstance(order, list)
                and 2 <= len(order) <= len(nodes) // 2
                and all(type(v) is int for v in order)
                and len(order) == len(set(order)),
                "order 需为同一直线段中至少两个不同的步编号",
            )
            start = node["previous"]
            check(start in nodes and nodes[start]["type_code"] in (2, 6), "片段必须紧接一个步")
            transitions = {}
            cursor = i
            for _ in order:
                check(cursor in nodes and nodes[cursor]["type_code"] == 8, "片段不能跨越分支或标签")
                step = nodes[cursor]["next"]
                check(
                    step in nodes
                    and nodes[step]["type_code"] == 6
                    and step not in transitions
                    and step != start
                    and nodes[step]["previous"] == cursor,
                    "片段内需要连续转移和步",
                )
                transitions[step] = cursor
                cursor = nodes[step]["next"]
            check(
                set(order) == transitions.keys() and list(transitions) != order,
                "步编号不完整、不属于片段或顺序未改变",
            )
            check(
                cursor in nodes
                and nodes[cursor]["type_code"] == 8
                and cursor not in transitions.values(),
                "末步必须连接到片段外的转移",
            )
            previous = start
            for step in order:
                transition = transitions[step]
                nodes[previous]["next"] = transition
                nodes[transition]["previous"] = previous
                previous = step
            nodes[previous]["next"] = cursor
            nodes[cursor]["previous"] = previous
            detail.update(before=list(transitions), after=list(order))
        elif op in ("move_pair", "move_segment", "transfer_segment"):
            # Transport an incoming transition and its step as one unit. Do not
            # detach labels, parallel paths, branches or jump destinations.
            a, b = node["previous"], node["next"]
            dest = item.get("after_step")
            check(
                type(dest) is int
                and dest in nodes
                and dest not in (a, b)
                and a in nodes
                and b in nodes
                and nodes[b]["type_code"] == 6
                and nodes[a]["type_code"] in (2, 6)
                and nodes[dest]["type_code"] in (2, 6),
                "请选直线段内的转移和不同的目标步",
            )
            moved = [(i, b)]
            if op in ("move_segment", "transfer_segment"):
                count = item.get("count")
                check(
                    type(count) is int
                    and (1 if op == "transfer_segment" else 2) <= count <= len(nodes) // 2,
                    "请指定有效的连续移动组数",
                )
                seen = {a, i, b}
                for _ in range(1, count):
                    link = nodes[b]["next"]
                    check(
                        link in nodes and link not in seen and nodes[link]["type_code"] == 8,
                        "片段内不能跨过分支或跳转",
                    )
                    b = nodes[link]["next"]
                    check(
                        b in nodes and b not in seen and nodes[b]["type_code"] == 6 and b != dest,
                        "片段必须连续，目标步不能位于片段内",
                    )
                    seen.update((link, b))
                    moved.append((link, b))
                detail.update(
                    count=count, transitions=[x for x, _ in moved], steps=[x for _, x in moved]
                )
            nxt = nodes[b]["next"]
            tail = nodes[dest]["next"]
            check(
                all(j in nodes and nodes[j]["type_code"] == 8 for j in (nxt, tail)),
                "移动前后都要保留后续转移",
            )
            if op == "transfer_segment":
                paths = _lane_paths(nodes)
                src, dst = paths[a], paths[dest]
                check(
                    src
                    and dst
                    and src[:-1] == dst[:-1]
                    and src[-1][0] == dst[-1][0]
                    and src[-1][1] != dst[-1][1]
                    and src[-1][2] == dst[-1][2],
                    "跨支路移动仅允许同一选择或并行分组内不同的兄弟支路",
                )
                check(
                    all(paths[k] == src for k in (*seen, nxt)) and paths[tail] == dst,
                    "片段不得包含嵌套支路或跨越汇合口",
                )
                check(
                    not any(
                        n.get("target") in seen for n in nodes.values() if n["type_code"] in (9, 10)
                    ),
                    "不移动被跳转或标签引用的片段",
                )
                detail.update(split=src[-1][0], source_lane=src[-1][1], destination_lane=dst[-1][1])
            cursor = dest if op == "transfer_segment" else a
            visited = set()
            while cursor != dest:
                check(cursor not in visited, "SFC 连线存在环路")
                visited.add(cursor)
                cursor = nodes[cursor]["previous"]
                if cursor not in nodes or nodes[cursor]["type_code"] not in (2, 6, 8):
                    break
            if cursor != dest:
                cursor = b
                visited.clear()
                while cursor != dest:
                    check(cursor not in visited, "SFC 连线存在环路")
                    visited.add(cursor)
                    cursor = nodes[cursor]["next"]
                    check(
                        cursor in nodes and nodes[cursor]["type_code"] in (2, 6, 8),
                        "不能跨过分支、标签、跳转或序列边界",
                    )
            nodes[a]["next"], nodes[nxt]["previous"] = nxt, a
            nodes[dest]["next"], node["previous"] = i, dest
            nodes[b]["next"], nodes[tail]["previous"] = tail, b
            if op == "transfer_segment":
                current_paths = _lane_paths(nodes)
                check(
                    all(
                        path == (dst if k in seen and k != a else paths[k])
                        for k, path in current_paths.items()
                    ),
                    "交换后其他图元所属分支异常",
                )
            detail.update(step=b, previous_step=a, after_step=dest)
        elif op == "remove_pair":
            a, b = node["previous"], node["next"]
            check(
                "body_id" not in node
                and a in nodes
                and b in nodes
                and nodes[a]["type_code"] in (2, 6)
                and nodes[b]["type_code"] == 6
                and i in spans
                and b in spans,
                "只允许删除原图直线段内无独立子程序的转移和下一步",
            )
            nxt = nodes[b]["next"]
            check(
                nxt in nodes and nodes[nxt]["type_code"] == 8 and "body_id" not in nodes[b],
                "删除将导致转移或子程序丢失",
            )
            check(b not in edited_bodies, "不可同时修改动作正文并删除所属步")
            nodes[a]["next"], nodes[nxt]["previous"] = nxt, a
            detail.update(step=b, before=nodes[b]["name"], actions=nodes[b].get("actions", []))
            del nodes[i], nodes[b]
        else:
            key = item.get("body_id")
            actions = {a["name"] for a in node.get("actions", [])}
            check(
                type(key) is int
                and key not in updates
                and (
                    node.get("body_id") == key
                    and key in sfc._sections(p, body, 10)
                    or sfc._sections(p, body, 9).get(key) in actions
                ),
                "子程序未关联该节点或重复修改",
            )
            edited_bodies.add(i)
            updates[key] = _body(p, key, item.get("code"))
            detail.update(body_id=key, before=digest(p.content(key)), after=digest(updates[key]))
        edits.append(detail)
    output = _chart(raw, nodes, spans)
    actual, _ = sfc.decode(output)
    _check_graph(actual)
    scopes = {e.get("jump", e["id"]): e["jump_scope"] for e in edits if "jump_scope" in e}
    for i, scope in scopes.items():
        check(i in actual, "不可同时删除与调整同一跳转")
        if actual[i]["type_code"] == 10:
            _check_redirect(actual, actual[i], scope)
    if output != raw:
        updates[body] = output
    check(any(p.content(k) != data for k, data in updates.items()), "没有图形或子程序变化")
    return edits, updates, actual


def _check_action_reuse(project, body, nodes):
    """Pro7 rejects a repeated action containing an FP timer, even on different steps."""
    uses = defaultdict(list)
    for node in nodes.values():
        for action in node.get("actions", []):
            uses[action["name"].casefold()].append(node["id"])
    timer = r"TM_(?:1ms|10ms|100ms|1s)(?:_FB)?"
    for key, name in sfc._sections(project, body, 9).items():
        steps = uses[name.casefold()]
        if len(steps) < 2:
            continue
        _, _, lang, code = _source(project, f"#{key}")
        if lang == "ST":
            match = re.search(rf"\b{timer}\s*\(", clean(code, True), re.IGNORECASE)
        else:
            match = re.search(rf"(?im)^\s*B\(B_(?:FB|F),{timer},", code)
        check(not match, f"动作 {name} 含 FP 定时器，在步 {steps} 中重复使用")


def plan(project, libraries, chart, changes):
    check(isinstance(project, ChartProject) and not project.legacy, "需打开含 SFC 的 7.7.4/7.7.5 工程")
    e = project.find(chart)
    check(e.get("language") == "SFC" and not e["library"], "请选择工程自己的 SFC 图")
    check(isinstance(changes, list) and 1 <= len(changes) <= 100, "每次指定 1..100 项图形变化")
    edits, updates, nodes = graph(project, e, changes)
    db = Catalog(project.binary)
    for key, raw in updates.items():
        check(len(raw) <= MAX_DATA, "图形正文太大")
        blob = zlib.compress(raw)
        db.write(6, struct.pack("<IIiI", key, 0, -4 - len(blob), len(raw)) + blob, project.contents[key])
    candidate = ChartProject(db.finish())
    check(
        project.objects == candidate.objects
        and project.entries == candidate.entries
        and project.tasks == candidate.tasks
        and project.config.stamp == candidate.config.stamp
        and project.libraries == candidate.libraries
        and project.contents.keys() == candidate.contents.keys()
        and all(
            candidate.content(k) == updates[k]
            if k in updates
            else project.contents[k].data == candidate.contents[k].data
            for k in project.contents
        ),
        "SFC 写回后存在未计划的变化",
    )
    _check_action_reuse(candidate, e["body_id"], nodes)
    chart_info = sfc.read_chart(candidate, e)
    check(
        not chart_info["unresolved_conditions"]
        and chart_info["transitions"] == chart_info["linked_transitions"],
        "SFC 存在未解析的条件或连线",
    )
    report = dict(
        operation="pro7_sfc",
        chart=e["name"],
        source_sha256=project.sha256,
        sha256=candidate.sha256,
        libraries=libraries,
        edits=edits,
        elements=len(nodes),
        transitions=chart_info["transitions"],
        linked_transitions=chart_info["linked_transitions"],
        compiled_by_mcp=False,
        requires_full_compile=True,
    )
    return report | dict(plan_sha256=hash_json(report)), candidate
