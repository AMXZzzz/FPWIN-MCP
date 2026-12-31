"""Edit native variables in a copy and re-read declarations and affected bodies."""

import re
from collections import defaultdict

from . import additions, variable_csv
from .analysis import calls, check_changed_addresses, hash_json
from .asc import clean
from .project import Project, address, body_span, check, network_type, networks, string

ASSIGN = re.compile(r"\s*(?::=|=>)")


def _tokens(text, names):
    mask = clean(text, True)
    parts = []
    start = 0
    # Scan each syntactic token once. Do not rename selectors or named arguments.
    previous = ""
    for m in re.finditer(r"\w+|\S", mask):
        before, previous = previous, m[0]
        new = names.get(m[0].casefold())
        if new is None or before in (".", "#", "%"):
            continue
        if before in ("(", ",") and ASSIGN.match(mask, m.end()):
            continue
        parts.extend([text[start : m.start()], new])
        start = m.end()
    return "".join(parts) + text[start:]


def rename(text, language, names):
    if language == "ST":
        return _tokens(text, names)
    check(language in ("LD", "FBD"), "不支持该语言的自动改名")
    for m in reversed(networks(text)):
        a, b = body_span(m[0])
        a += m.start()
        b += m.start()
        body = text[a:b]
        if network_type(m[0]) == "ST":
            code = _tokens(body, names)
        else:

            def block(match):
                kind, operand = match[1], match[2]
                if kind in ("COMMENT", "F"):
                    return match[0]
                value = _tokens(operand, names)
                check(
                    value == operand or kind in ("VARIN", "VAROUT", "CONTACT", "COIL", "FB", "VARINOUT"),
                    "含未知图形操作数，不能自动改名",
                )
                return match[0][: match.start(2) - match.start()] + value

            code = re.sub(r"B\(B_(\w+),[^,\r\n]*,([^,\r\n]*)", block, body)
        text = text[:a] + code + text[b:]
    return text


def _encode(old, row):
    raw = old.unpack(18)
    _, i = string(raw)
    _, j = string(raw, i + 4)
    prefix = raw[i : j + 2]
    fields = ["comment", "type", "initial"]
    if row["scope"] == "VAR_GLOBAL":
        fields.append("address")
    if row["scope"] != "STRUCT":
        fields.append("scope")
    return additions._text(row["name"]) + prefix + b"".join(additions._text(row[k]) for k in fields)


def plan(p, libraries, owner, changes=None, variables_csv="", add_missing=False):
    check(isinstance(p, Project), "请选择原生 .pro")
    if owner == "*":
        from .project_csv import plan as project_csv_plan

        check(not changes and not add_missing, "全部项目 CSV 仅更新已有声明的初值和注释")
        return project_csv_plan(p, libraries, variables_csv)
    obj = p.find(owner)
    check(not obj["library"], "用户库缓存只读")
    rows = {v["name"].casefold(): v for v in obj["variables"]}
    check(len(rows) == len(obj["variables"]), "作用域有重名变量")
    check(changes is None or isinstance(changes, list), "changes 需为列表")
    items = list(changes or [])
    inserts = []
    preserved = []
    if variables_csv:
        check(obj["kind"] == "GVL", "CSV 差异导入只适用于 GVL")
        incoming, native = variable_csv.parse(variables_csv)
        for row in incoming:
            if row["name"].casefold() not in rows:
                check(add_missing, "CSV 含新变量，请确认 add_missing，改名应显式使用 new_name")
                inserts.append(row)
            else:
                # Pro7's CSV includes compiler allocations without marking their origin.
                # Never turn an existing automatic address into a fixed one implicitly.
                if native and row["address"] and not rows[row["name"].casefold()]["address"]:
                    preserved.append(dict(name=row["name"], csv_address=row.pop("address")))
                items.append(row)
    check(1 <= len(items) + len(inserts) <= 500, "每次 1..500 项")
    build = additions._Builder(p)
    edits = {}
    before_after = []
    replacements = defaultdict(dict)
    seen = set()

    def update(e, old, new):
        key = old["id"]
        check(key not in edits, "重复修改变量")
        edits[key] = new
        before_after.append(dict(owner=e["name"], before=old, after=new))
        if old["name"] != new["name"] and e["id"] in p.sources:
            replacements[e["id"]][old["name"].casefold()] = new["name"]

    for item in items:
        additions._validate(
            item, {"name", "new_name", "type", "initial", "comment", "address"}, {"name"}
        )
        name = item["name"].casefold()
        check(name not in seen and name in rows, f"变量不存在或重复 {name}")
        seen.add(name)
        old = rows[name]
        scope = old["scope"]
        check(
            scope in ("VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "VAR_GLOBAL", "STRUCT"),
            "外部变量请从 GVL 更新，其他特殊作用域只读",
        )
        delta = {k: v for k, v in item.items() if k not in ("name", "new_name")}
        if "new_name" in item:
            delta["name"] = item["new_name"]
        new = old | delta
        if old == new:
            continue
        if old["name"] != new["name"]:
            n = additions._name(new["name"])
            check(n == name or (n not in rows and n not in build.used and n not in seen), "改名冲突")
            check(n not in [x["name"].casefold() for x in edits.values()], "目标变量名重复")
            check(scope != "STRUCT", "DUT 成员改名涉及跨对象引用，暂不自动改名")
            if scope not in ("VAR", "VAR_GLOBAL"):
                check(
                    not any(obj["id"] in edge["targets"] for edge in calls(p, p.sources)),
                    "已被调用的接口引脚不可单独改名",
                )
        check(not new["address"] or scope == "VAR_GLOBAL", "仅 GVL 可指定地址")
        new["comment"] = new["comment"].strip()
        if old["type"] != new["type"] or old["address"] != new["address"]:
            checked = additions._variable(
                {k: new[k] for k in ("name", "type", "initial", "comment", "address")}, build.types
            )
            new.update(checked, fp=address(new["address"]))
        if old == new:
            continue
        if scope == "VAR_GLOBAL":
            check(len(build.globals[name]) == 1, "全局变量重名")
            for e in p.entries.values():
                if e["kind"] not in ("PRG", "FB", "FUN"):
                    continue
                extern = [
                    v
                    for v in e["variables"]
                    if v["name"].casefold() == name and v["scope"] == "VAR_EXTERNAL"
                ]
                if not extern:
                    continue
                check(
                    not e["library"]
                    and e["editable"]
                    and len(extern) == 1
                    and extern[0]["type"].casefold() == old["type"].casefold(),
                    f"外部声明不一致或只读 {e['name']}",
                )
                var = extern[0]
                check(
                    not any(
                        v["id"] != var["id"] and v["name"].casefold() == new["name"].casefold()
                        for v in e["variables"]
                    ),
                    f"改名会覆盖局部变量 {e['name']}",
                )
                synced = var | {"name": new["name"], "type": new["type"]}
                for k in ("comment", "initial"):
                    if var[k] == old[k]:
                        synced[k] = new[k]
                if synced != var:
                    update(e, var, synced)
        update(obj, old, new)
    for key in sorted(edits, key=lambda k: p.decls[k].offset):
        old = p.decls[key]
        build.db.replace_variable(old, _encode(old, edits[key]))
    sources = p.sources.copy()
    for key, names in replacements.items():
        entry = p.entries[key]
        body = entry["body_id"]
        code = sources[key] = rename(sources[key], entry["language"], names)
        if code != p.sources[key]:
            raw = (
                additions._text(code) + p.content(body)[-1:]
                if entry["language"] == "ST"
                else code.encode("utf-16le") + p.ladder_suffixes.get(key, b"")
            )
            build._content(body, raw)
    candidate = Project(build.db.finish())
    for key, e in p.entries.items():
        expected = [edits.get(v["id"], v) for v in e["variables"]]
        check(candidate.entries[key] == e | {"variables": expected}, "声明回读不一致")
    check(
        candidate.sources == sources
        and p.config.stamp == candidate.config.stamp
        and p.tasks == candidate.tasks
        and p.libraries == candidate.libraries
        and p.address_comments == candidate.address_comments,
        "正文或工程配置发生意外变化",
    )
    check_changed_addresses(candidate, edits, "变量地址重叠")
    if inserts:
        _, candidate = additions.plan(candidate, libraries, global_variables=inserts, gvl=owner)
    report = dict(
        operation="pro7_variables",
        owner=obj["name"],
        source_sha256=p.sha256,
        sha256=candidate.sha256,
        libraries=libraries,
        changes=before_after,
        added=inserts,
        unchanged=len(items) - sum(e["owner"] == obj["name"] for e in before_after),
        changed_sources=[p.entries[k]["name"] for k in replacements if p.sources[k] != sources[k]],
        can_save=candidate.sha256 != p.sha256,
        compiled_by_mcp=False,
        requires_full_compile=True,
    )
    if preserved:
        report["preserved_auto_addresses"] = preserved
    return report | {"plan_sha256": hash_json(report)}, candidate
