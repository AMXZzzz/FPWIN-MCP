"""Cross-reference static ST/LD uses with the offline Pro7 model tables."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter

from .asc import clean
from .manual import page
from .manual_index import MATRICES
from .project import LADDERS, check, sections

CALL = re.compile(r"(?<![\w.])([^\W\d]\w*)\s*\(")
SYSTEM = re.compile(r"(?<![\w.])sys_\w+", re.I)
LADDER = re.compile(r"^\s*B\(B_(\w+),([^,]*),([^,]*),", re.I)
RESERVED = set(
    "if elsif else then and or xor not mod while until repeat do case of for to by return".split()
)
OPERATORS = set("eq ne le lt ge gt add sub mul div mod expt and or xor not".split())


def symbols(obj, text, instructions, globals_):
    """Yield relevant references and keep original line/network locations."""
    declared = globals_ | {v["name"].casefold(): v["type"] for v in obj["variables"]}
    for var in obj["variables"]:
        if var.get("initial"):
            for token in SYSTEM.findall(clean(var["initial"], True)):
                if token.casefold() not in declared:
                    yield "variable", token, dict(initializer=var["name"])
    if not text:
        return
    for kind, part, where in sections(obj["language"], text):
        if kind in LADDERS:
            i = where["network"]
            for line in part.splitlines():
                block = LADDER.match(line)
                if not block or block[1].upper() in {"COMMENT", "LABEL"}:
                    continue
                if block[1].upper() in {"F", "FB"}:
                    token = re.sub(r"-\d+$", "", block[2].strip().lstrip("@").rstrip("!"))
                    base = token[2:].casefold()
                    if token.casefold().startswith("e_") and (base in instructions or base in OPERATORS):
                        token = token[2:]
                    if token:
                        yield "instruction", token, dict(network=i)
                elif block[1].upper() in {"CONTACT", "COIL", "VARIN", "VAROUT", "VARINOUT"}:
                    for token in SYSTEM.findall(clean(block[3], True)):
                        if token.casefold() not in declared:
                            yield "variable", token, dict(network=i)
        elif kind == "ST":
            body = clean(part, True)
            breaks = [m.start() for m in re.finditer("\n", body)]
            for call in CALL.finditer(body):
                word = call[1].casefold()
                if word not in RESERVED:
                    yield (
                        "instruction",
                        declared.get(word, call[1]),
                        dict(**where, line=bisect_right(breaks, call.start()) + 1),
                    )
            for var in SYSTEM.finditer(body):
                if var[0].casefold() not in declared:
                    yield "variable", var[0], dict(**where, line=bisect_right(breaks, var.start()) + 1)


def check_project(
    kb, project, plc="", name="", issues_only=False, include_libraries=True, offset=0, limit=100
):
    """Check the staged snapshot, without inferring the target of an ASC export."""
    requested = plc.strip() or project.plc
    check(requested, "ASC/ZIP 不含机型，请用 plc 指定目标机型")
    cats = {kind: kb.catalog(kind) for kind in MATRICES}
    targets = {kind: cat.resolve(requested) for kind, cat in cats.items()}
    current = {}
    warnings = []
    for kind, cat in cats.items():
        if project.plc:
            try:
                current[kind] = cat.resolve(project.plc)
            except ValueError:
                warnings.append(f"{kind} 表未能识别工程原机型 {project.plc}")
        version = kb.info["languages"][cat.lang]["version"]
        if not version or version != project.version:
            warnings.append(
                f"{kind} 帮助版本 {version or '未知'} 与工程解析版本 {project.version} 不一致"
            )
    entries = project.entries.values()
    local = {o["name"].casefold() for o in entries if o["kind"] in {"FUN", "FB", "PRG"}}
    globals_ = {
        v["name"].casefold(): v["type"] for o in entries if o["kind"] == "GVL" for v in o["variables"]
    }
    objects = [project.find(name)] if name else entries
    hits = {}
    operators = Counter()
    scanned = 0
    skipped = []
    for obj in objects:
        if obj["library"] and not include_libraries:
            continue
        source = project.sources.get(obj["id"])
        if source is not None and obj.get("language") not in ("ST", *LADDERS):
            skipped.append(obj["name"])
        scanned += 1
        for kind, symbol, loc in symbols(obj, source, cats["instruction"].entries, globals_):
            key = symbol.casefold()
            if kind == "instruction" and key in local:
                continue
            cat = cats[kind]
            if kind == "instruction" and key in OPERATORS and key not in cat.entries:
                operators[key.upper()] += 1
                continue
            if (kind, key) not in hits:
                item = cat.evaluate(key, targets[kind])
                if item["status"] == "unknown":
                    item["name"] = symbol
                if kind in current and current[kind] != targets[kind]:
                    original = cat.evaluate(key, current[kind])
                    item["current_status"] = original["status"]
                    item["current_addresses"] = original.get("addresses", [])
                    item["current_values"] = original.get("values", [])
                    item["address_changed"] = bool(
                        item["current_addresses"]
                        and item.get("addresses")
                        and item["current_addresses"] != item["addresses"]
                    )
                    item["value_changed"] = bool(
                        item["current_values"]
                        and item.get("values")
                        and item["current_values"] != item["values"]
                    )
                hits[kind, key] = item | dict(occurrences=0, locations=[])
            item = hits[kind, key]
            item["occurrences"] += 1
            if len(item["locations"]) < 12:
                item["locations"].append(
                    dict(owner=obj["name"], owner_id=obj["id"], library=obj["library"], **loc)
                )

    def issue(x):
        return (
            x["status"] != "available"
            or x.get("address_changed", False)
            or x.get("value_changed", False)
        )

    items = sorted(
        (v for v in hits.values() if not issues_only or issue(v)),
        key=lambda x: (not issue(x), x["status"], x["name"]),
    )
    return page(items, offset, limit) | dict(
        plc=targets["instruction"],
        current_plc=project.plc,
        scanned_objects=scanned,
        skipped_bodies=skipped,
        issues_only=issues_only,
        counts=dict(Counter(v["status"] for v in hits.values())),
        address_changes=sum(v.get("address_changed", False) for v in hits.values()),
        value_changes=sum(v.get("value_changed", False) for v in hits.values()),
        sources={kind: kb.source(cat.lang, MATRICES[kind]) for kind, cat in cats.items()},
        compiled=False,
        warnings=warnings,
        unrated_operators=dict(operators),
        note="仅静态检查 ST 直接调用、LD 功能块及函数、sys_ 引用。每个符号最多展示 12 个位置。未知调用和地址变化需人工核对，仍须在 Pro7 编译全部。",
    )
