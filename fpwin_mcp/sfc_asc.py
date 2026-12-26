"""Read Pro7 SFC text and verify its logical graph against an independent .pro snapshot."""

import re
from collections import defaultdict

from . import sfc
from .project import body_span, check, ladder_count, network_type, networks

STEP = re.compile(r"(INITIAL_STEP|STEP|FINAL_STEP) #(\d{1,9})#(\w*)\s*:")
EDGE = re.compile(r"TRANSITION #(\d{1,9})#(\S+) FROM (\S+) TO (\S+)")
CONNECT = re.compile(r"CONNECT #(\d{1,9})#(\w+) (TO|FROM) (#\d{1,9}#\w+)")
JUMP_EDGE = re.compile(r"TRANSITION #(\d{1,9})#(\S+)")
EDGE_REF = re.compile(r"#(\d{1,9})#(\S+)")
ACTION = re.compile(r"ACTION (\w+)\s*:")


def _refs(text):
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1]
    result = {}
    for word in text.split(","):
        m = re.fullmatch(r"#(\d{1,9})#(\w*)", word)
        check(m and int(m[1]) not in result, "SFC 步引用无效")
        result[int(m[1])] = m[2]
    return result


def parse(p, key, text):
    lines = text.splitlines()
    nodes = {}
    actions = {}
    edges = []
    labels = {}
    jumps = {}
    short_edges = set()
    ended = False
    i = 0

    def take():
        nonlocal i
        check(i < len(lines), "SFC ASC 结构未闭合")
        i += 1
        return lines[i - 1].strip()

    def body(name, end):
        nonlocal i
        line = take()
        if line == end:
            return None
        match = re.fullmatch(r"%%BODY (LD|FBD|ST) 0", line)
        check(match, "未知 SFC ASC 子程序")
        lang = match[1]
        first = i
        while take() != "END_BODY":
            pass
        check(lines[first].strip() == "BODY" and take() == end, "SFC 子程序未闭合")
        code = "\n".join(lines[first : i - 1])
        if lang == "ST":
            code = "\n".join(lines[first + 1 : i - 2])
        else:
            ladder_count(code, lang, p.version)
        check(bool(code.strip()), "SFC 子程序为空")
        uid = 1000000000 + len(p.asc_bodies)
        p.asc_bodies[uid] = (uid, name, lang, code)
        return uid

    check(take() == "SFC *", "未知 SFC ASC 起始行")
    while i < len(lines):
        line = take()
        if not line:
            continue
        if ended:
            act = ACTION.fullmatch(line)
            check(act and act[1] not in actions, "SFC 动作重名或语法错误")
            uid = body(act[1], "END_ACTION")
            check(uid, "缺少动作正文")
            actions[act[1]] = uid
            continue
        if line == "END_SFC":
            ended = True
            continue
        if m := STEP.fullmatch(line):
            typ = {"INITIAL_STEP": 2, "STEP": 6, "FINAL_STEP": 3}[m[1]]
            seq, name = int(m[2]), m[3]
            calls = []
            while (line := take()) != "END_STEP":
                check(line.startswith("% ") and line[2:].strip(), "未知 SFC 动作引用")
                action, *fields = lines[i - 1].lstrip()[2:].split("\t")
                calls.append(dict(name=action, fields=fields))
            node = dict(actions=calls)
        elif m := CONNECT.fullmatch(line):
            seq, name = int(m[1]), m[2]
            ref = _refs(m[4])
            if m[3] == "TO":
                typ = 9
                check(name.casefold() not in labels, "SFC ASC 标签重复")
                labels[name.casefold()] = (seq, ref)
                node = dict(target=next(iter(ref)), jump_ids=[])
            else:
                typ = 10
                link = EDGE_REF.fullmatch(take())
                check(link and int(link[1]) not in jumps, "SFC ASC 跳转的转移引用无效")
                jumps[int(link[1])] = (seq, ref, link[2])
                node = dict(previous=int(link[1]))
            check(take() == "END_CONNECT", "SFC ASC 缺少 END_CONNECT")
        elif m := EDGE.fullmatch(line) or JUMP_EDGE.fullmatch(line):
            typ = 8
            seq, name = int(m[1]), m[2]
            node = dict(linked=True, unresolved_links=[])
            if m.re is EDGE:
                src, tgt = _refs(m[3]), _refs(m[4])
                edges.append((src, tgt))
                node.update(from_steps=list(src), to_steps=list(tgt))
            else:
                short_edges.add(seq)
            uid = body(name, "END_TRANSITION")
            if uid:
                node.update(body_id=uid, body_language=p.asc_bodies[uid][2])
        else:
            raise ValueError("未知 SFC ASC 元素")
        check(seq not in nodes and len(nodes) < sfc.MAX_ROWS, "SFC 元素编号重复或过多")
        nodes[seq] = dict(id=seq, name=name, type_code=typ, kind=sfc.KINDS[typ], **node)
    check(ended and any(n["type_code"] == 2 for n in nodes.values()), "缺少 SFC 结束或初始步")
    # Pro7 exports both ends as CONNECT records. The referenced TRANSITION
    # carries the condition (and optional body) but no FROM/TO of its own.
    check(short_edges == jumps.keys(), "SFC ASC 跳转与转移不对应")
    for edge, (jump, src, name) in jumps.items():
        label = labels.get(nodes[jump]["name"].casefold())
        check(label and nodes[edge]["name"] == name, "SFC ASC 跳转标签或条件名称不符")
        label_id, tgt = label
        nodes[label_id]["jump_ids"].append(jump)
        nodes[jump].update(label_id=label_id, target=nodes[label_id]["target"])
        nodes[edge].update(from_steps=list(src), to_steps=list(tgt))
        edges.append((src, tgt))
    if labels:
        check(
            any(n["type_code"] == 3 for n in nodes.values())
            and all(
                nodes[i]["jump_ids"] and nodes.get(nodes[i]["target"], {}).get("type_code") == 6
                for i, _ in labels.values()
            ),
            "SFC ASC 缺少终步、有效标签目标或跳转引用",
        )
    for src, tgt in edges:
        for refs in (src, tgt):
            for seq, name in refs.items():
                n = nodes.get(seq)
                check(n and n["type_code"] in sfc.STEPS and n["name"] == name, "SFC 转移引用的步不匹配")
    p.asc_charts[key] = (nodes, actions)


def _normalize(lang, text):
    text = text.replace("\r\n", "\n").rstrip("\n")
    if lang in ("LD", "FBD"):
        head, sep, tail = text.partition("END_WORKSPACE")
        head = re.sub(r"(?m)^[ \t]*ACTIVE_NETWORK\s*:=\s*\d+\s*;[ \t]*\n", "", head)
        text = head + sep + tail
        # Pro7 sorts drawing primitives on ASC export. Keep network order, geometry,
        # qualifiers, complete records and multiplicity. Never reorder embedded ST.
        for m in reversed(networks(text)):
            if network_type(m[0]) == "ST":
                continue
            a, b = body_span(m[0])
            a += m.start()
            b += m.start()
            rows = text[a:b].splitlines(keepends=True)
            shapes = sorted(row for row in rows if re.fullmatch(r"[BL]\(.*\);\n", row))
            it = iter(shapes)
            text = (
                text[:a]
                + "".join(next(it) if re.fullmatch(r"[BL]\(.*\);\n", row) else row for row in rows)
                + text[b:]
            )
    return lang, text


def signature(p, e):
    """Compare steps, actions, conditions, edges and the priority of selection branches.
    ASC renumbers the graph, flattens split/merge objects and preserves both CONNECT records.
    """
    from .structure import _source

    native = p.format == "pro"
    if native:
        key = e["body_id"]
        nodes, _ = sfc.decode(p.content(key))
        acts = sfc._sections(p, key, 9)
        actions = {name: k for k, name in acts.items()}
        check(len(acts) == len(actions), "同名动作无法核对")
        conditions = sfc._sections(p, key, 10)
        check(
            set(conditions) == {n["body_id"] for n in nodes.values() if n.get("body_id")},
            "SFC 条件目录不一致",
        )
    else:
        nodes, actions = p.asc_charts[e["id"]]

    def code(k):
        _, _, lang, text = _source(p, f"#{k}")
        return _normalize(lang, text)

    steps = {}
    transitions = []
    groups = defaultdict(list)
    labels = {}
    jumps = {}
    for k, n in nodes.items():
        if n["type_code"] in sfc.STEPS:
            check(n["name"] not in steps, "SFC 步重名，无法按名称复核")
            steps[n["name"]] = (
                n["kind"],
                [(a["name"], tuple(a["fields"])) for a in n.get("actions", [])],
            )
        elif n["type_code"] == 8:
            check(n["linked"], "SFC 转移未连通")
            src = tuple(sorted(nodes[j]["name"] for j in n["from_steps"]))
            dst = tuple(sorted(nodes[j]["name"] for j in n["to_steps"]))
            if native and "body_id" in n:
                check(conditions[n["body_id"]] == n["name"], "SFC 转移与正文名称不一致")
            signature = (src, dst, n["name"], code(n["body_id"]) if "body_id" in n else None)
            transitions.append(signature)
            if len(src) == 1:
                groups[src[0]].append((k, signature))
        elif n["kind"] == "label":
            check(n["target"] in nodes and n["jump_ids"] and n["name"] not in labels, "标签无法核对")
            labels[n["name"]] = nodes[n["target"]]["name"]
        elif n["kind"] == "jump":
            edge = nodes.get(n["previous"])
            label = nodes.get(n["label_id"])
            check(
                label
                and edge
                and edge["type_code"] == 8
                and edge["to_steps"] == [n["target"]]
                and k in label["jump_ids"],
                "跳转转移或目标无法核对",
            )
            jumps[k] = (
                n["name"],
                label["name"],
                edge["name"],
                tuple(sorted(nodes[j]["name"] for j in edge["from_steps"])),
            )
    choices = {}
    for name, group in groups.items():
        if len(group) <= 1:
            continue
        if native:
            start = nodes[group[0][0]]["previous"]
            order = []
            seen = set()
            while start:
                check(start not in seen and start in nodes, "分支优先级无法确认")
                seen.add(start)
                start = nodes[start]["left"]
            start = next(j for j in seen if not nodes[j]["left"])
            while start:
                check(start in nodes and start not in order, "SFC 支路循环")
                order.append(start)
                start = nodes[start]["right"]
            check(all(nodes[j]["previous"] in order for j, _ in group), "非同一分支的转移")
            group.sort(key=lambda pair: order.index(nodes[pair[0]]["previous"]))
        choices[name] = [v for _, v in group]
    return dict(
        steps=steps,
        transitions=sorted(transitions, key=repr),
        choices=choices,
        actions={name: code(k) for name, k in actions.items()},
        labels=labels,
        jumps=sorted(jumps.values()),
    )
