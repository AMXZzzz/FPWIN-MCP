"""Resolve a portable set of declarations before allocating any target IDs."""

from collections import defaultdict

from . import additions
from .analysis import calls, hash_json
from .project import Project, check, string, uint
from .structure import _type


def _row(row):
    return {k: row[k] for k in ("name", "type", "initial", "comment", "address", "scope")}


def _definition(project, e):
    values = [_row(r) for r in e["variables"]]
    obj = dict(kind=e["kind"], name=e["name"], variables=values)
    if e["kind"] == "DUT":
        return obj
    check(e.get("language") in ("ST", "LD", "FBD"), f"不支持迁移正文 {e['name']}")
    obj.update(language=e["language"], code=project.sources[e["id"]].replace("\r\n", "\n"))
    if e["kind"] == "FUN":
        obj["return_type"] = e["return_type"]
    if e["kind"] in ("FB", "FUN"):
        enabled = 0
        if isinstance(project, Project):
            raw = project.content(e["id"])
            if e["kind"] == "FUN":
                pos = string(raw, 108)[1]
                check(len(raw) == pos + 8 and uint(raw, pos + 4) == 0, "未知 FUN 扩展")
            else:
                pos = 104
                check(len(raw) == 108, "未知 FB 扩展")
            enabled = uint(raw, pos)
            check(enabled in (0, 1), "未知 EN/ENO 布局")
        elif [(v["name"], v["scope"], v["type"]) for v in values[:2]] == [
            ("EN", "VAR_INPUT", "BOOL"),
            ("ENO", "VAR_OUTPUT", "BOOL"),
        ]:
            del values[:2]
            enabled = 1
        obj["enable"] = "on" if enabled else "off"
    return obj


def _index(project):
    objects, globals_ = defaultdict(list), defaultdict(list)
    for e in project.entries.values():
        if e["kind"] == "GVL":
            for row in e["variables"]:
                globals_[row["name"].casefold()].append((e, row))
        else:
            objects[e["name"].casefold()].append(e)
    return objects, globals_


def plan(target, libraries, source, names, task="", gvl="GVL", source_libraries=None):
    check(
        isinstance(target, Project) and source.format in ("pro", "asc", "zip", "sul"),
        "目标需为 .pro，来源需为 .pro、ASC、ZIP 或 .sul",
    )
    check(
        isinstance(names, list) and 1 <= len(names) <= 100 and all(isinstance(n, str) for n in names),
        "指定 1..100 个对象名",
    )
    src, sg = _index(source)
    dst, dg = _index(target)
    definitions, variables, reuse, bindings, conflicts = [], [], [], [], []
    visited, visiting, seen = set(), set(), set()
    edges = defaultdict(list)
    for edge in calls(source, source.sources):
        edges[edge["caller_id"]].append(edge["callee"])

    def need_type(typ):
        base, _ = _type(typ)
        if base.upper() not in additions.TYPES:
            visit(base, ("FB", "DUT"))

    def external(row):
        key = row["name"].casefold()
        check(len(sg[key]) == 1, f"外部变量定义缺失或重名 {key}")
        parent, v = sg[key][0]
        check(
            v["scope"] == "VAR_GLOBAL" and row["type"].casefold() == v["type"].casefold(),
            f"外部变量类型或作用域不符 {key}",
        )
        if key in seen:
            return
        seen.add(key)
        need_type(v["type"])
        if dg[key] or dst[key]:
            if len(dg[key]) == 1 and not dg[key][0][0]["library"] and _row(v) == _row(dg[key][0][1]):
                reuse.append(v["name"])
            else:
                conflicts.append(v["name"])
        else:
            check(not parent["library"], f"请先安装全局变量所属用户库 {key}")
            variables.append({k: x for k, x in _row(v).items() if k != "scope"})

    def visit(name, kinds):
        key = name.casefold()
        check(len(src[key]) == 1 and src[key][0]["kind"] in kinds, f"依赖缺失、重名或类型不符 {name}")
        e = src[key][0]
        check(key not in visiting, f"循环引用 {name}")
        if key in visited:
            return e
        check(len(visited) + len(visiting) < 100, "依赖过多，最多 100 个对象")
        visiting.add(key)
        obj = _definition(source, e)
        if obj.get("return_type"):
            need_type(obj["return_type"])
        for v in obj["variables"]:
            need_type(v["type"])
            if v["scope"] == "VAR_EXTERNAL":
                external(v)
        for dep in edges[e["id"]]:
            visit(dep, ("FB", "FUN"))
        if dst[key] or dg[key]:
            if len(dst[key]) == 1 and _definition(target, dst[key][0]) == obj:
                reuse.append(e["name"])
            else:
                conflicts.append(e["name"])
        else:
            check(not e["library"], f"请先安装对象所属用户库 {name}")
            definitions.append(obj)
        visiting.remove(key)
        visited.add(key)
        return e

    for name in dict.fromkeys(n.casefold() for n in names):
        e = visit(name, ("PRG", "FB", "FUN", "DUT"))
        if task and e["kind"] == "PRG":
            existing = [t for t, progs in target.tasks.items() if name in map(str.casefold, progs)]
            if not existing:
                bindings.append(dict(task=task, program=e["name"]))
            elif list(map(str.casefold, existing)) != [task.casefold()]:
                conflicts.append(e["name"] + " (task)")
    check(not task or any(src[n.casefold()][0]["kind"] == "PRG" for n in names), "绑定任务需要指定 PRG")
    report = dict(
        operation="pro7_copy",
        source_sha256=target.sha256,
        import_sha256=source.sha256,
        import_libraries=source_libraries or {},
        libraries=libraries,
        requested=names,
        reused=reuse,
        conflicts=conflicts,
        objects=[o["name"] for o in definitions],
        global_variables=variables,
        bindings=bindings,
        gvl=gvl,
        can_save=not conflicts and bool(definitions or variables or bindings),
        compiled_by_mcp=False,
        requires_full_compile=True,
    )
    candidate = None
    if report["can_save"]:
        result, candidate = additions.plan(
            target,
            libraries,
            definitions=definitions,
            global_variables=variables,
            bindings=bindings,
            gvl=gvl,
        )
        for obj in definitions:
            check(
                _definition(candidate, candidate.find(obj["name"])) == obj,
                "复制后声明、正文或使能设置不符",
            )
        report.update(sha256=candidate.sha256, unbound_new_programs=result["unbound_new_programs"])
    return report | {"plan_sha256": hash_json(report)}, candidate
