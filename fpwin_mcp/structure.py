"""Read-only structure queries for MCP or the standard-library command line."""

from __future__ import annotations

import argparse
import json
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path

from .asc import AscProject
from .project import GRAPHICS, INSPECT_75, KINDS, ProgramIndex, check, digest, string
from .sfc import read_chart

VIEWS = (
    "overview",
    "tree",
    "tasks",
    "objects",
    "variables",
    "source",
    "configuration",
    "container",
    "container_strings",
)
# Release names listed in the local Pro7 What's New topic t-0000014305.
# A known name is not evidence of a compatible record layout.
LISTED_75 = (
    "7.5.0.0",
    "7.5.0.1",
    "7.5.1.0",
    "7.5.1.1",
    "7.5.2.0",
    "7.5.2.1",
    "7.5.3.0",
    "7.5.3.1",
    "7.5.4.0",
)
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


# Two linked metadata records in the old project directory. The two bytes on
# either side of the version are not part of the ASCII field.
_SC_ROW = struct.Struct("<H5IHHI8s2x8s2x")
_SC_CONTROLS = ("7.2.3.0", "7.6.0.0")


def _sc_version(binary):
    rows = {}
    for hit in re.finditer(rb"SC!VERS\0", binary):
        pos = hit.start() - 30
        if pos < 0 or pos + _SC_ROW.size > len(binary):
            continue
        tag, size, used, table, nxt, prev, key, kind, count, _, raw = _SC_ROW.unpack_from(binary, pos)
        if (tag, size, used, table, kind, count) != (0xFEFE, _SC_ROW.size, 28, 0, 1, 1):
            continue
        if key in (4, 5):
            check(key not in rows, "SC!VERS 目录记录重复")
            rows[key] = (pos, nxt, prev, raw)
    # 6.00.00 can be paired with the older "7.100" compatibility marker.
    # Do not let a loose 6.x string mask a structured 7.x pair.
    if not any(re.fullmatch(rb"7\.\d\.\d\.\d\0", row[3]) for row in rows.values()):
        if re.search(rb"SC!VERS\0..6\.00\.00\0", binary, re.S):
            return "6.00.00"
    check(rows.keys() == {4, 5}, "SC!VERS 版本记录不完整")
    left, right = rows[4], rows[5]
    check(left[1] == right[0] and right[2] == left[0], "SC!VERS 目录链接不一致")
    check(left[3] == right[3] and left[3].endswith(b"\0"), "SC!VERS 版本不一致")
    version = left[3][:-1].decode("ascii")
    check(INSPECT_75.fullmatch(version) or version in _SC_CONTROLS, "未核对的 SC!VERS 工程版本")
    return version


class StructureProject(ProgramIndex):
    """Separate legacy/graph inspection from the supported project writer."""

    inspection = True

    def _identity(self):
        if b"Pro!Vers:" not in self.binary:
            self.version = _sc_version(self.binary)
            self.legacy = True
            self.plc = None
        elif INSPECT_75.fullmatch(version := self._attribute(b"Pro!Vers:")):
            self.version = version
            self.plc = self._attribute(b"PLC!Type:")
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


def task_rows(p):
    if getattr(p, "export_metadata", None):
        return [
            dict(
                id=i,
                name=title,
                single=single,
                interval=interval,
                priority=priority,
                programs=p.tasks.get(title, []),
                source="asc",
            )
            for i, (title, (single, interval, priority)) in enumerate(p.exported_tasks.items(), 1)
        ]
    return getattr(p, "task_details", [])


def inspect(p, view="overview", name="", offset=0, limit=100):
    check(view in VIEWS, "未知视图 " + view)
    entries = list(p.entries.values())
    details = task_rows(p)
    info = dict(format=p.format, version=p.version, plc=p.plc, sha256=p.sha256, view=view)
    if view in ("container", "container_strings"):
        from .container_report import report

        check(p.format == "pro", "底层容器报告仅适用于 .pro")
        return info | report(p.binary, offset, limit, strings=view == "container_strings", query=name)
    if getattr(p, "export_metadata", None):
        info["configuration"] = p.export_metadata
    if getattr(p, "configuration_only", False):
        info.update(inspection_only=True, configuration_only=True, has_program_source=False)
        check(
            view in ("overview", "configuration", "tree", "objects", "tasks"),
            "纯配置 ASC 不含程序正文、声明和任务绑定",
        )
        if view == "overview":
            return info | dict(
                tree_nodes=len(p.config_rows),
                counts=dict(Counter(e["kind"] for e in entries)),
                declarations=0,
                languages={},
                tasks=len(details),
                assigned_tasks=0,
                libraries=0,
                charts=[],
            )
        if view != "tasks":
            view = "configuration"
    if getattr(p, "legacy", False):
        info.update(inspection_only=True, version_source="SC!VERS")
        if p.version in _SC_CONTROLS:
            info.update(
                compatibility="legacy_sc",
                note="旧目录只读解析。未确认 PLC 机型或原版编译兼容性。",
            )
    if getattr(p, "headerless", False):
        info.update(
            inspection_only=True,
            headerless=True,
            version_source="unknown",
            latin1_fallback=p.legacy_encodings,
        )
    if p.version and INSPECT_75.fullmatch(p.version):
        info.update(
            inspection_only=True,
            compatibility="experimental_7_5",
            listed_release=p.version in LISTED_75,
            release_reference="t-0000014305",
            note="按可识别的 7.5.x 记录只读解析，未验证原版 IDE。不可据此判断可编辑或可编译。",
        )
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
    if view == "configuration":
        check(getattr(p, "config_rows", None), "工程不含 ASC 配置树")
        rows = p.config_rows
    elif view == "tree":
        rows = _tree(p)
    elif view == "tasks":
        check(
            p.format == "pro" or getattr(p, "export_metadata", None),
            "请用原生 .pro 或含配置头的 ASC 查看任务设置",
        )
        rows = details
    elif view == "variables":
        owners = [p.find(name)] if name else entries
        rows = [{"owner": e["name"], "owner_id": e["id"], **v} for e in owners for v in e["variables"]]
    else:
        rows = [
            {k: v for k, v in e.items() if k not in ("variables", "editable", "type_definition")}
            | ({"dut_kind": e["type_definition"]["kind"]} if "type_definition" in e else {})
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

    def resolve(row, obj, parents):
        """Follow aliases without generating fictitious fields or losing array dimensions."""
        base, dims = _type(row["type"])
        while True:
            row.update(base_type=base, dimensions=dims)
            candidates = names.get(base.casefold(), [])
            local = [c for c in candidates if c["library"] == obj["library"]]
            targets = local or candidates
            if not targets:
                row["resolution"] = "scalar_or_external"
                return None, parents
            if len(targets) > 1:
                row["resolution"] = "ambiguous"
                row["candidate_ids"] = [c["id"] for c in targets]
                return None, parents
            target = targets[0]
            i = target["id"]
            row["dut_id"] = i
            if i in parents:
                row["resolution"] = "cycle"
                return None, parents
            if len(parents) >= depth:
                row["resolution"] = "depth_limit"
                return None, parents
            parents = parents + (i,)
            definition = target.get("type_definition", {})
            if definition.get("kind") != "alias":
                row["resolution"] = "enum" if definition else "expanded"
                return target, parents
            row.setdefault("aliases", []).append(target["name"])
            base, other_dims = _type(definition["target"])
            dims.extend(other_dims)

    def descend(obj, prefix, parents):
        for v in obj["variables"]:
            check(len(rows) < 20000, "展开字段过多，请降低 depth")
            path = prefix + v["name"]
            row = dict(path=path, owner_id=obj["id"], level=len(parents), **v)
            rows.append(row)
            target, chain = resolve(row, obj, parents)
            if target and row["resolution"] == "expanded":
                descend(target, path + ("[]" if row["dimensions"] else "") + ".", chain)

    meta = dict(id=root["id"], name=root["name"], sha256=p.sha256)
    target, chain = root, (root["id"],)
    definition = root.get("type_definition", {})
    if definition.get("kind") == "alias":
        meta["definition"] = definition
        meta["target"] = dict(type=definition["target"])
        target, chain = resolve(meta["target"], root, chain)
    if target:
        enum = target.get("type_definition")
        if enum:
            meta.setdefault("definition", dict(kind="enum", initial=enum["initial"]))
            meta["enum"] = dict(name=target["name"], initial=enum["initial"])
            rows = [dict(index=i, **m) for i, m in enumerate(enum["members"])]
        else:
            descend(target, "", chain)
    incomplete = any(
        x.get("resolution") in ("ambiguous", "depth_limit", "cycle")
        for x in [meta.get("target", {}), *rows]
    )
    return meta | dict(incomplete=incomplete) | _page(rows, offset, limit)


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
        if args.view in ("container", "container_strings"):
            from .container_report import report

            check(suffix == ".pro", "底层容器报告仅适用于 .pro")
            print(
                json.dumps(
                    report(
                        data,
                        args.offset,
                        args.limit,
                        strings=args.view == "container_strings",
                        query=args.name,
                    ),
                    ensure_ascii=True,
                )
            )
            return
        project = (
            StructureProject(data) if suffix == ".pro" else AscProject(data, suffix, inspection=True)
        )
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
