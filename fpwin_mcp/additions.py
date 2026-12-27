"""Deterministic, copy-only additions to the Pro7 native program catalog."""

from __future__ import annotations

import re
import struct
import uuid
import zlib
from collections import defaultdict

from . import fp0h, variable_csv
from .analysis import assert_valid_location, check_changed_addresses, hash_json
from .catalog import Catalog
from .project import PRO775, Project, check, digest, ids, ladder_count, records, string, uint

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
                and len(value) <= (1_048_576 if key == "code" else 512),
                f"{key} 文本无效",
            )


def _variable(row, types=TYPES):
    _validate(row, {"name", "type", "initial", "address", "comment"}, {"name", "type"})
    value = dict(initial="", address="", comment="") | row
    typ = value["type"].upper()
    base = re.sub(r"^ARRAY\s*\[\s*\d+\s*\.\.\s*\d+\s*\]\s*OF\s+", "", typ)
    check(base in types, f"暂不支持新增 {typ} 类型")
    if typ in TYPES:
        value["type"] = typ
    value["comment"] = value["comment"].strip()
    if loc := value["address"]:
        assert_valid_location(loc)
        if typ not in TYPES:
            from .configuration import DT_LAST

            array = re.fullmatch(r"ARRAY\s*\[\s*(\d+)\s*\.\.\s*(\d+)\s*\]\s*OF\s+WORD", typ)
            check(array and loc.startswith("%MW5."), "复杂类型仅支持一维 WORD 数组的 %MW5 固定地址")
            first, last = map(int, array.groups())
            check(first <= last <= 32767, "WORD 数组上下界须在 0..32767 且有序")
            check(int(loc.split(".")[1]) + last - first <= DT_LAST, "WORD 数组超出 DT 地址范围")
            value["type"] = f"ARRAY [{first}..{last}] OF WORD"
            return value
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
        self.types = TYPES | {
            obj["name"].upper() for obj in project.entries.values() if obj["kind"] in ("FB", "DUT")
        }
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
            struct.pack("<IIIBBI", key, owner, kind, 64, 2 if kind in (50, 52) else 0, len(raw))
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
            row = _variable(value, self.types)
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
        if source is None and self.p.config.known_layout:
            # New directories and those with only FBs or SFCs lack a PROGRAM prototype.
            # Fixed attributes and column widths from the public FP-XH 7.7.x demos.
            fields = {
                "id": (bytes(9) + b"\x0c\x22", ""),
                "header_id": (bytes(10) + b"\x22", "头"),
                "body_id": (bytes(10) + b"\x02", "本体"),
            }
            return folder, fields, struct.pack("<10I", 95, 250, 125, 75, 250, 0, 0, 0, 0, 0)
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
        fields = {
            key: (templates[source[key]], self.p.objects[source[key]][0])
            for key in ("id", "header_id", "body_id")
        }
        return folder, fields, suffix

    def add_programs(self, values):
        if not values:
            return
        for obj in values:
            _validate(obj, {"name", "code", "externals"}, {"name", "code"})
        self.define([dict(o, kind="PRG") for o in values])

    def _declarations(self, owner, variables, kind, n, local, verified):
        result = []
        for v in variables:
            check(isinstance(v, dict) and not v.get("address"), "局部或成员变量不可指定地址")
            row = _variable({k: x for k, x in v.items() if k != "scope"}, self.types)
            field = _name(row["name"])
            check(field not in local and field != n, "成员或局部变量重名")
            local.add(field)
            scope = v.get("scope", "STRUCT" if kind == "DUT" else "VAR")
            allowed = {"STRUCT"} if kind == "DUT" else {"VAR", "VAR_EXTERNAL"}
            if kind in ("FB", "FUN"):
                allowed |= {"VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT"}
            check(isinstance(scope, str) and scope in allowed, f"不支持的变量作用域 {scope}")
            if scope == "VAR_EXTERNAL":
                check(
                    len(self.globals[field]) == 1
                    and self.globals[field][0]["type"].casefold() == row["type"].casefold(),
                    f"外部变量未找到或类型不符 {field}",
                )
            raw = (
                _text(row["name"])
                + MARKER
                + self._guid("var", self.db.high(4) + 1, row["name"])
                + bytes(2)
                + _text(row["comment"])
                + _text(row["type"])
                + _text(row["initial"])
            )
            if kind != "DUT":
                raw += _text(scope)
            result.append(self._decl(owner, 52 if kind == "DUT" else 50, raw))
            verified.append(row | {"scope": scope})
        return result

    def define(self, values):
        if not values:
            return
        folder, templates, suffix = self._prototype()
        for obj in values:
            variables = obj.get("variables", [])
            check(
                isinstance(variables, list) and len(variables) <= 500, "variables 需为至多 500 项的列表"
            )
            kind = obj["kind"]
            fields = (
                {"name", "kind"} if kind == "DUT" else {"name", "kind", "language", "code", "externals"}
            )
            if kind in ("FUN", "FB"):
                fields.add("enable")
                check(obj.get("enable", "off") in ("on", "off"), "enable 需为 on 或 off")
            if kind == "FUN":
                fields.add("return_type")
            _validate({k: v for k, v in obj.items() if k != "variables"}, fields, {"name", "kind"})
            name = obj["name"]
            n = _name(name)
            check(n not in self.used, f"同名变量或对象 {name}")
            self.used.add(n)
            key = self.db.high(2) + 1
            local = set()
            verified = []

            if kind == "DUT":
                folders = [
                    k for k, (_, parent, t) in self.p.objects.items() if parent == self.p.root and t == 3
                ]
                check(len(folders) == 1 and variables, "需要唯一 DUT 目录及至少一个成员")
                self.db.write(
                    2, struct.pack("<III", key, folders[0], 12) + templates["id"][0] + _text(name)
                )
                members = self._declarations(key, variables, kind, n, local, verified)
                self._content(
                    key,
                    MARKER
                    + self._guid("dut", key, name)
                    + struct.pack(f"<{1 + len(members)}I", len(members), *members)
                    + struct.pack("<10I", 250, 125, 75, 250, 90, 350, 1000, 1000, 1000, 0),
                )
                self.links[folders[0], 0].append(key)
                self.created.append(dict(name=name, kind=kind, id=key, variables=verified))
                continue
            lang = obj.get("language", "ST")
            check(lang in ("LD", "FBD", "ST"), "语言需为 LD、FBD 或 ST")
            code = re.sub(r"\r\n?|\n", "\r\n", obj.get("code", ""))
            check(code.strip(), f"{lang} 正文为空")
            if lang == "ST":
                body_raw = _text(code) + b"\x01"
            else:
                check(
                    code.strip().startswith("BODY")
                    and code.strip().endswith("END_BODY")
                    and ladder_count(code, lang, self.p.version) > 0,
                    "图形正文需包含完整 BODY 和网络",
                )
                body_raw = code.encode("utf-16le") + (b"\x00" if self.p.version == PRO775 else b"")
            header, body = key + 1, key + 2
            for dest, parent, typ, field in (
                (key, folder, {"PRG": 15, "FB": 16, "FUN": 17}[kind], "id"),
                (header, key, 11, "header_id"),
                (body, key, {"LD": 6, "FBD": 7, "ST": 26}[lang], "body_id"),
            ):
                template, label = templates[field]
                label = name if dest == key else label
                self.db.write(2, struct.pack("<III", dest, parent, typ) + template + _text(label))
            rows = self._declarations(header, variables, kind, n, local, verified)
            rows += self._externals(header, obj.get("externals", []), local)
            tail = b""
            enable = int(obj.get("enable") == "on")
            if kind == "FB":
                tail = struct.pack("<I", enable)
            if kind == "FUN":
                check(obj.get("return_type", "").upper() in self.types, "FUN 返回类型未定义")
                tail = b"\xff" * 4 + _text(obj["return_type"]) + struct.pack("<II", enable, 0)
            self._content(
                key,
                b"\xff" * 4
                + self._guid("pou", key, name)
                + struct.pack("<5I", header, body, 0, 0, 0)
                + tail,
            )
            self._content(header, MARKER + struct.pack(f"<{len(rows) + 1}I", len(rows), *rows) + suffix)
            self._content(body, body_raw)
            self.links[folder, 0].append(key)
            if kind == "PRG":
                self.programs[n] = [name]
            self.created.append(
                dict(
                    name=name,
                    id=key,
                    kind=kind,
                    language=lang,
                    header_id=header,
                    body_id=body,
                    return_type=obj.get("return_type", ""),
                    variables=verified,
                    externals=[v["name"] for v in verified if v["scope"] == "VAR_EXTERNAL"]
                    + obj.get("externals", []),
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
                row["type"].upper() in self.types and row.get("scope", "VAR_GLOBAL") == "VAR_GLOBAL",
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
            if self.p.config.fp0h:
                check(task["name"] in fp0h.TASKS, "此 FP0H 任务槽不可用")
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
            actual = entry["variables"]
            check(
                entry["name"] == obj["name"]
                and entry["kind"] == obj["kind"]
                and len(actual)
                == len(obj["variables"])
                + len(obj.get("externals", []))
                - sum(v["scope"] == "VAR_EXTERNAL" for v in obj["variables"])
                and all(row.items() <= actual[i].items() for i, row in enumerate(obj["variables"])),
                "新增对象声明复核失败",
            )
            if obj["kind"] == "DUT":
                continue
            check(
                entry["language"] == obj["language"]
                and entry["return_type"] == obj["return_type"]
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
            check_changed_addresses(candidate, added, "新增变量地址重叠")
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
    definitions=None,
):
    check(isinstance(project, Project), "请打开原生 .pro 工程")
    groups = (programs, global_variables, bindings, definitions)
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
        1
        <= len(rows)
        + len(definitions or [])
        + len(programs or [])
        + len(bindings or [])
        + len(external_variables)
        <= 100,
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
    for obj in definitions or []:
        check(
            isinstance(obj, dict) and obj.get("kind") in ("DUT", "FB", "FUN", "PRG"),
            "kind 需为 DUT、FB、FUN 或 PRG",
        )
        _name(obj.get("name"))
        if obj["kind"] in ("DUT", "FB"):
            build.types.add(obj["name"].upper())
    build.add_globals(gvl, rows)
    build.define(definitions)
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
            e["name"]
            for e in build.created
            if e["kind"] == "PRG" and e["name"].casefold() not in build.scheduled
        ],
        requires_full_compile=True,
        compiled_by_mcp=False,
    )
    return report | dict(plan_sha256=hash_json(report)), candidate
