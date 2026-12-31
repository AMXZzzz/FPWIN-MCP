"""Single-project, read-only MCP snapshots. Each section uses the same parsed input."""

from __future__ import annotations

from . import structure
from .project import check, digest
from .sfc import _sections, read_chart

SECTIONS = ("tree", "objects", "declarations", "tasks", "sources", "duts", "sfc", "configuration")


def _source(key, name, language, code, **extra):
    return dict(id=key, name=name, language=language, code=code, sha256=digest(code.encode()), **extra)


def _chart_sources(p, entry, chart):
    # Include unused action/transition definitions too. Several steps can share one body.
    referenced = {
        element["body_id"]
        for node in chart["items"]
        for element in [node, *node.get("actions", [])]
        if element.get("body_id") is not None and element.get("body_resolved") is not False
    }
    if entry["id"] in getattr(p, "asc_charts", {}):
        _, actions = p.asc_charts[entry["id"]]
        available = referenced | set(actions.values())
    else:
        available = set(_sections(p, entry["body_id"], 9)) | set(_sections(p, entry["body_id"], 10))
    for key in sorted(available):
        yield _source(
            *structure._source(p, f"#{key}"), chart_id=chart["id"], referenced=key in referenced
        )


def snapshot(p, sections=None):
    selected = SECTIONS if sections is None else sections
    check(selected and set(selected) <= set(SECTIONS), "sections 可选 " + "、".join(SECTIONS))
    check(len(selected) == len(set(selected)), "sections 不应重复")
    info = structure.inspect(p)
    entries = list(p.entries.values())
    result = dict(overview=info, sha256=p.sha256, sections=list(selected))
    if "tree" in selected:
        result["tree"] = p.config_rows if getattr(p, "configuration_only", False) else structure._tree(p)
    if "objects" in selected:
        result["objects"] = [
            {k: v for k, v in e.items() if k not in ("variables", "editable", "type_definition")}
            | {"variable_count": len(e["variables"])}
            for e in entries
        ]
    if "declarations" in selected:
        result["declarations"] = [
            dict(owner_id=e["id"], owner=e["name"], kind=e["kind"], variables=e["variables"])
            for e in entries
        ]
    if "tasks" in selected:
        result["tasks"] = structure.task_rows(p)
        result["task_metadata_present"] = p.format == "pro" or bool(getattr(p, "export_metadata", None))
    if "configuration" in selected:
        result["configuration"] = getattr(p, "config_rows", [])
    if "duts" in selected:
        # Keep one definition per type instead of expanding the same nested array for each use.
        result["duts"] = [
            dict(
                id=e["id"],
                name=e["name"],
                library=e.get("library"),
                fields=e["variables"],
                definition=e.get("type_definition", {"kind": "struct"}),
            )
            for e in entries
            if e["kind"] == "DUT"
        ]
    if "sources" in selected:
        result["sources"] = [
            _source(e["id"], e["name"], e.get("language"), p.sources[e["id"]])
            for e in entries
            if e["id"] in p.sources
        ]
    if "sfc" in selected or "sources" in selected:
        charts = []
        for e in entries:
            if e.get("language") != "SFC":
                continue
            chart = read_chart(p, e, full=True)
            if "sources" in selected:
                result["sources"].extend(_chart_sources(p, e, chart))
            if "sfc" in selected:
                charts.append(chart)
        if "sfc" in selected:
            result["sfc"] = charts
    return result
