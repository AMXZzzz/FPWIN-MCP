"""Reference-aware edits to a private Pro7 catalog. No vendor runtime or PLC access."""

import copy
import re
import struct

from . import fp0h
from .additions import MARKER, _Builder, _name, _text
from .analysis import hash_json
from .asc import clean
from .configuration import XH_TASKS
from .project import Project, body_span, check, ids, network_type, networks, records, string, uint


def _list(raw, pos, values):
    end = pos + 4 + 4 * len(ids(raw, pos))
    return raw[:pos] + struct.pack(f"<{len(values) + 1}I", len(values), *values) + raw[end:]


def _task_pos(raw):
    pos = 4
    for _ in range(3):
        _, pos = string(raw, pos)
    check(raw[pos : pos + 4] == MARKER, "未知任务目录")
    return pos + 4


def _locations(e, source):
    """Only expose syntactic ST bodies and graphical instructions, never network titles."""
    if e["language"] == "ST":
        yield True, 0, len(source), {}
        return
    for n, m in enumerate(networks(source), 1):
        a, b = body_span(m[0])
        yield network_type(m[0]) == "ST", m.start() + a, m.start() + b, {"network": n}


def _word(value):
    return re.compile(r"(?<!\w)" + re.escape(value) + r"(?!\w)", re.I)


def _change_type(rec, old, new):
    # Change only the counted type; keep whitespace in comments and the original scope flags.
    raw = rec.unpack(18)
    pos = string(raw)[1]
    pos = string(raw, pos + 4)[1] + 2
    pos = string(raw, pos)[1]
    typ, end = string(raw, pos)
    check(typ == old, "变量类型不匹配")
    return raw[:pos] + _text(new) + raw[end:]


def _config(p):
    stamp = p.config.stamp
    return stamp | {"fields": {k: v for k, v in stamp["fields"].items() if not k.startswith("task:")}}


class _Edit:
    def __init__(self, p, item):
        self.p, self.item = p, item
        self.build = _Builder(p)
        self.entries = copy.deepcopy(p.entries)
        self.sources = p.sources.copy()
        self.tasks = copy.deepcopy(p.task_details)
        self.refs, self.blockers = [], []
        self.objects = {uint(r.data): r for t, r in records(p.binary) if t == 2}

    def ref(self, kind, owner, *, block=False, **location):
        row = dict(kind=kind, owner=owner, **location)
        self.refs.append(row)
        if block:
            self.blockers.append(row)

    def drop_rows(self, key, pos, remove):
        raw = self.p.content(key)
        refs = ids(raw, pos)
        check(all(refs.count(i) == 1 for i in remove), "目录引用不唯一")
        self.build._content(key, _list(raw, pos, [x for x in refs if x not in remove]))

    def delete_variable(self):
        p, item = self.p, self.item
        owner = p.find(item["owner"])
        check(not owner["library"], "库声明只读")
        rows = [r for r in owner["variables"] if r["name"].casefold() == item["name"].casefold()]
        check(len(rows) == 1, "变量不存在或同名")
        row = rows[0]
        oid = owner["id"]
        name = row["name"]
        word = _word(name)
        direct = [_word(loc) for loc in (row["address"], row["fp"]) if loc]
        interface = row["scope"] in ("VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "STRUCT")
        global_var = owner["kind"] == "GVL"
        check(row["scope"] != "STRUCT" or len(owner["variables"]) > 1, "不能删除结构体最后一个成员")
        for k, e in p.entries.items():
            local = [v for v in e["variables"] if word.fullmatch(v["name"])]
            if global_var and k != oid:
                for v in local:
                    if v["scope"] == "VAR_EXTERNAL" or e["kind"] == "GVL":
                        self.ref(
                            "declaration", e["name"], block=True, variable_id=v["id"], scope=v["scope"]
                        )
            if interface and k != oid:
                for v in e["variables"]:
                    if _word(owner["name"]).search(v["type"]):
                        self.ref("interface", e["name"], block=True, variable=v["name"])
                if _word(owner["name"]).search(clean(p.sources.get(k, ""), True)) or _word(
                    owner["name"]
                ).search(e.get("return_type", "")):
                    self.ref("interface", e["name"], block=True)
            in_scope = k == oid or (global_var and (not local or local[0]["scope"] == "VAR_EXTERNAL"))
            if not (in_scope or direct):
                continue
            for v in e["variables"]:
                if in_scope and (word.search(clean(v["initial"], True)) or word.search(v["type"])):
                    self.ref("initializer_or_type", e["name"], block=True, variable=v["name"])
            if k not in p.sources:
                continue
            text = p.sources[k]
            for st, a, b, where in _locations(e, text):
                code = text[a:b]
                mask = (
                    clean(code, True)
                    if st
                    else re.sub(r"B\(B_COMMENT,[^\r\n]*", lambda m: " " * len(m[0]), code)
                )
                for alias in direct:
                    for m in alias.finditer(mask):
                        self.ref(
                            "direct_address",
                            e["name"],
                            block=True,
                            address=m[0],
                            line=text.count("\n", 0, a + m.start()) + 1,
                            **where,
                        )
                if not in_scope:
                    continue
                for m in word.finditer(mask):
                    self.ref(
                        "source",
                        e["name"],
                        block=True,
                        line=text.count("\n", 0, a + m.start()) + 1,
                        **where,
                    )
        if self.blockers:
            return
        key = owner.get("header_id", oid)
        self.drop_rows(key, 84 if owner["kind"] == "DUT" else 4, {row["id"]})
        self.build.db.retire(4, p.decls[row["id"]])
        self.entries[oid]["variables"].remove(row)

    def _create_slot(self, name):
        """Only reconstruct a missing, predefined FP-XH task. Preserve directory order."""
        from .model_change import MODELS

        order = ["Programs", "Programs 2", *(f"Interrupt {i}" for i in range(24)), "Timer Interrupt"]
        choices = {
            "Programs": ("TRUE", "0"),
            "Timer Interrupt": ("FALSE", "T#10ms"),
            **{f"Interrupt {i}": (f"I{i}", "0") for i in range(8)},
        }
        check(
            self.p.plc in MODELS and self.p.config.profile and name in choices,
            "仅可补建 FP-XH 预置任务。自定义循环任务会触发 C4001",
        )
        current = [t["name"] for t in self.tasks]
        check(current == [n for n in order if n != name], "任务目录不是仅缺一个槽的标准 FP-XH 布局")
        parents = {self.p.objects[t["id"]][1] for t in self.tasks}
        check(
            len(parents) == 1
            and not any(typ == 14 and title == name for title, _, typ in self.p.objects.values()),
            "任务归属不唯一",
        )
        folder = parents.pop()
        data = self.p.content(folder)
        refs = list(ids(data))
        check(
            self.p.objects[folder][1:] == (self.p.root, 18) and refs == [t["id"] for t in self.tasks],
            "任务目录不一致",
        )
        pos = order.index(name)
        key = self.build.db.high(2) + 1
        refs.insert(pos, key)
        self.build._content(folder, _list(data, 0, refs))
        self.build.db.write(2, struct.pack("<III", key, folder, 14) + bytes(10) + b"\x22" + _text(name))
        single, interval = choices[name]
        task = dict(
            id=key, name=name, single=single, interval=interval, priority="31", bindings=[], programs=[]
        )
        self.tasks.insert(pos, task)
        self.ref("create_task", name, task_id=key)
        return task

    def _bindings(self, source, target=None, index=None, interval=None):
        payload = None
        name = self.item["name"]
        if source:
            task, b = source
            k = task["id"]
            raw = self.p.content(k)
            pos = _task_pos(raw)
            values = list(ids(raw, pos))
            values.remove(b["id"])
            rec = self.p.decls[b["id"]]
            payload = rec.unpack(18)
            task["bindings"].remove(b)
            task["programs"] = [v["program"] for v in task["bindings"]]
            self.ref("unbind", task["name"], program=name)
            if target is not task:
                self.build.db.retire(4, rec)
                self.build._content(k, _list(raw, pos, values))
        if not target:
            return
        k = target["id"]
        if k in self.p.objects:
            raw = self.p.content(k)
        else:
            raw = (
                b"\xff" * 4
                + _text(target["single"])
                + _text(target["interval"])
                + _text("31")
                + MARKER
                + struct.pack("<III", 0, 250, 250)
                + bytes(32)
            )
        pos = _task_pos(raw)
        if not source or source[0] is not target:
            values = list(ids(raw, pos))
            row = self.build._decl(
                k, 53, payload if payload is not None else _text(name) + MARKER + bytes(6)
            )
        else:
            row = source[1]["id"]
        check(len(values) == len(target["bindings"]), "任务存在匿名槽，无法确认顺序")
        if index is None:
            index = len(values)
        check(type(index) is int and 0 <= index <= len(values), "index 应为从 0 开始的插入位置")
        values.insert(index, row)
        target["bindings"].insert(index, dict(id=row, program=name))
        target["programs"].insert(index, name)
        raw = _list(raw, pos, values)
        if interval is not None:
            check(
                target["name"] == "Timer Interrupt" and type(interval) is int and 1 <= interval <= 32767,
                "interval_ms 只用于定时中断，范围 1..32767，须核对机型",
            )
            i = string(raw, 4)[1]
            target["interval"] = f"T#{interval}ms"
            raw = raw[:i] + _text(target["interval"]) + raw[string(raw, i)[1] :]
        self.ref("bind", target["name"], program=name, index=index, interval=target["interval"])
        self.build._content(k, raw)

    def binding(self, name):
        matches = [
            (task, b)
            for task in self.tasks
            for b in task["bindings"]
            if b["program"].casefold() == name.casefold()
        ]
        check(len(matches) <= 1, "程序存在多条任务绑定")
        return matches[0] if matches else None

    def schedule(self):
        item = self.item
        obj = self.p.find(item["name"])
        check(obj["kind"] == "PRG" and not obj["library"], "仅可调度工程自己的程序")
        item["name"] = obj["name"]
        source = self.binding(item["name"])
        if item["op"] == "unbind":
            check(source, "程序未绑定")
            return self._bindings(source)
        matches = [t for t in self.tasks if t["name"].casefold() == item["task"].casefold()]
        if not matches and item["op"] == "create_task":
            matches = [self._create_slot(item["task"])]
        check(len(matches) == 1, "请使用工程现有的预置任务。自定义循环任务会触发 C4001")
        if self.p.config.fp0h:
            check(matches[0]["name"] in fp0h.TASKS, "此 FP0H 任务槽不可用")
        if self.p.plc.startswith("FP-XH 32k"):
            check(
                matches[0]["name"] in XH_TASKS,
                "该 FP-XH 机型不开放此任务槽",
            )
        task = matches[0]
        if item["op"] == "create_task":
            check(not task["bindings"], "此任务已启用，请使用 move_program")
        if item["op"] == "move_program":
            check(source, "程序未绑定，可用 create_task 启用预置任务或用新增接口绑定")
        self._bindings(source, task, item.get("index"), item.get("interval_ms"))

    def _body(self, obj, e, word, new):
        k = e["id"]
        text = self.p.sources[k]
        changes = []
        own = k == obj["id"]
        for st, a, b, where in _locations(e, text):
            code = text[a:b]
            mask = (
                clean(code, True)
                if st
                else re.sub(r"B\(B_COMMENT,[^\r\n]*", lambda m: " " * len(m[0]), code)
            )
            for m in word.finditer(mask):
                prior = mask[: m.start()].rstrip()
                tail = mask[m.end() :].lstrip()
                if st:
                    if prior.endswith((".", "#", "%")) or (
                        prior.endswith(("(", ",")) and tail.startswith((":=", "=>"))
                    ):
                        continue
                    known = (obj["kind"] == "FUN" and (own or tail.startswith("("))) or (
                        obj["kind"] == "PRG" and tail.startswith(("(", "."))
                    )
                else:
                    known = prior.endswith(("B(B_FB,", "B(B_F,")) and tail.startswith(("!", ","))
                if not new and own:
                    continue
                self.ref(
                    "source",
                    e["name"],
                    block=not new or not known or not e["editable"],
                    line=text.count("\n", 0, a + m.start()) + 1,
                    **where,
                )
                changes.append((a + m.start(), a + m.end()))
        if changes and not self.blockers:
            for i, j in reversed(changes):
                text = text[:i] + new + text[j:]
            self.sources[k] = text
            body = e["body_id"]
            raw = (
                _text(text) + self.p.content(body)[-1:]
                if e["language"] == "ST"
                else text.encode("utf-16le") + self.p.ladder_suffixes.get(k, b"")
            )
            self.build._content(body, raw)

    def object(self):
        p = self.p
        obj = p.find(self.item["name"])
        n = obj["name"]
        key = obj["id"]
        check(
            not obj["library"] and obj["kind"] in ("PRG", "FB", "FUN", "DUT"),
            "只支持工程自己的 PRG / FB / FUN / DUT",
        )
        new = self.item.get("new_name")
        word = _word(n)
        check(
            sum(word.fullmatch(e["name"]) is not None for e in p.entries.values()) == 1,
            "同名对象无法判定归属",
        )
        used = {x["name"].casefold() for e in p.entries.values() for x in e["variables"]}
        check(n.casefold() not in used, "对象与变量同名，无法可靠区分作用域")
        if new is not None:
            target = _name(new)
            check(
                new != n
                and target not in used
                and all(e["name"].casefold() != target for k, e in p.entries.items() if k != key),
                "新名称重复或与变量冲突",
            )
        for k, e in p.entries.items():
            if k == key and not new:
                continue
            for i, v in enumerate(e["variables"]):
                if word.search(clean(v["initial"], True)):
                    self.ref("initializer", e["name"], block=True, variable=v["name"])
                if not word.search(v["type"]):
                    continue
                self.ref("type", e["name"], block=not new or bool(e["library"]), variable=v["name"])
                if not self.blockers:
                    typ = word.sub(new, v["type"])
                    rec = p.decls[v["id"]]
                    self.build.db.replace_variable(rec, _change_type(rec, v["type"], typ))
                    self.entries[k]["variables"][i]["type"] = typ
            if word.search(e.get("return_type", "")):
                self.ref("return_type", e["name"], block=not new or bool(e["library"]))
                if not self.blockers:
                    raw = p.content(k)
                    typ = word.sub(new, e["return_type"])
                    self.build._content(k, raw[:108] + _text(typ) + raw[string(raw, 108)[1] :])
                    self.entries[k]["return_type"] = typ
            if k in p.sources:
                self._body(obj, e, word, new)
        if self.blockers:
            return
        if obj["kind"] == "PRG" and (source := self.binding(n)):
            task, b = source
            if new:
                rec = p.decls[b["id"]]
                raw = rec.unpack(18)
                self.build.db.replace_variable(rec, _text(new) + raw[string(raw)[1] :])
                task["programs"][task["bindings"].index(b)] = b["program"] = new
                self.ref("task", task["name"], program=n)
            else:
                self._bindings(source)
        if new:
            self.build.db.replace_object(self.objects[key], new)
            self.entries[key]["name"] = new
        else:
            children = {obj[k] for k in ("header_id", "body_id") if k in obj}
            check(
                children == {k for k, (_, owner, _) in p.objects.items() if owner == key},
                "存在额外子对象",
            )
            self.drop_rows(p.objects[key][1], 0, {key})
            check(
                {i for i, r in p.decls.items() if uint(r.data, 4) in children | {key}}
                == {v["id"] for v in obj["variables"]},
                "存在未解析的关联声明",
            )
            for v in obj["variables"]:
                self.build.db.retire(4, p.decls[v["id"]])
            for idx in sorted(children | {key}):
                self.build.db.retire(2, self.objects[idx])
                self.build.db.retire(6, p.contents[idx])
            self.entries.pop(key)
            self.sources.pop(key, None)

    def run(self):
        op = self.item["op"]
        if op == "delete_variable":
            self.delete_variable()
        elif op in ("delete_object", "rename_object"):
            self.object()
        else:
            self.schedule()
        if self.blockers:
            return None
        q = Project(self.build.db.finish())
        check(
            q.entries == self.entries
            and q.sources == self.sources
            and q.task_details == self.tasks
            and q.libraries == self.p.libraries
            and q.address_comments == self.p.address_comments
            and _config(q) == _config(self.p),
            "重构后声明、任务、代码或系统配置与计划不符",
        )
        check(q.sha256 != self.p.sha256, "没有变化")
        return q


def plan(p, libraries, changes):
    check(isinstance(p, Project) and not p.inspection, "请先打开可编辑的原生 .pro")
    check(isinstance(changes, list) and 1 <= len(changes) <= 50, "每批需 1..50 项，依次执行")
    report = dict(
        operation="pro7_refactor",
        source_sha256=p.sha256,
        libraries=libraries,
        changes=changes,
        impacts=[],
        blockers=[],
        requires_full_compile=True,
        compiled_by_mcp=False,
    )
    fields = {
        "delete_variable": {"owner"},
        "rename_object": {"new_name"},
        "delete_object": set(),
        "unbind": set(),
        "move_program": {"task"},
        "create_task": {"task"},
    }
    for i, item in enumerate(changes):
        check(
            isinstance(item, dict) and isinstance(item.get("op"), str) and item["op"] in fields,
            "未知重构操作",
        )
        req = fields[item["op"]] | {"op", "name"}
        opt = {"index", "interval_ms"} if "task" in req else set()
        check(
            req <= item.keys() <= req | opt
            and all(isinstance(item[k], str) and 0 < len(item[k]) <= 128 for k in req)
            and all(type(item[k]) is int for k in opt & item.keys()),
            "重构字段不匹配",
        )
        edit = _Edit(p, item.copy())
        p = edit.run()
        report["impacts"].append(dict(index=i, references=edit.refs))
        if p is None:
            report["blockers"] = edit.blockers
            report["blocked_at"] = i
            break
    report.update(can_save=p is not None, sha256=p.sha256 if p else None)
    return report | {"plan_sha256": hash_json(report)}, p
