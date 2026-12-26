"""Read-only structure queries for MCP or the standard-library command line."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from .asc import AscProject
from .project import GRAPHICS, KINDS, ProgramIndex, check, digest, string
from .sfc import read_chart

VIEWS = ("overview", "tree", "tasks", "objects", "variables", "source")
NODE_KINDS = (
    KINDS
    | GRAPHICS
    | {
        0: "project",
        3: "dut_folder",
        4: "pou_folder",
        5: "IL",
        8: "SFC",
        9: "actions",
        10: "transitions",
        11: "declarations",
        14: "task",
        18: "tasks",
        24: "library",
        26: "ST",
        33: "steps",
        42: "gvl_folder",
    }
)


class StructureProject(ProgramIndex):
    """Separate legacy/graph inspection from the supported project writer."""

    inspection = True

    def _identity(self):
        if b"Pro!Vers:" not in self.binary and re.search(rb"SC!VERS\0..6\.00\.00\0", self.binary, re.S):
            self.version = "6.00.00"
            self.legacy = True
            self.plc = None
        else:
            super()._identity()


def _page(rows, offset, limit):
    check(offset >= 0 and 1 <= limit <= 500, "offset 从 0 开始，limit 为 1..500")
    return dict(
        total=len(rows),
        items=rows[offset : offset + limit],
        next_offset=offset + limit if offset + limit < len(rows) else None,
    )


def _tree(p):
    if p.format != "pro":
        return [
            dict(id=k, parent_id=None, name=v["name"], kind=v["kind"], member=v.get("member"))
            for k, v in p.entries.items()
        ]
    rows = []
    for k, (name, parent, t) in p.objects.items():
        row = dict(
            id=k, parent_id=parent or None, name=name, kind=NODE_KINDS.get(t, "other"), type_code=t
        )
        if k in p.entries:
            row["language"] = p.entries[k].get("language")
        rows.append(row)
    return sorted(rows, key=lambda row: row["id"])


def _source(p, name):
    if (
        name.startswith("#")
        and name[1:].isdecimal()
        and (key := int(name[1:])) in getattr(p, "asc_bodies", {})
    ):
        return p.asc_bodies[key]
    if name.startswith("#") and name[1:].isdecimal() and p.format == "pro":
        key = int(name[1:])
        check(key in p.objects, "未知的正文编号")
        title, parent, t = p.objects[key]
        if p.objects.get(parent, ("", 0, 0))[2] in (9, 10):
            language = NODE_KINDS.get(t)
            check(language in ("LD", "IL", "FBD", "ST"), "不支持该 SFC 子程序语言")
            raw = p.content(key)
            if language == "ST":
                code = string(raw)[0]
            else:
                code = raw[: len(raw) // 2 * 2].decode("utf-16le")
            return key, title, language, code
    obj = p.find(name)
    check(obj["id"] in p.sources, "所选对象没有文本本体。SFC 请使用 get_sfc_chart")
    return obj["id"], obj["name"], obj["language"], p.sources[obj["id"]]


def inspect(p, view="overview", name="", offset=0, limit=100):
    check(view in VIEWS, "未知视图 " + view)
    entries = list(p.entries.values())
    details = getattr(p, "task_details", [])
    info = dict(format=p.format, version=p.version, plc=p.plc, sha256=p.sha256, view=view)
    if view == "overview":
        return info | dict(
            counts=dict(Counter(e["kind"] for e in entries)),
            languages=dict(Counter(e["language"] for e in entries if "language" in e)),
            declarations=sum(len(e["variables"]) for e in entries),
            tree_nodes=len(p.objects) if p.format == "pro" else len(entries),
            tasks=len(details),
            assigned_tasks=len(p.tasks),
            libraries=len(p.libraries),
            charts=[dict(id=e["id"], name=e["name"]) for e in entries if e.get("language") == "SFC"],
        )
    if view == "source":
        k, title, language, code = _source(p, name)
        return (
            info
            | dict(id=k, name=title, language=language, source_sha256=digest(code.encode()))
            | _page(code.splitlines(keepends=True), offset, limit)
        )
    if view == "tree":
        rows = _tree(p)
    elif view == "tasks":
        check(p.format == "pro", "仅原生 .pro 保存任务设置")
        rows = details
    elif view == "variables":
        owners = [p.find(name)] if name else entries
        rows = [{"owner": e["name"], "owner_id": e["id"], **v} for e in owners for v in e["variables"]]
    else:
        rows = [
            {k: v for k, v in e.items() if k not in ("variables", "editable")}
            | {"variable_count": len(e["variables"])}
            for e in entries
        ]
    if name and view != "variables":
        rows = [e for e in rows if (f"#{e['id']}" == name or name.casefold() in e["name"].casefold())]
    return info | _page(rows, offset, limit)


def _type(raw):
    """Keep dimensions symbolic. Never allocate an array of the declared size."""
    base = raw.strip()
    dimensions = []
    while m := re.match(r"ARRAY\s*\[([^\]]+)\]\s*OF\s+(.+)$", base, re.I):
        for bounds in m[1].split(","):
            parts = bounds.split("..")
            if len(parts) != 2:
                return raw, []
            dimensions.append(dict(lower=parts[0].strip(), upper=parts[1].strip()))
        base = m[2].strip()
    return base, dimensions


def dut(p, name, depth=6, offset=0, limit=100):
    check(1 <= depth <= 16, "depth 为 1..16")
    root = p.find(name)
    check(root["kind"] == "DUT", "请选择 DUT 对象")
    names = defaultdict(list)
    for obj in p.entries.values():
        if obj["kind"] == "DUT":
            names[obj["name"].casefold()].append(obj)
    rows = []

    def descend(obj, prefix, parents):
        for v in obj["variables"]:
            check(len(rows) < 20000, "展开字段过多，请降低 depth")
            base, dims = _type(v["type"])
            path = prefix + v["name"]
            row = dict(
                path=path, owner_id=obj["id"], level=len(parents), base_type=base, dimensions=dims, **v
            )
            rows.append(row)
            candidates = names.get(base.casefold(), [])
            local = [c for c in candidates if c["library"] == obj["library"]]
            targets = local or candidates
            if not targets:
                row["resolution"] = "scalar_or_external"
            elif len(targets) > 1:
                row["resolution"] = "ambiguous"
                row["candidate_ids"] = [c["id"] for c in targets]
            else:
                target = targets[0]
                i = target["id"]
                row["dut_id"] = i
                if i in parents:
                    row["resolution"] = "cycle"
                elif len(parents) >= depth:
                    row["resolution"] = "depth_limit"
                else:
                    row["resolution"] = "expanded"
                    descend(target, path + ("[]" if dims else "") + ".", parents + (i,))

    descend(root, "", (root["id"],))
    return dict(
        id=root["id"],
        name=root["name"],
        sha256=p.sha256,
        incomplete=any(x["resolution"] in ("ambiguous", "depth_limit", "cycle") for x in rows),
    ) | _page(rows, offset, limit)


def main():
    parser = argparse.ArgumentParser(
        description="Read a local FPWIN project without installing the MCP runtime"
    )
    parser.add_argument("path", type=Path)
    parser.add_argument("--view", choices=(*VIEWS, "dut", "sfc"), default="overview")
    parser.add_argument("--name", default="")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    try:
        suffix = args.path.suffix.lower()
        check(suffix in (".pro", ".asc", ".zip"), "CLI 支持 .pro、.asc 和 .zip")
        with args.path.open("rb") as f:
            data = f.read(128 * 1024 * 1024 + 1)
        check(0 < len(data) <= 128 * 1024 * 1024, "文件为空或超过 128 MiB")
        project = StructureProject(data) if suffix == ".pro" else AscProject(data, suffix)
        paging = dict(offset=args.offset, limit=args.limit)
        if args.view == "sfc":
            result = read_chart(project, project.find(args.name), **paging)
        elif args.view == "dut":
            result = dut(project, args.name, **paging)
        else:
            result = inspect(project, args.view, args.name, **paging)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
