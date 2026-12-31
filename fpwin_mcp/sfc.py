"""SFC chart decoder. Resolve topology, never infer runtime transition conditions."""

from __future__ import annotations

import re
import struct
from collections import defaultdict
from itertools import islice

from .project import check, string, uint

KINDS = {
    1: "start",
    2: "initial_step",
    3: "end",
    6: "step",
    8: "transition",
    9: "label",
    10: "jump",
    11: "split",
    12: "merge",
    13: "branch_entry",
    14: "branch_exit",
}
MARKER = b"\xaa\x12\x73\x46"
OLD_HEADER = MARKER + struct.pack("<IIH", 1, 1, 0)
STEPS = {2, 3, 6}
MAX_ROWS = 65536


def _text(data, at):
    value, stop = string(data, at)
    return value.removesuffix("\0"), stop


def _elements(data, count, legacy, spans=None):
    pos = 60 + 20 * count
    if data[pos : pos + 4] == bytes(4):
        pos += 4
    # Pro7 may upgrade the project without re-encoding an untouched SFC body.
    legacy = legacy or data.startswith(OLD_HEADER, pos)
    prefix = OLD_HEADER if legacy else MARKER + bytes(4)
    nodes = {}
    while pos < len(data):
        check(data.startswith(prefix, pos), "SFC 元素记录头无效")
        start = pos
        pos += len(prefix)
        if legacy and len(data) - pos == 8 and uint(data, pos) == 0:
            return nodes, uint(data, pos + 4)
        seq, kind = uint(data, pos), uint(data, pos + 4)
        check(2 <= seq < count + 2 and seq not in nodes, "SFC 元素编号重复或越界")
        name, pos = _text(data, pos + 8)
        check(len(name) <= 1024 and "\0" not in name, "SFC 名称无效")
        before, after, right, left = struct.unpack_from("<4I", data, 60 + 20 * (seq - 2))
        obj = dict(
            id=seq,
            kind=KINDS.get(kind, "unknown"),
            type_code=kind,
            name=name,
            previous=before,
            next=after,
            right=right,
            left=left,
        )
        body_flag = uint(data, pos)
        pos += 4
        check(body_flag in (0, 1), "未知 SFC 正文标记")
        if body_flag:
            obj["body_id"] = uint(data, pos)
            obj["body_language"], pos = _text(data, pos + 4)
        actions_flag = uint(data, pos)
        pos += 4
        check(actions_flag in (0, 1), "未知 SFC 动作标记")
        if actions_flag:
            actions, pos = _text(data, pos)
            obj["actions"] = []
            for line in actions.splitlines():
                if line.strip():
                    name, *fields = line.split("\t")
                    obj["actions"].append(dict(name=name.strip(), fields=fields))
        if spans is not None:
            spans[seq] = (start, pos)
        nodes[seq] = obj
    check(not legacy, "缺少 SFC 结束记录")
    return nodes, None


def _wiring(nodes, *, dense=False):
    """Join the horizontal bus, preserving branches. Never walk through another transition."""
    by_name = defaultdict(list)
    labels = defaultdict(list)
    # Pre-0.18 synthetic dense rows had a terminal step reference, with
    # neither a final step nor a label/jump pair. Never infer it for Pro7's
    # directory-backed records, including a dangling CONNECT (type 9).
    direct = dense and not any(n["type_code"] in (3, 10) for n in nodes.values())
    for i, n in nodes.items():
        if n["type_code"] in (2, 6) and n["name"]:
            by_name[n["name"].casefold()].append(i)
        if n["type_code"] == 9:
            if direct and not n["next"]:
                n["kind"] = "step_reference"
                continue
            labels[n["name"].casefold()].append(i)
            target = nodes.get(n["next"])
            n["target"] = n["next"] if target and target["type_code"] == 6 else None
            n["jump_ids"] = []
    for n in nodes.values():
        if n["kind"] == "step_reference":
            target = by_name[n["name"].casefold()]
            n["target"] = target[0] if len(target) == 1 else None
        elif n["type_code"] == 10:
            found = labels[n["name"].casefold()]
            n["label_id"] = found[0] if n["name"] and len(found) == 1 else None
            label = nodes.get(n["label_id"])
            n["target"] = label["target"] if label else None
            if label:
                label["jump_ids"].append(n["id"])

    remaining = 2_000_000

    def ends(start, direction):
        nonlocal remaining
        stack = [start]
        visited = set()
        stops = []
        unresolved = set()
        while stack:
            remaining -= 1
            check(remaining >= 0, "SFC 连线过于复杂")
            k = stack.pop()
            if k in visited:
                continue
            visited.add(k)
            node = nodes.get(k)
            if not node:
                unresolved.add(k)
                continue
            t = node["type_code"]
            if t in STEPS:
                stops.append(k)
            elif t in (11, 12, 13, 14):
                for key in ("left", "right", direction):
                    if node[key]:
                        stack.append(node[key])
            elif t in (9, 10) and direction == "next" and node["target"] is not None:
                stack.append(node["target"])
            else:
                unresolved.add(k)
        return sorted(stops), sorted(unresolved)

    for node in nodes.values():
        if node["type_code"] == 8:
            node["from_steps"], before = ends(node["previous"], "previous")
            node["to_steps"], after = ends(node["next"], "next")
            node["unresolved_links"] = sorted(set(before + after))
            node["linked"] = bool(
                node["from_steps"] and node["to_steps"] and not node["unresolved_links"]
            )


def decode(data, legacy=False):
    count = uint(data, 16)
    check(0 < count <= MAX_ROWS and 60 + 20 * count < len(data), "SFC 连接表长度无效")
    nodes, steps = _elements(data, count, legacy)
    check(nodes, "SFC 图为空")
    _wiring(nodes, dense=steps is None)
    return nodes, steps


def _sections(project, body, folder_type):
    folders = {
        k for k, (_, parent, kind) in project.objects.items() if parent == body and kind == folder_type
    }
    return {
        k: name
        for k, (name, parent, _) in project.objects.items()
        if parent in folders and k in project.contents
    }


def _condition(node, variables):
    """Match explicit bodies first. A bare local BOOL may itself be the transition."""
    if node["body_resolved"]:
        return dict(kind="body", body_id=node["body_id"])
    if "body_id" in node:
        return dict(kind="unresolved", reason="missing_body")
    text = node["name"].strip()
    matches = variables.get(text.casefold(), [])
    if matches:
        if len(matches) == 1 and matches[0]["type"].upper() == "BOOL":
            var = matches[0]
            return dict(kind="variable", name=var["name"], variable_id=var["id"], scope=var["scope"])
        return dict(kind="unresolved", reason="ambiguous_or_non_bool")
    if text.upper() in ("TRUE", "FALSE"):
        return dict(kind="constant", value=text.upper() == "TRUE")
    if re.fullmatch(
        r"(?:[XYRL][0-9]{0,5}[0-9A-F]|%[IQM]?X[0-9]{1,5}(?:\.[0-9]{1,5})?\.(?:[0-9]|1[0-5]))",
        text.upper(),
    ):
        return dict(kind="address", address=text.upper())
    return dict(kind="unresolved", reason="unknown_expression")


def read_chart(project, obj, offset=0, limit=100, transitions_only=False, *, full=False):
    check(obj.get("language") == "SFC", "请选择 SFC 程序")
    check(0 <= offset and 1 <= limit <= 500, "offset 从 0 开始，limit 为 1..500")
    actions = defaultdict(list)
    if obj["id"] in getattr(project, "asc_charts", {}):
        from copy import deepcopy

        nodes, by_name = deepcopy(project.asc_charts[obj["id"]])
        transitions = {n["body_id"] for n in nodes.values() if "body_id" in n}
        for name, key in by_name.items():
            actions[name.casefold()].append(key)
    else:
        body = obj["body_id"]
        nodes, steps = decode(project.content(body), project.legacy)
        if steps is not None:
            check(project.objects.get(steps, ("", 0, 0))[1:] == (body, 33), "SFC 结束记录的步目录不匹配")
        transitions = _sections(project, body, 10)
        for key, name in _sections(project, body, 9).items():
            actions[name.casefold()].append(key)
    variables = defaultdict(list)
    for var in obj["variables"]:
        variables[var["name"].casefold()].append(var)
    links = 0
    total = 0
    unresolved = []
    for n in nodes.values():
        for action in n.get("actions", []):
            candidates = actions[action["name"].casefold()]
            action["body_id"] = candidates[0] if len(candidates) == 1 else None
        if n["type_code"] == 8:
            total += 1
            links += int(n["linked"])
            n["body_resolved"] = n.get("body_id") in transitions
            n["condition"] = _condition(n, variables)
            if n["condition"]["kind"] == "unresolved":
                unresolved.append(n["id"])
    rows = (n for n in nodes.values() if not transitions_only or n["type_code"] == 8)
    size = total if transitions_only else len(nodes)
    if full:
        offset, limit = 0, size
    return dict(
        name=obj["name"],
        id=obj["id"],
        elements=len(nodes),
        transitions=total,
        linked_transitions=links,
        resolved_conditions=total - len(unresolved),
        unresolved_conditions=len(unresolved),
        total=size,
        items=list(islice(rows, min(size, offset), min(size, offset + limit))),
        next_offset=offset + limit if offset + limit < size else None,
    )
