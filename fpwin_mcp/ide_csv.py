"""Prepare a new native import only from a session's verified, complete export."""

import csv
import io
import os
import re
from contextlib import contextmanager

from . import project_csv
from .analysis import hash_json
from .asc import encoding
from .project import check, digest
from .workspace import read_file


def reserves_gvl(project):
    return any(o[0].casefold() == "gvl" for o in project.objects.values())


def rehearsal(project):
    """Pro7 creates a group named GVL on import. Rename only the isolated input."""
    from .catalog import Catalog
    from .project import Project, records, uint

    if not reserves_gvl(project):
        return project
    alias = "McpCsvInput"
    keys = [i for i, o in project.objects.items() if o[0].casefold() == "gvl"]
    check(len(keys) == 1 and project.objects[keys[0]][2] == 13, "GVL 名称冲突，无法准备导入副本")
    key = keys[0]
    check(
        all(o[0].casefold() != alias.casefold() for o in project.objects.values())
        and not any(re.search(r"\b(?:GVL|McpCsvInput)\b", s, re.I) for s in project.sources.values())
        and not any(
            v["name"].casefold() == alias.casefold()
            for e in project.entries.values()
            for v in e.get("variables", [])
        ),
        "GVL 名称被引用或临时名称已占用，请改用文件级变量导入",
    )
    (row,) = (r for t, r in records(project.binary) if t == 2 and uint(r.data) == key)
    db = Catalog(bytearray(project.binary))
    db.replace_object(row, alias, csv_rehearsal=True)
    staged = Project(db.finish())
    check(
        staged.objects == project.objects | {key: (alias, *project.objects[key][1:])}
        and staged.entries == project.entries | {key: project.entries[key] | dict(name=alias)}
        and all(
            getattr(staged, k) == getattr(project, k)
            for k in (
                "sources",
                "tasks",
                "task_details",
                "sysrows",
                "addresses",
                "decls",
                "libraries",
                "plc",
                "version",
            )
        ),
        "临时 GVL 改名影响了其他工程内容",
    )
    return staged


def _lines(text, parsed):
    rows = {r["line"]: r for r in parsed["variables"]}
    reader = csv.reader(
        io.StringIO(text.removeprefix("\ufeff"), newline=""), delimiter=parsed["delimiter"], strict=True
    )
    for row in reader:
        yield row, rows.get(reader.line_num)


def _identity(text, parsed):
    # Don't let a separately edited file inject new metadata, directives or a different mapping.
    return [fields[:5] if item else fields for fields, item in _lines(text, parsed) if fields]


def prepare(project, path, key, baseline, edited):
    original = baseline.decode("utf-16")
    bom, codec = encoding(edited)
    requested = edited[len(bom) :].decode(codec)
    before, after = project_csv.parse(original), project_csv.parse(requested)
    check(
        _identity(original, before) == _identity(requested, after),
        "仅可修改本次导出表的初值和注释，请勿调整归属、顺序、地址、类型或分区",
    )
    report, candidate = project_csv.plan(project, {}, requested, expected_path=path)
    check(report["can_save"], "没有需要导入的变化")
    changed = {}
    for change in report["changes"]:
        var = change["after"]
        owner = "" if var["scope"] == "VAR_GLOBAL" else change["owner"]
        changed[owner.casefold(), var["name"].casefold()] = var
    auto = {(r["owner"].casefold(), r["name"].casefold()) for r in report["preserved_auto_addresses"]}
    gvls = {e["name"].casefold() for e in project.entries.values() if e["kind"] == "GVL"}
    auto_globals = {name for owner, name in auto if owner in gvls}
    # Keep all native section headers and empty quoted fields byte-for-byte.
    lines = io.StringIO(original, newline="").readlines()
    first = 0
    out = io.StringIO(newline="")
    sep = before["delimiter"]
    writer = csv.writer(out, delimiter=sep, lineterminator="\r\n")
    cleared = 0
    for row, item in _lines(original, before):
        if not item:
            continue
        check(all("\n" not in v and "\r" not in v for v in row), "原生导入暂不接受跨行变量")
        last = item["line"] - 1
        out.writelines(lines[first:last])
        first = last + 1
        owner, name = item["owner"].casefold(), item["name"].casefold()
        if (row[2] or row[3]) and (
            (owner, name) in auto
            or (item["scope"] in {"VAR_GLOBAL", "VAR_EXTERNAL"} and name in auto_globals)
        ):
            row[2:4] = ["", ""]
            cleared += 1
        if var := changed.get((owner, name)):
            row[5:7] = [var["initial"], var["comment"]]
        # Match the native export's quoted comment column, including empty comments.
        writer.writerow(row[:6])
        out.seek(out.tell() - 2)
        out.write(sep + '"' + row[6].replace('"', '""') + '"\r\n')
    out.writelines(lines[first:])
    clean = out.getvalue()
    _, verified = project_csv.plan(project, {}, clean, expected_path=path)
    check(candidate.sha256 == verified.sha256, "清理自动地址后声明不一致")
    content = b"\xff\xfe" + clean.encode("utf-16le")
    check(len(content) <= 1024004, "导入表过大")
    summary = dict(
        session_id=key,
        source_sha256=project.sha256,
        baseline_sha256=digest(baseline),
        csv_sha256=digest(edited),
        import_sha256=digest(content),
        changes=report["changes"],
        cleared_auto_addresses=cleared,
        replace_globals=[v["name"] for v in changed.values() if v["scope"] == "VAR_GLOBAL"],
        requires_full_compile=True,
    )
    return summary | dict(plan_sha256=hash_json(summary)), content, candidate


@contextmanager
def pinned(target, content):
    """Keep the import source read-only during the native dialog sequence."""
    check(target.resolve() == target, "导入路径已变化")
    with target.open("xb") as stream:
        stream.write(content)
    handle = None
    try:
        if os.name == "nt":
            import win32con
            import win32file

            handle = win32file.CreateFile(
                str(target),
                win32con.GENERIC_READ,
                win32con.FILE_SHARE_READ,
                None,
                win32con.OPEN_EXISTING,
                win32con.FILE_ATTRIBUTE_NORMAL,
                None,
            )
        check(target.resolve() == target and read_file(target, 1024004) == content, "导入文件已变化")
        yield
    finally:
        if handle is not None:
            handle.Close()
