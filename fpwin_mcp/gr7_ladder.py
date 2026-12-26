"""Read-only GR/GR7 ladder objects imported by the Panasonic Pro7 converter."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from .project import address, check, network_title, networks

BLOCK = re.compile(r"B\((B_\w+),([^,]*),(.*?),(-?\d+),(-?\d+),(-?\d+),(-?\d+),(.*)\);")
COMMENT = re.compile(r"B\((B_COMMENT),([^,]*),(.*),(-?\d+),(-?\d+),(-?\d+),(-?\d+),([^,]*)\);")
WIRE = re.compile(r"L\((-?\d+),(-?\d+),(-?\d+),(-?\d+)\);")
FUNCTION = re.compile(r"@?(?:E_)?(F[0-9]{1,3})(?:_\w+)?(?:-[0-9]+)?", re.I)
PINS = re.compile(r",?(?:\?[ABCD]\w*)+")
MODES = {
    "B_CONTACT": {"": "normally_open", "N": "normally_closed", "R": "rising_edge", "F": "falling_edge"},
    "B_COIL": {"": "normal", "S": "set", "E": "reset", "N": "negated"},
}
USAGE = {
    "B_CONTACT": "contact",
    "B_COIL": "coil",
    "B_VARIN": "input",
    "B_VAROUT": "output",
    "B_VARINOUT": "inout",
}
NOTE = "由 Pro7 导入的 LD_GR 视图。编号为转换后网络序号。转换说明、指令和地址需复核，不能据此断定与原机行为等价。"


def fp_address(loc):
    if m := re.fullmatch(r"%MX1\.(\d+)", loc):
        return "T" + m[1]
    if (m := re.fullmatch(r"%MX7\.(\d+)\.(\d+)", loc)) and int(m[2]) < 16:
        return "L" + (m[1] if m[1] != "0" else "") + format(int(m[2]), "X")
    return address(loc) or ""


def role(item):
    name = item["name"]
    if name.casefold() == "gr_1_readme":
        return "conversion_notes"
    if item["kind"] == "FUN":
        return "function"
    return "program" if item["kind"] == "PRG" else "block"


def gr_objects(project):
    items = [obj for obj in project.entries.values() if obj.get("language") == "LD_GR"]
    check(items, "工程没有 GR/GR7 导入的 LD_GR 本体。请先打开转换后的 .pro")
    return items


def scan(block):
    """Preserve raw geometry, flags and all unsupported records. No assumed pin wiring."""
    inside = False
    for line in block.splitlines():
        line = line.strip()
        if line == "NETWORK_BODY":
            inside = True
        elif line == "END_NETWORK_BODY":
            break
        elif inside and line:
            if wire := WIRE.fullmatch(line):
                yield dict(kind="wire", points=list(map(int, wire.groups())))
            elif m := COMMENT.fullmatch(line) or BLOCK.fullmatch(line):
                typ, op, value, *rest = m.groups()
                flags = rest.pop()
                item = dict(kind=typ, rect=list(map(int, rest)), flags=flags)
                if typ == "B_COMMENT":
                    item["text"] = value.replace("ø^", "\n")
                elif typ in USAGE:
                    item.update(operand=value, usage=USAGE[typ])
                    if typ in MODES:
                        item["mode"] = MODES[typ].get(flags)
                elif typ in ("B_F", "B_FB"):
                    item.update(instruction=op.removesuffix("!"), instance=value)
                    if function := FUNCTION.fullmatch(item["instruction"]):
                        item["mnemonic"] = function[1].upper()
                    if PINS.fullmatch(flags):
                        # Expose the converter's tokens in order, including unnamed
                        # fields. A token alone does not establish a wire connection.
                        item["pins"] = [dict(code=p[0], name=p[1:]) for p in flags.split("?")[1:]]
                else:
                    item.update(instruction=op.removesuffix("!"), instance=value, raw=line)
                yield item
            else:
                yield dict(kind="unparsed", raw=line)


def iter_networks(project, items):
    for item in items:
        for n, net in enumerate(networks(project.sources[item["id"]]), 1):
            yield item, n, net[0]


def program(project):
    items = gr_objects(project)
    counts = Counter()
    ops = Counter()
    functions = Counter()
    names = defaultdict(list)
    for task, programs in project.tasks.items():
        for name in programs:
            names[name.casefold()].append(task)
    bodies = []
    for obj in items:
        category = role(obj)
        count = obj["networks"]
        counts[category] += count
        bodies.append(
            dict(
                name=obj["name"],
                object_id=obj["id"],
                kind=obj["kind"],
                role=category,
                networks=count,
                tasks=names[obj["name"].casefold()],
            )
        )
    total = Counter()
    for obj, _, text in iter_networks(project, items):
        if role(obj) == "conversion_notes":
            continue
        for row in scan(text):
            total[row["kind"]] += 1
            if row.get("instruction"):
                ops[row["instruction"]] += 1
            if "mnemonic" in row:
                functions[row["mnemonic"]] += 1
    return dict(
        plc=project.plc,
        sha256=project.sha256,
        language="LD_GR",
        programs=bodies,
        total_networks=sum(counts.values()),
        application_networks=sum(counts.values()) - counts["conversion_notes"],
        networks_by_role=dict(counts),
        elements_excluding_notes=dict(total),
        instructions=dict(ops),
        function_counts=dict(functions),
        address_comments=len(getattr(project, "address_comments", [])),
        editable=False,
        note=NOTE,
    )


def network(project, item, n, text, include_wires):
    check(item.get("language") == "LD_GR", "请选择 LD_GR 梯形图")
    labels = defaultdict(list)
    for row in getattr(project, "address_comments", []):
        if fp := fp_address(row["address"]):
            labels[fp.casefold()].append(row["comment"])
    rows = []
    counts = Counter()
    for component in scan(text):
        kind = component["kind"]
        counts[kind] += 1
        if kind == "wire" and not include_wires:
            continue
        if "operand" in component:
            component["comments"] = labels.get(component["operand"].casefold(), [])
        rows.append(component)
    meta = dict(
        name=item["name"],
        network=n,
        role=role(item),
        title=network_title(text),
        counts=dict(counts),
        includes_wires=include_wires,
        editable=False,
    )
    return meta, rows


def devices(project, query, usage):
    """List explicit operands and unmatched I/O labels. Keep indirect expressions intact."""
    check(usage in ("", "unreferenced", *USAGE.values()), "未知的元件用途")
    by_operand = {}
    for r in getattr(project, "address_comments", []):
        fp = fp_address(r["address"])
        key = (fp or r["address"]).casefold()
        group = by_operand.setdefault(key, dict(operand=fp or r["address"], comments=[], references=[]))
        group["comments"].append(r)
    for obj, n, text in iter_networks(project, gr_objects(project)):
        if role(obj) == "conversion_notes":
            continue
        for row in scan(text):
            if "operand" not in row or not row["operand"]:
                continue
            fp = row["operand"]
            group = by_operand.setdefault(fp.casefold(), dict(operand=fp, comments=[], references=[]))
            group["references"].append(
                dict(
                    name=obj["name"], network=n, usage=row["usage"], flags=row["flags"], rect=row["rect"]
                )
            )
    result = []
    needle = query.strip().casefold()
    for key, item in by_operand.items():
        if needle in by_operand:
            if needle != key:
                continue
        elif needle not in key and not any(
            needle in r["comment"].casefold() or needle == r["address"].casefold()
            for r in item["comments"]
        ):
            continue
        refs = item["references"]
        if usage == "unreferenced" and refs:
            continue
        if usage and usage != "unreferenced":
            refs = [r for r in refs if r["usage"] == usage]
            if not refs:
                continue
        for ref in refs or [None]:
            result.append(dict(operand=item["operand"], comments=item["comments"], reference=ref))
    return result
