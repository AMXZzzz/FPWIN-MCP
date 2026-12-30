"""Static checks only. No compiler, controller connection, or device state."""

from __future__ import annotations

import collections
import json
import re

from . import fp0h, fp0r
from .asc import clean
from .project import LADDERS, address, check, digest, network_type, networks, sections

LD_CALL = re.compile(r"B\(B_FB,(\w+)!,(\w+),[^\r\n]*?,,([^;\r\n]*)\);")


def hash_json(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def declaration(item, comments=True):
    ignored = {"id"} if comments else {"id", "comment"}
    return [{k: v for k, v in row.items() if k not in ignored} for row in item["variables"]]


def fingerprint(item, text):
    parts = [item.get("language"), item.get("return_type"), declaration(item), text]
    if "type_definition" in item:
        parts.append(item["type_definition"])
    return hash_json(parts)


def library_fingerprint(project, obj, text):
    """Canonicalize only the representation differences observed in Pro7's library cache."""
    if project.format == "sul" and obj["kind"] == "FB":
        rows = obj["variables"]
        pins = [
            (v["name"], v["scope"], v["type"], v["initial"], v["address"], v["comment"])
            for v in rows[:2]
        ]
        if pins == [
            ("EN", "VAR_INPUT", "BOOL", "FALSE", "", ""),
            ("ENO", "VAR_OUTPUT", "BOOL", "FALSE", "", ""),
        ]:
            obj = obj | {"variables": rows[2:]}
    return fingerprint(obj, text.rstrip("\r\n") if text is not None else None)


def inventory(project, sources, kind="", *, library_cache=False):
    return [
        {
            "name": obj["name"],
            "kind": obj["kind"],
            "id": k,
            "library": obj["library"],
            "sha256": library_fingerprint(project, obj, sources.get(k))
            if library_cache
            else hash_json([fingerprint(obj, None), project.charts[k]])
            if k in getattr(project, "charts", {})
            else fingerprint(obj, sources.get(k)),
        }
        for k, obj in project.entries.items()
        if not kind or kind.upper() == obj["kind"]
    ]


def calls(project, sources):
    """Direct calls, with FB instances resolved using the caller's declarations."""
    targets = collections.defaultdict(list)
    for k, obj in project.entries.items():
        if obj["kind"] in ("FB", "FUN"):
            targets[obj["name"].casefold()].append(k)
    result = []
    for k, text in sources.items():
        item = project.entries[k]
        declared = {v["name"].casefold(): v["type"] for v in item["variables"]}
        for kind, part, location in sections(item["language"], text):
            if kind in LADDERS:
                number = location["network"]
                for fb, inst, _ in LD_CALL.findall(part):
                    if fb.casefold() in targets or fb.upper().startswith("FB_"):
                        result.append(
                            dict(
                                caller=item["name"],
                                caller_id=k,
                                callee=fb,
                                instance=inst,
                                network=number,
                                targets=targets.get(fb.casefold(), []),
                            )
                        )
                for fun in re.findall(r"B\(B_F,(\w+)!,", part):
                    if fun.casefold() in targets:
                        result.append(
                            dict(
                                caller=item["name"],
                                caller_id=k,
                                callee=fun,
                                instance="",
                                network=number,
                                targets=targets[fun.casefold()],
                            )
                        )
            else:
                for match in re.finditer(r"\b(\w+)\s*\(", clean(part, True)):
                    word = match[1].casefold()
                    name = declared.get(word, match[1])
                    if name.casefold() not in targets and not name.upper().startswith(("FB_", "FUN_")):
                        continue
                    result.append(
                        dict(
                            caller=item["name"],
                            caller_id=k,
                            callee=name,
                            instance=match[1] if word in declared else "",
                            **location,
                            line=part.count("\n", 0, match.start()) + 1,
                            targets=targets.get(name.casefold(), []),
                        )
                    )
    return result


def word_count(typ, duts, seen=()):
    typ = re.sub(r"\s+", "", typ.upper())
    if typ in ("INT", "UINT", "WORD"):
        return 1
    if typ in ("DINT", "UDINT", "DWORD", "REAL", "TIME"):
        return 2
    if len(seen) > 16:
        return None
    if m := re.fullmatch(r"ARRAY\[(\d+)\.\.(\d+)\]OF(.+)", typ):
        count = int(m[2]) - int(m[1]) + 1
        inner = word_count(m[3], duts, (*seen, typ))
        return inner * count if inner and 0 < count <= 65536 else None
    if typ in duts and typ not in seen:
        lengths = [word_count(v["type"], duts, (*seen, typ)) for v in duts[typ]]
        if lengths and all(lengths):
            return sum(lengths)
    return None


def footprints(project):
    """Yield physical bit identities and half-open word intervals without large expansions."""
    duts = {o["name"].upper(): o["variables"] for o in project.entries.values() if o["kind"] == "DUT"}
    for obj in project.entries.values():
        for row in obj["variables"]:
            loc = row["address"]
            if not loc:
                continue
            item = dict(
                owner=obj["name"], name=row["name"], variable_id=row["id"], address=loc, fp=address(loc)
            )
            if not item["fp"]:
                yield item, "invalid", 0, 0
            elif loc.startswith(("%MW", "%MD")):
                start = int(loc.rsplit(".", 1)[1])
                length = word_count(row["type"], duts)
                yield item, "DT" if length else "unknown", start, start + (length or 1)
            else:
                yield item, item["fp"], 0, 1


def address_issues(project):
    used = collections.defaultdict(list)
    plc = getattr(project, "plc", "")
    limit = fp0h.DT_LAST if plc in fp0h.MODELS else fp0r.DT_LIMITS.get(plc)
    for row, space, start, end in footprints(project):
        if space == "invalid":
            yield row | {"level": "error", "code": "invalid_address"}
            continue
        if space == "unknown":
            yield row | {"level": "warning", "code": "unknown_word_span"}
            space = "DT"
        if row["address"].startswith("%MD") and start % 2:
            yield row | {"level": "warning", "code": "odd_double_word"}
        if space == "DT" and limit is not None and end - 1 > limit:
            yield row | {
                "level": "error",
                "code": "dt_out_of_range",
                "end": end - 1,
                "maximum": limit,
            }
        for lo, hi, other in used[space]:
            if lo < end and start < hi:
                yield row | {"level": "error", "code": "address_overlap", "other": other}
        used[space].append((start, end, row))


def check_changed_addresses(project, changed, overlap_message):
    """Check only new or edited locations, including both sides of each collision."""
    for issue in address_issues(project):
        if issue["code"] == "address_overlap":
            check(
                issue["variable_id"] not in changed and issue["other"]["variable_id"] not in changed,
                overlap_message,
            )
        elif issue["code"] == "dt_out_of_range" and issue["variable_id"] in changed:
            raise ValueError(
                f"{issue['name']} 占用至 DT{issue['end']}，超出 {project.plc} 范围 DT0..DT{issue['maximum']}"
            )


def validate(project, sources, library_status):
    issues = list(address_issues(project))
    if project.format == "pro":
        issues.extend(
            dict(code="configuration_layout", level="warning", detail=detail)
            for detail in project.config.problems
        )
        issues.extend(project.config.interrupt_warnings())
    for path, h in library_status.items():
        if not h:
            issues.append(dict(level="error", code="library_unavailable", library=path))
    globs = collections.defaultdict(list)
    for obj in project.entries.values():
        if obj["kind"] == "GVL":
            for v in obj["variables"]:
                globs[v["name"].casefold()].append(v["type"])
    for key, src in sources.items():
        obj = project.entries[key]
        varmap = {v["name"].casefold(): v["type"].casefold() for v in obj["variables"]}
        for v in obj["variables"]:
            if not v["scope"].startswith("VAR_EXTERNAL"):
                continue
            expected = globs.get(v["name"].casefold(), [])
            if not expected or not any(
                re.sub(r"\s+", "", t.casefold()) == re.sub(r"\s+", "", v["type"].casefold())
                for t in expected
            ):
                issues.append(
                    dict(level="warning", code="external_unresolved", owner=obj["name"], name=v["name"])
                )
        if obj["language"] not in LADDERS:
            continue
        for num, block in enumerate(networks(src), 1):
            if network_type(block[0]) == "ST":
                continue
            for fb, inst, raw in LD_CALL.findall(block[0]):
                where = dict(owner=obj["name"], network=num, instance=inst, fb=fb)
                if varmap.get(inst.casefold()) != fb.casefold():
                    issues.append(where | dict(level="warning", code="instance_type"))
                defs = [
                    o
                    for o in project.entries.values()
                    if o["kind"] == "FB" and o["name"].casefold() == fb.casefold()
                ]
                if len(defs) != 1:
                    continue
                expected = []
                for pin in defs[0]["variables"]:
                    scope = pin["scope"]
                    if scope.startswith(("VAR_INPUT", "VAR_IN_OUT")):
                        expected.append(("B", pin["name"].casefold()))
                    if scope.startswith(("VAR_OUTPUT", "VAR_IN_OUT")):
                        expected.append(("A", pin["name"].casefold()))
                actual = [(d, name.casefold()) for d, name in re.findall(r"\?([AB])([^?]+)", raw)]
                # Pro7 can supply an implicit enable pair even when absent from the declaration.
                enable = {("B", "en"), ("A", "eno")}
                if not enable.intersection(expected) and enable.issubset(actual):
                    actual = [pin for pin in actual if pin not in enable]
                if collections.Counter(expected) != collections.Counter(actual):
                    issues.append(where | dict(level="warning", code="pin_set"))
    for edge in calls(project, sources):
        if len(edge["targets"]) != 1:
            issues.append(edge | dict(level="warning", code="unresolved_call"))
    return issues


def assert_valid_location(loc):
    check(
        isinstance(loc, str) and len(loc) <= 64 and address(loc),
        "请使用 IEC 地址，例如 %IX0.0、%QX1.10、%MX0.250.1、%MW5.32500、%MD5.32700",
    )
    check(all(0 <= int(n) <= 65535 for n in re.findall(r"\d+", loc)), "地址数值超限")
