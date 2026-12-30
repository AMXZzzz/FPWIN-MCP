"""Construct sequential Pro7 charts in a fresh catalog, using the supported 7.x row format."""

import re
import struct

from . import sfc
from .additions import _name, _text
from .catalog import Catalog
from .model_change import _content
from .project import PRO775, check, digest, ladder_count, records, uint
from .sfc_edit import DIRECTIONS, FREE_ROW, ChartProject, _check_action_reuse, _check_graph, _record


def _chart(chart, actions, conditions, folders, names):
    """Generate a structured graph with a final step and optional labelled return paths."""
    _, transition_dir, step_dir = folders
    nodes = {}
    links = {}
    used = set()
    scope = chart.get("jump_scope", "backward")
    check(scope in ("backward", "sequence", "choice"), "jump_scope 仅支持 backward、sequence、choice")
    # Resolve after the last stage. Choice lanes are mutually exclusive.
    # A simultaneous split, on the other hand, introduces a separate activation context per lane.
    destinations = {}
    pending = []
    simultaneous = []
    stats = dict(stages=0, choice_groups=0, parallel_groups=0, max_branch_depth=0, labels=0, jumps=0)

    def node(kind, text="", **extra):
        check(len(nodes) < 500, "单张新图最多 500 个元素")
        seq = len(nodes) + 3
        nodes[seq] = dict(id=seq, type_code=kind, name=text, **extra)
        links[seq] = [0, 0, 0, 0]
        return seq

    def join(a, b, across=False):
        src, dst = (2, 3) if across else (1, 0)
        check(not links[a][src] and not links[b][dst], "SFC 重复连线")
        links[a][src] = b
        links[b][dst] = a
        return b

    def step(row, initial=False):
        name = row.get("name")
        key = _name(name)
        check(key not in used and key not in names, f"SFC 步名重复或与变量、正文重名 {name}")
        used.add(key)
        calls = row.get("actions", [])
        check(
            isinstance(calls, list)
            and len(calls) <= 64
            and all(isinstance(c, str) and c in actions for c in calls)
            and len(calls) == len(set(calls)),
            "动作未定义或重复",
        )
        details = {"actions": [dict(name=c, fields=[]) for c in calls]} if calls else {}
        return node(2 if initial else 6, name, **details)

    def transition(text):
        check(
            isinstance(text, str) and text == text.strip() and 1 <= len(text) <= 63, "每步需要转移条件"
        )
        if text in conditions:
            ident, lang = conditions[text]
            return node(8, text, body_id=ident, body_language=lang)
        return node(8, text)

    def branches(prev, rows, depth, *, labels=None):
        check(
            isinstance(rows, list) and 2 <= len(rows) <= 12 and all(isinstance(r, dict) for r in rows),
            "SFC 需要 2..12 路分支",
        )
        choice = labels is not None
        returns = choice and any("jump" in r or "continue" in r for r in rows)
        stats["choice_groups" if choice else "parallel_groups"] += 1
        stats["max_branch_depth"] = max(stats["max_branch_depth"], depth)
        top = join(prev, node(11))
        bottom = None
        for row in rows:
            branch = row.copy()
            top = join(top, node(13), True)
            entry = join(top, transition(branch.pop("when", None))) if choice else top
            if returns:
                # A jump consumes the selected path. The sole onward transition
                # continues directly to the next stage or FINAL_STEP, with no merge.
                if branch.keys() == {"jump"}:
                    key = _name(branch["jump"])
                    if scope == "backward":
                        check(key in labels, "回跳需要同一序列中已经定义的标签")
                    pending.append((join(entry, node(10)), key, labels, tuple(simultaneous)))
                    stats["jumps"] += 1
                else:
                    check(
                        branch.keys() == {"continue"} and branch["continue"] is True and bottom is None,
                        "回跳选择组需要一条 continue 为 true 的出口和其余 jump 支路",
                    )
                    bottom = entry
                continue
            if "steps" in branch:
                check(branch.keys() == {"steps"}, "分支 steps 不可混用单步字段")
                path = branch["steps"]
            else:
                path = [branch]
            if not choice:
                simultaneous.append(top)
            tail = sequence(entry, path, depth, parallel=not choice)
            if not choice:
                simultaneous.pop()
            end = join(tail, node(14))
            if bottom:
                join(bottom, end, True)
            bottom = end
        if returns:
            check(bottom is not None, "回跳选择组缺少 continue 出口")
            return bottom
        return join(bottom, node(12), True)

    def sequence(tail, rows, depth, *, parallel=False):
        # A choice enters and leaves each branch through its own transitions.
        # Parallel paths end on steps, all sharing one transition below the merge.
        check(isinstance(rows, list) and rows, "SFC 的 steps 需要非空阶段数组")
        stats["stages"] += len(rows)
        check(stats["stages"] <= 128, "SFC 含分支最多 128 个阶段")
        labels = {}
        for i, row in enumerate(rows):
            check(isinstance(row, dict), "步须为对象")
            terminal = parallel and i == len(rows) - 1
            if "parallel" in row:
                check(
                    nodes[tail]["type_code"] in (8, 12)
                    and not terminal
                    and row.keys() == {"parallel", "condition"},
                    "并行步组前需有入口转移，结束需统一条件",
                )
                tail = branches(tail, row["parallel"], depth + 1)
            else:
                check(row.keys() <= {"name", "condition", "actions", "choices", "label"}, "未知步字段")
                if "label" in row:
                    key = _name(row["label"])
                    check(nodes[tail]["type_code"] == 8, "标签必须放在转移后的普通步上")
                    check(key not in names and key not in used, "SFC 标签重名")
                    names.add(key)
                    stats["labels"] += 1
                    labels[key] = join(tail, node(9, row["label"]))
                    destinations[key] = labels[key], tuple(simultaneous)
                    tail = join(labels[key], step(row))
                    nodes[labels[key]]["target"] = tail
                else:
                    tail = join(tail, step(row, depth == 0 and i == 0))
                if terminal:
                    check(
                        "condition" not in row and "choices" not in row,
                        "并行分支末步由组条件统一转移",
                    )
                    continue
                if "choices" in row:
                    check("condition" not in row, "选择分支由每路 when 决定入口")
                    tail = branches(tail, row["choices"], depth + 1, labels=labels)
                    continue
            tail = join(tail, transition(row.get("condition")))
        return tail

    tail = node(1)
    links[tail][0] = 2
    tail = sequence(tail, chart.get("steps"), 0)
    join(tail, node(3))
    for idx, key, local, lanes in pending:
        check(key in destinations, "SFC 跳转标签未定义")
        label, dest_lanes = destinations[key]
        check(lanes == dest_lanes, "SFC 跳转不能进入、离开或横跨并行支路")
        check(scope == "choice" or key in local, "SFC 跨选择支路跳转需 jump_scope=choice")
        dest = nodes[label]
        nodes[idx].update(name=dest["name"], label_id=label, target=dest["target"])
    stats.update(steps=len(used))
    count = len(nodes) + 3
    header = struct.pack("<15I", 0, transition_dir, 5200, 4, count, 0, 0, 0, 0, 0, 0, 2, 0, 0, 0)
    matrix = bytearray(struct.pack("<5I", 1, 3, 0, 0, 2))
    data = bytearray()
    for seq, n in nodes.items():
        matrix += struct.pack("<5I", *links[seq], seq)
        n.update(zip(DIRECTIONS, links[seq], strict=True))
        data += _record(sfc.OLD_HEADER, n)
    matrix += FREE_ROW + struct.pack("<5I", 2, 1, 2, 0, 0)
    check(len(matrix) == 20 * count, "SFC 连接表长度错误")
    raw = header + matrix + bytes(4) + data + sfc.OLD_HEADER + struct.pack("<II", 0, step_dir)
    return raw, nodes, stats


def _verify_topology(expected, nodes):
    """Check the backward/forward graph decoder against a forward pass over the planned rows.

    The writer emits parents before children, from left to right. Carry the
    pending steps or transitions through a split and collect them at each exit.
    A jump terminates a path and contributes its named destination only.
    """
    check(nodes.keys() == expected.keys(), "SFC 图元编号与计划不一致")
    pending = {0: []}
    targets = {}
    for i, n in expected.items():
        actual = nodes[i]
        check(
            all(actual.get(k) == n.get(k) for k in (*n, "actions", "body_id", "body_language")),
            f"SFC 图元 {i} 的内容或连线与计划不一致",
        )
        kind = n["type_code"]
        if kind == 1:
            pending[i] = []
            continue
        before = pending[n["previous"]] + pending[n["left"]]
        if kind in (9, 11, 12, 13, 14):
            pending[i] = before
            continue
        pending[i] = [i]
        if kind == 8:
            check(
                before
                and all(expected[s]["type_code"] in (2, 6) for s in before)
                and actual["from_steps"] == sorted(before),
                f"转移 {i} 的前步与计划不一致",
            )
            targets[i] = []
        elif kind != 2:
            check(before and all(j in targets for j in before), f"步 {i} 缺少入口转移")
            for j in before:
                targets[j].append(n.get("target", i))
    for i, after in targets.items():
        check(after and nodes[i]["to_steps"] == sorted(after), f"转移 {i} 的后步与计划不一致")


def shells(charts):
    check(isinstance(charts, list) and len(charts) <= 20, "charts 应为至多 20 个图的数组")
    out = []
    for chart in charts:
        check(
            isinstance(chart, dict)
            and chart.keys()
            <= {"name", "steps", "variables", "externals", "actions", "transitions", "jump_scope"},
            "未知 SFC 图形字段",
        )
        _name(chart.get("name"))
        out.append(
            dict(
                kind="PRG",
                name=chart["name"],
                code="(* SFC *)",
                variables=chart.get("variables", []),
                externals=chart.get("externals", []),
            )
        )
    return out


def create(p, charts):
    db = Catalog(p.binary)
    objects = {uint(r.data): r for t, r in records(p.binary) if t == 2}
    expected_objects = p.objects.copy()
    updates = {}
    plans = {}
    summaries = []

    def write(key, raw, old=None):
        updates[key] = digest(raw)
        _content(db, key, raw, old)

    for chart in charts:
        entry = p.find(chart["name"])
        key, body = entry["id"], entry["body_id"]
        check(
            entry["kind"] == "PRG" and p.sources[key] == "(* SFC *)" and p.objects[body][2] == 26,
            "SFC 程序目录不符",
        )
        struct.pack_into("<I", db.buf, objects[body].offset + 26, 8)
        expected_objects[body] = (*p.objects[body][:2], 8)
        first = db.high(2) + 1
        folders = (first, first + 1, first + 2)
        for i, kind, label in zip(folders, (9, 10, 33), ("动作", "转移条件", "步"), strict=True):
            db.write(2, struct.pack("<III10xB", i, body, kind, 2) + _text(label))
            expected_objects[i] = (label, body, kind)
        meta = bytearray(p.content(key))
        struct.pack_into("<I", meta, 92, first)
        write(key, meta, p.contents[key])
        groups = []
        names = {v["name"].casefold() for v in entry["variables"]}
        for folder, group in zip(folders, ("actions", "transitions", "steps"), strict=True):
            items = chart.get(group, {}) if group != "steps" else {}
            check(
                isinstance(items, dict) and len(items) <= 128 and all(isinstance(k, str) for k in items),
                "actions 和 transitions 需为名称到正文的映射",
            )
            group_index = {}
            for name, definition in sorted(items.items()):
                n = _name(name)
                check(n not in names, "SFC 正文名称重复或与变量冲突")
                names.add(n)
                if isinstance(definition, str):
                    definition = {"code": definition}
                check(
                    isinstance(definition, dict) and definition.keys() <= {"language", "code"},
                    "需要 SFC 正文",
                )
                lang = definition.get("language", "ST")
                text = definition.get("code")
                check(
                    isinstance(text, str) and text.strip() and "\0" not in text and len(text) <= 65536,
                    "SFC 正文为空、过长或含空字符",
                )
                text = re.sub(r"\r\n?|\n", "\r\n", text)
                check(lang in ("ST", "LD", "FBD"), "SFC 正文支持 ST/LD/FBD")
                if lang == "ST":
                    raw = _text(text) + b"\0"
                else:
                    check(
                        text.strip().startswith("BODY")
                        and text.strip().endswith("END_BODY")
                        and ladder_count(text, lang, p.version) > 0,
                        "需要完整图形正文",
                    )
                    raw = text.encode("utf-16le") + (b"\0" if p.version == PRO775 else b"")
                ident = db.high(2) + 1
                typ = {"ST": 26, "LD": 6, "FBD": 7}[lang]
                db.write(2, struct.pack("<III9xBB", ident, folder, typ, 12, 2) + _text(name))
                expected_objects[ident] = (name, folder, typ)
                write(ident, raw)
                group_index[name] = (ident, lang)
            groups.append(group_index)
            ids = [k for k, _ in group_index.values()]
            write(folder, struct.pack(f"<{len(ids) + 1}I", len(ids), *ids))
        data, expected, stats = _chart(chart, groups[0], groups[1], folders, names)
        plans[body] = (expected, stats)
        write(body, data, p.contents[body])
    q = ChartProject(db.finish())
    check(
        p.task_details == q.task_details
        and p.config.stamp == q.config.stamp
        and p.libraries == q.libraries
        and p.decls.keys() == q.decls.keys()
        and all(q.decls[k].data == v.data for k, v in p.decls.items()),
        "SFC 生成改变了任务、声明、库或机型配置",
    )
    check(
        q.objects == expected_objects
        and q.contents.keys() == p.contents.keys() | updates.keys()
        and all(
            digest(q.content(k)) == updates[k]
            if k in updates
            else q.contents[k].data == p.contents[k].data
            for k in q.contents
        ),
        "SFC 生成后目录或正文与计划不一致",
    )
    for chart in charts:
        e = q.find(chart["name"])
        body = e["body_id"]
        expected, stats = plans[body]
        nodes, _ = sfc.decode(q.content(body))
        _check_graph(nodes)
        _verify_topology(expected, nodes)
        _check_action_reuse(q, body, nodes)
        view = sfc.read_chart(q, e, limit=500)
        check(
            view["resolved_conditions"] == view["linked_transitions"] == view["transitions"] > 0,
            "SFC 条件无法解析，需 BOOL、常量、直接触点或已定义的转移正文",
        )
        check(
            all(a["body_id"] is not None for node in view["items"] for a in node.get("actions", [])),
            "SFC 动作引用无法解析",
        )
        summaries.append(
            {
                k: view[k]
                for k in ("name", "elements", "transitions", "linked_transitions", "resolved_conditions")
            }
            | stats
        )
    return q, summaries
