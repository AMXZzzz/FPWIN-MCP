"""Read Pro7's SECTION-based all-project export and reconcile declarations by owner."""

import csv
import io
from collections import defaultdict
from pathlib import PureWindowsPath

from .analysis import hash_json
from .project import Project, address, check, digest
from .variable_csv import PRO7

SECTIONS = ("COMMON", "GLOBAL_VARS", "TASK_POOL", "POU_POOL", "TYPE", "PLC_CONFIG")
LOCAL = {"VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "VAR_EXTERNAL"}


def parse(text):
    check(isinstance(text, str) and len(text) <= 1024000 and "\0" not in text, "工程 CSV 无效或过长")
    text = text.removeprefix("\ufeff")
    check(text.startswith(("SECTION;", "SECTION,")), "请传 Pro7 导出的全部项目变量 CSV")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=text[7], strict=True)
    seen, rows, metadata = [], [], {}
    section = owner = lib = ""
    try:
        for row in reader:
            if not row:
                continue
            key = row[0]
            if key == "SECTION":
                check(
                    len(row) == 2 and row[1] in SECTIONS and row[1] not in seen, "未知或重复的 CSV 分区"
                )
                section, owner, lib = row[1], "", ""
                seen.append(section)
                continue
            if section == "COMMON" and key in {"PROJECT", "Control FPWIN Pro7"}:
                check(len(row) == 2 and key not in metadata and row[1], "工程 CSV 文件头不完整")
                metadata[key] = row[1]
            elif section == "GLOBAL_VARS" and key == "LIBNAME":
                check(len(row) == 2 and row[1], "库名无效")
                lib = row[1]
            elif section == "POU_POOL" and key == "POUNAME":
                check(len(row) == 2 and row[1], "POU 名称无效")
                owner = row[1]
            elif key != "VARNUMBER" and key.startswith("VAR"):
                line = reader.line_num
                check(len(row) == 7, f"工程 CSV 第 {line} 行应有七列")
                item = dict(zip(PRO7, row, strict=True))
                if key == "VAR_GLOBAL":
                    check(section == "GLOBAL_VARS" and lib == "Project", f"第 {line} 行不是工程全局声明")
                else:
                    check(
                        section == "POU_POOL" and key in LOCAL and owner, f"不支持第 {line} 行的作用域"
                    )
                    prefix, dot, name = item["name"].partition(".")
                    check(
                        dot and prefix.casefold() == owner.casefold() and name,
                        f"第 {line} 行 POU 归属错误",
                    )
                    item["name"] = name
                check(
                    not item["fp"] or (item["address"] and address(item["address"]) == item["fp"]),
                    f"第 {line} 行 IEC 与 FP 地址不符",
                )
                rows.append(dict(item, owner=owner, line=line))
                check(len(rows) <= 5000, "工程 CSV 超过 5000 行变量")
    except csv.Error as exc:
        raise ValueError(f"工程 CSV 第 {reader.line_num} 行错误") from exc
    check(seen == list(SECTIONS) and len(metadata) == 2, "请提供未截断的 Pro7 全部项目变量导出")
    return dict(
        project=PureWindowsPath(metadata["PROJECT"]).name,
        project_path=metadata["PROJECT"],
        version=metadata["Control FPWIN Pro7"],
        delimiter=reader.dialect.delimiter,
        variables=rows,
    )


def plan(p, libraries, variables_csv, *, expected_path=None):
    from .variable_edits import plan as update

    check(isinstance(p, Project), "请选择可编辑 .pro 工程")
    parsed = parse(variables_csv)
    if expected_path is not None:
        check(
            PureWindowsPath(parsed["project_path"]) == PureWindowsPath(expected_path),
            "CSV 工程路径与副本不符",
        )
    check(parsed["version"] == p.version, "CSV 与当前工程的 Pro7 版本不同，请重新导出")
    index = {}
    for obj in p.entries.values():
        if obj["library"] or obj["kind"] not in ("GVL", "FB", "FUN", "PRG"):
            continue
        prefix = "" if obj["kind"] == "GVL" else obj["name"].casefold()
        for var in obj["variables"]:
            key = prefix, var["name"].casefold()
            check(key not in index, "工程声明重名，无法唯一定位 " + var["name"])
            index[key] = obj["name"], var
    changes = defaultdict(list)
    addresses = {}
    preserved, external, seen = [], [], set()
    for item in parsed["variables"]:
        owner, name = item["owner"].casefold(), item["name"].casefold()
        key = owner, name
        tag = f"第 {item['line']} 行 {item['name']}"
        check(key not in seen and key in index, tag + " 重复或找不到原声明")
        seen.add(key)
        actual, var = index[key]
        check(
            var["scope"] == item["scope"] and var["type"].casefold() == item["type"].casefold(),
            tag + " 作用域或变量类型不同",
        )
        if var["scope"] == "VAR_EXTERNAL":
            external.append((item, var, tag))
            continue
        if not owner:
            addresses[name] = item["address"].casefold()
        if var["address"]:
            check(var["address"].casefold() == item["address"].casefold(), tag + " 固定地址不同")
        elif item["address"]:
            preserved.append(dict(owner=actual, name=var["name"], csv_address=item["address"]))
        fields = {"initial": item["initial"], "comment": item["comment"].strip()}
        delta = {k: v for k, v in fields.items() if v != var[k]}
        if delta:
            changes[actual].append(dict(name=var["name"], **delta))
    check(len(seen) == len(index), "CSV 缺少工程声明，请重新导出完整表。不会删除或跳过变量")
    check(
        len(changes) <= 64 and sum(map(len, changes.values())) <= 500, "单次最多更新 64 个对象、500 项"
    )
    candidate, updated = p, []
    for owner, items in changes.items():
        report, candidate = update(candidate, libraries, owner, changes=items)
        updated.extend(report["changes"])
    new_globals = {
        var["name"].casefold(): var
        for obj in candidate.entries.values()
        if not obj["library"] and obj["kind"] == "GVL"
        for var in obj["variables"]
    }
    for item, var, tag in external:
        name = var["name"].casefold()
        check(("", name) in index, tag + " 无唯一的 GVL 来源")
        _, original = index["", name]
        current = new_globals[name]
        check(
            not item["address"] or item["address"].casefold() == addresses[name],
            tag + " 外部引用地址与 GVL 不一致",
        )
        check(
            all(item[k] in (var[k], original[k], current[k]) for k in ("comment", "initial"))
            and current["type"].casefold() == var["type"].casefold(),
            tag + " 不得单独更改外部引用，请从 GVL 更新",
        )
    check(candidate.sources == p.sources and candidate.tasks == p.tasks, "程序体或任务发生意外变化")
    result = dict(
        operation="pro7_variables",
        dialect="pro7.project",
        source_sha256=p.sha256,
        sha256=candidate.sha256,
        libraries=libraries,
        changes=updated,
        added=[],
        csv_text_sha256=digest(variables_csv.encode("utf-8")),
        csv_project=parsed["project"],
        csv_version=parsed["version"],
        matched=len(seen),
        external_references=len(external),
        owners=list(changes),
        preserved_auto_addresses=preserved,
        can_save=candidate.sha256 != p.sha256,
        requires_full_compile=True,
        compiled_by_mcp=False,
        native_menu_import=False,
    )
    return result | dict(plan_sha256=hash_json(result)), candidate
