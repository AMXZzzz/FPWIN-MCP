"""Deterministic, copy-only additions to the Pro7 native program catalog."""

from __future__ import annotations

import re
import struct
import uuid
import zlib
from collections import defaultdict

from . import variable_csv
from .analysis import address_issues, assert_valid_location, hash_json
from .catalog import Catalog
from .project import Project, check, digest, ids, records, string, uint

MARKER = b"\xfe\xff\xff\xff"
TYPES = {"BOOL", "INT", "UINT", "WORD", "DINT", "UDINT", "DWORD", "REAL", "TIME"}
RESERVED = TYPES | set(
    "PROGRAM END_PROGRAM VAR VAR_GLOBAL VAR_EXTERNAL END_VAR TRUE FALSE IF THEN ELSE END_IF FUNCTION FUNCTION_BLOCK TYPE STRUCT AND OR NOT".split()
)


def _text(value):
    data = value.encode("utf-16le")
    return struct.pack("<I", len(data) // 2) + data


def _name(value):
    check(
        isinstance(value, str)
        and re.fullmatch(r"[^\W\d]\w{0,62}", value)
        and value.upper() not in RESERVED,
        f"标识符无效或保留 {value}",
    )
    return value.casefold()


def _validate(obj, keys, required):
    check(
        isinstance(obj, dict) and required <= obj.keys() <= keys,
        f"字段需包含 {sorted(required)}，可用 {sorted(keys)}",
    )
    for key, value in obj.items():
        if key == "externals":
            check(
                isinstance(value, list) and len(value) <= 100 and all(isinstance(x, str) for x in value),
                "externals 应为变量名列表",
            )
        else:
            check(
                isinstance(value, str)
                and "\0" not in value
                and len(value) <= (65536 if key == "code" else 512),
                f"{key} 文本无效",
            )


def _variable(row):
    _validate(row, {"name", "type", "initial", "address", "comment"}, {"name", "type"})
    value = dict(initial="", address="", comment="") | row
    typ = value["type"] = value["type"].upper()
    check(typ in TYPES, f"暂不支持新增 {typ} 类型")
    value["comment"] = value["comment"].strip()
    if loc := value["address"]:
        assert_valid_location(loc)
        family = (
            ("%IX", "%QX", "%MX")
            if typ == "BOOL"
            else ("%MW",)
            if typ in ("INT", "UINT", "WORD")
            else ("%MD",)
        )
        check(loc.startswith(family), "地址类型与变量类型不匹配")
    return value


class _Builder:
    def __init__(self, project):
        self.p = project
        self.db = Catalog(project.binary)
        self.links = defaultdict(list)
        self.used = {obj["name"].casefold() for obj in project.entries.values()}
        self.globals = defaultdict(list)
        self.programs = {}
        self.rows = []
        self.created = []
        self.appended = {}
        self.bound = []
        self.scheduled = {n.casefold() for names in project.tasks.values() for n in names}
        for e in project.entries.values():
            if e["kind"] == "GVL":
                for row in e["variables"]:
                    self.used.add(row["name"].casefold())
                    if not e["library"]:
                        self.globals[row["name"].casefold()].append(row)
            if e["kind"] == "PRG" and not e["library"]:
                self.programs.setdefault(e["name"].casefold(), []).append(e["name"])

    def _guid(self, kind, key, name):
        token = uuid.uuid5(uuid.NAMESPACE_OID, f"{self.p.sha256}/{kind}/{key}/{name.casefold()}")
        return _text("{" + str(token).upper() + "}")

    def _content(self, key, raw):
        blob = zlib.compress(raw)
        payload = struct.pack("<IIiI", key, 0, -4 - len(blob), len(raw)) + blob
        self.db.write(6, payload, self.p.contents.get(key))

    def _decl(self, owner, kind, raw):
        key = self.db.high(4) + 1
        self.db.write(
            4,
            struct.pack("<IIIBBI", key, owner, kind, 64, 2 if kind == 50 else 0, len(raw))
            + zlib.compress(raw),
        )
        return key

    def _variable(self, owner, row, external):
        kind = 50 if external else 51
        raw = (
            _text(row["name"]) + MARKER + self._guid("var", self.db.high(4) + 1, row["name"]) + bytes(2)
        )
        raw += _text(row["comment"]) + _text(row["type"]) + _text(row["initial"])
        raw += _text("VAR_EXTERNAL") if external else _text(row["address"]) + _text("VAR_GLOBAL")
        return self._decl(owner, kind, raw)

    def add_globals(self, gvl, values):
        if not values:
            return
        item = self.p.find(gvl)
        check(item["kind"] == "GVL" and not item["library"], "请选择工程自己的 GVL")
        key = item["id"]
        check(self.p.content(key).startswith(MARKER), "未知全局变量目录")
        for value in values:
            row = _variable(value)
            n = _name(row["name"])
            check(n not in self.used, f"同名变量或对象 {row['name']}")
            self.used.add(n)
            row["id"] = self._variable(key, row, False)
            self.links[key, 4].append(row["id"])
            self.globals[n].append(row)
            self.rows.append(row)

    def _prototype(self):
        folders = [
            k for k, (_, owner, kind) in self.p.objects.items() if owner == self.p.root and kind == 4
        ]
        check(len(folders) == 1, "没有唯一的工程 POU 目录")
        folder = folders[0]
        source = next(
            (
                e
                for e in self.p.entries.values()
                if e["kind"] == "PRG"
                and not e["library"]
                and self.p.objects[e["id"]][1] == folder
                and e["language"] in ("LD", "ST", "FBD")
            ),
            None,
        )
        check(source, "缺少可核对的 PROGRAM 记录")
        data = self.p.content(source["id"])
        check(
            len(data) == 104 and data[:4] == b"\xff" * 4 and data[92:] == bytes(12),
            "不支持的 PROGRAM 元数据",
        )
        raw = self.p.content(source["header_id"])
        check(raw.startswith(MARKER), "未知程序头")
        suffix = raw[8 + 4 * len(ids(raw, 4)) :]
        check(len(suffix) == 40, "未知程序头布局")
        templates = {uint(r.data): r.data[12:23] for t, r in records(self.p.binary) if t == 2}
        return folder, source, templates, suffix

    def add_programs(self, values):
        if not values:
            return
        folder, source, templates, suffix = self._prototype()
        for obj in values:
            _validate(obj, {"name", "code", "externals"}, {"name", "code"})
            name = obj["name"]
            n = _name(name)
            check(n not in self.used, f"同名变量或对象 {name}")
            self.used.add(n)
            code = re.sub(r"\r\n?|\n", "\r\n", obj["code"])
            check(code.strip(), "ST 正文为空")
            key = self.db.high(2) + 1
            header, body = key + 1, key + 2
            for dest, parent, kind, field in (
                (key, folder, 15, "id"),
                (header, key, 11, "header_id"),
                (body, key, 26, "body_id"),
            ):
                template = source[field]
                label = name if dest == key else self.p.objects[template][0]
                self.db.write(
                    2, struct.pack("<III", dest, parent, kind) + templates[template] + _text(label)
                )
            external = self._externals(header, obj.get("externals", []), set())
            self._content(
                key,
                b"\xff" * 4 + self._guid("pou", key, name) + struct.pack("<5I", header, body, 0, 0, 0),
            )
            self._content(
                header, MARKER + struct.pack(f"<{len(external) + 1}I", len(external), *external) + suffix
            )
            self._content(body, _text(code) + b"\x01")
            self.links[folder, 0].append(key)
            self.programs[n] = [name]
            self.created.append(
                dict(
                    name=name,
                    id=key,
                    header_id=header,
                    body_id=body,
                    externals=obj.get("externals", []),
                    code_sha256=digest(code.encode("utf-8")),
                )
            )

    def _externals(self, header, names, used):
        external = []
        for name in names:
            ref = name.casefold()
            check(ref not in used and len(self.globals[ref]) == 1, f"全局变量未找到或重复 {ref}")
            used.add(ref)
            row = self.globals[ref][0]
            check(
                row["type"] in TYPES and row.get("scope", "VAR_GLOBAL") == "VAR_GLOBAL",
                "外部变量类型或作用域不支持",
            )
            external.append(self._variable(header, row, True))
        return external

    def append_externals(self, targets):
        for label, names in targets.items():
            entry = self.p.find(label)
            key = entry["id"]
            check(
                entry["kind"] == "PRG" and entry["editable"] and key not in self.appended,
                "只能给可编辑的已有工程 PROGRAM 追加外部变量，同一程序一次指定",
            )
            header = entry["header_id"]
            raw = self.p.content(header)
            check(raw.startswith(MARKER) and len(raw) == 48 + 4 * len(ids(raw, 4)), "未知程序头布局")
            existing = {v["name"].casefold() for v in entry["variables"]}
            rows = self._externals(header, names, existing)
            self.links[header, 4].extend(rows)
            self.appended[key] = dict(
                program=entry["name"], header_id=header, externals=names, rows=rows
            )

    def bind(self, values):
        for item in values:
            _validate(item, {"task", "program"}, {"task", "program"})
            n = item["program"].casefold()
            check(
                len(self.programs.get(n, [])) == 1 and n not in self.scheduled,
                "程序不存在、重名或已绑定",
            )
            name = self.programs[n][0]
            tasks = [t for t in self.p.task_details if t["name"].casefold() == item["task"].casefold()]
            check(len(tasks) == 1, "任务不存在或重名")
            task = tasks[0]
            key = task["id"]
            raw = self.p.content(key)
            pos = 4
            for _ in range(3):
                _, pos = string(raw, pos)
            check(raw[pos : pos + 4] == MARKER and self.p.objects[key][2] == 14, "未知任务目录")
            row = self._decl(key, 53, _text(name) + MARKER + bytes(6))
            self.links[key, pos + 4].append(row)
            self.scheduled.add(n)
            self.bound.append(dict(task=task["name"], program=name, id=row))

    def finish(self):
        for (key, pos), added in self.links.items():
            raw = self.p.content(key)
            refs = ids(raw, pos)
            after = pos + 4 + 4 * len(refs)
            count = len(refs) + len(added)
            self._content(
                key, raw[:pos] + struct.pack(f"<{count + 1}I", count, *refs, *added) + raw[after:]
            )
        candidate = Project(self.db.finish())
        p = self.p

        def settings(project):
            stamp = project.config.stamp
            fields = {k: v for k, v in stamp["fields"].items() if not k.startswith("task:")}
            return stamp | {"fields": fields}

        check(
            settings(p) == settings(candidate)
            and p.libraries == candidate.libraries
            and p.plc == candidate.plc
            and p.version == candidate.version
            and p.address_comments == candidate.address_comments,
            "工程配置或库发生意外变化",
        )
        for key, entry in p.entries.items():
            new = candidate.entries[key]
            if key in self.appended:
                plan = self.appended[key]
                old = entry["variables"]
                actual = new["variables"][len(old) :]
                check(
                    new["variables"][: len(old)] == old
                    and new | {"variables": old} == entry
                    and p.sources[key] == candidate.sources[key]
                    and [v["id"] for v in actual] == plan["rows"]
                    and [v["name"].casefold() for v in actual if v["scope"] == "VAR_EXTERNAL"]
                    == [n.casefold() for n in plan["externals"]],
                    "已有程序外部变量复核失败",
                )
            elif (key, 4) in self.links:
                old = entry["variables"]
                actual = new["variables"][len(old) :]
                check(
                    new["variables"][: len(old)] == old
                    and len(actual) == len(self.rows)
                    and all(
                        row.items() <= var.items() for row, var in zip(self.rows, actual, strict=True)
                    ),
                    "GVL 复核失败",
                )
            else:
                check(
                    new == entry and p.sources.get(key) == candidate.sources.get(key),
                    "原有对象发生意外变化",
                )
        for obj in self.created:
            entry = candidate.entries[obj["id"]]
            check(
                entry["name"] == obj["name"]
                and entry["language"] == "ST"
                and digest(candidate.sources[obj["id"]].encode("utf-8")) == obj["code_sha256"]
                and [v["name"].casefold() for v in entry["variables"] if v["scope"] == "VAR_EXTERNAL"]
                == [n.casefold() for n in obj["externals"]],
                "新增程序复核失败",
            )
        tasks = {name: list(names) for name, names in p.tasks.items()}
        for binding in self.bound:
            tasks.setdefault(binding["task"], []).append(binding["program"])
        check(tasks == candidate.tasks, "任务绑定复核失败")
        added = {row["id"] for row in self.rows if row["address"]}
        if added:
            for issue in address_issues(candidate):
                check(
                    issue["code"] != "address_overlap"
                    or {issue["variable_id"], issue["other"]["variable_id"]}.isdisjoint(added),
                    "新增变量地址重叠",
                )
        return candidate


def plan(
    project,
    libraries,
    *,
    programs=None,
    global_variables=None,
    bindings=None,
    gvl="GVL",
    variables_csv="",
    external_variables=None,
):
    check(isinstance(project, Project), "请打开原生 .pro 工程")
    groups = (programs, global_variables, bindings)
    check(all(x is None or isinstance(x, list) for x in groups), "新增参数应为列表")
    if external_variables is None:
        external_variables = {}
    check(
        isinstance(external_variables, dict)
        and all(
            isinstance(k, str)
            and isinstance(v, list)
            and 0 < len(v) <= 100
            and all(isinstance(n, str) and len(n) <= 63 for n in v)
            for k, v in external_variables.items()
        ),
        "external_variables 应为已有程序名到全局变量名数组的映射",
    )
    rows = list(global_variables or [])
    if variables_csv:
        rows.extend(variable_csv.read(variables_csv))
    check(
        1 <= len(rows) + len(programs or []) + len(bindings or []) + len(external_variables) <= 100,
        "每次需新增 1 至 100 项",
    )
    check(
        sum(
            len(p.get("externals", []))
            for p in programs or []
            if isinstance(p, dict) and isinstance(p.get("externals"), list)
        )
        + sum(map(len, external_variables.values()))
        <= 100,
        "外部变量引用过多",
    )
    build = _Builder(project)
    build.add_globals(gvl, rows)
    build.add_programs(programs)
    build.append_externals(external_variables)
    build.bind(bindings or [])
    candidate = build.finish()
    report = dict(
        operation="pro7_additions",
        source_sha256=project.sha256,
        sha256=candidate.sha256,
        libraries=libraries,
        programs=build.created,
        updated_programs=list(build.appended.values()),
        global_variables=build.rows,
        gvl=gvl,
        bindings=build.bound,
        unbound_new_programs=[
            e["name"] for e in build.created if e["name"].casefold() not in build.scheduled
        ],
        requires_full_compile=True,
        compiled_by_mcp=False,
    )
    return report | dict(plan_sha256=hash_json(report)), candidate
