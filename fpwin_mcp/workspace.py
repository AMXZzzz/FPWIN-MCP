"""One copy-only offline workspace per stdio connection."""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path, PureWindowsPath
from threading import RLock

from .analysis import (
    assert_valid_location,
    check_changed_addresses,
    declaration,
    hash_json,
    inventory,
    validate,
)
from .asc import EXTENSIONS, AscProject
from .compile_report import summarize
from .configuration import (
    changed_keys,
    config_delta,
    only_type_time_changed,
    require_config,
    retention_changes,
)
from .gr7 import LIMIT as GR7_LIMIT
from .gr7 import Gr7File, native_comparison
from .pmx_usage import runtime_impact
from .project import (
    LADDERS,
    MAX_DATA,
    PRO775,
    TITLE,
    VERSION,
    ProjectIndex,
    body_span,
    check,
    digest,
    network_title,
    network_type,
    networks,
    st_code,
)
from .sfc_edit import read_project
from .sul import SulLibrary
from .sul_install import plan_install, target_path

MAX_FILE = 128 * 1024 * 1024
PROJECTS = EXTENSIONS | {".fpx", ".sul"}
DEVICE = re.compile(r"(?i)^(CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³])(?:\..*)?$")


def sha(text):
    return digest(text.encode("utf-8"))


def eol(text, reference):
    newline = "\n" if "\n" in reference and "\r\n" not in reference else "\r\n"
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)


def describe(item):
    return {k: v for k, v in item.items() if k != "variables"} | {
        "variable_count": len(item["variables"])
    }


def compare(left, right, kind="", shared_only=False):
    def mapping(project):
        result = {}
        for item in project.entries.values():
            if kind and item["kind"] != kind.upper():
                continue
            # A packaged library has no .sul path. Match by kind/name when unambiguous.
            key = (item["kind"], item["name"].casefold())
            check(key not in result, "对象重名，无法自动配对 " + item["name"])
            result[key] = item
        return result

    a, b = mapping(left), mapping(right)
    keys = a.keys() & b.keys() if shared_only else a.keys() | b.keys()
    changes = []
    for key in sorted(keys):
        x, y = a.get(key), b.get(key)
        label = {field: (x or y)[field] for field in ("kind", "name", "library")}
        if not x or not y:
            changes.append(label | {"only_in": "current" if x else "other"})
            continue
        different = []
        if left.sources.get(x["id"]) != right.sources.get(y["id"]):
            different.append("source")
        if getattr(left, "charts", {}).get(x["id"]) != getattr(right, "charts", {}).get(y["id"]):
            different.append("sfc")
        if declaration(x) != declaration(y):
            different.append("declarations")
        if x.get("type_definition") != y.get("type_definition"):
            different.append("type_definition")
        different.extend(k for k in ("language", "return_type") if x.get(k) != y.get(k))
        if x["library"] != y["library"] and left.format == right.format == "pro":
            different.append("library")
        if different:
            changes.append(label | {"different": different})
    return dict(
        objects_compared=len(keys),
        shared=len(a.keys() & b.keys()),
        differences=changes,
        identical=len(keys) - len(changes),
        same_tasks=left.tasks == right.tasks if left.tasks and right.tasks else None,
        same_plc=left.plc == right.plc if left.plc and right.plc else None,
        same_address_comments=left.address_comments == right.address_comments
        if left.format == right.format == "pro"
        else None,
        same_configuration=left.config.sha256 == right.config.sha256
        if left.format == right.format == "pro"
        else None,
        other_sha256=right.sha256,
    )


def read_file(path, limit=MAX_FILE):
    check(
        path.is_file() and 0 < path.stat().st_size <= limit, "文件为空、缺失或超过大小限制 " + path.name
    )
    with path.open("rb") as f:
        data = f.read(limit + 1)
    check(0 < len(data) <= limit, "文件大小已变化")
    return data


def parse(data, suffix):
    if suffix == ".sul":
        return SulLibrary(data)
    if suffix == ".pro":
        return read_project(data)
    return AscProject(data, suffix)


def diff_slice(text, offset, limit):
    check(100 <= limit <= 50000 and 0 <= offset <= len(text), "limit 范围为 100..50000，offset 不得越界")
    end = offset + limit
    return dict(
        diff=text[offset:end],
        offset=offset,
        total_chars=len(text),
        truncated=end < len(text),
        next_offset=end if end < len(text) else None,
    )


def snapshot(project):
    if isinstance(project, Gr7File):
        return project.header
    objects = inventory(project, project.sources)
    if isinstance(project, SulLibrary):
        for obj in objects:
            obj["definition_sha256"] = project.entries[obj["id"]]["definition_sha256"]
    return {
        **({"sul": project.info()} if isinstance(project, SulLibrary) else {}),
        "configuration": project.config.stamp if project.format == "pro" else None,
        "type_record": project.config.type_record if project.format == "pro" else None,
        "pmx": project.config.pmx.snapshot() if project.format == "pro" and project.config.pmx else None,
        "objects": objects,
        "address_comments_sha256": sha(json.dumps(project.address_comments, sort_keys=True))
        if project.format == "pro"
        else None,
        "tasks": project.tasks,
        "plc": project.plc,
        "version": project.version,
    }


def diff(old, new, label):
    lines = difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True), "a/" + label, "b/" + label, n=2
    )
    # Do not join a removed line to the following addition when a body has no final newline.
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines
    )


class Workspace:
    def __init__(self, roots, output=None, read_only=False, fpx_profile=None):
        from .fpx_profile import load_profile

        self.fpx_provider = load_profile(fpx_profile) if fpx_profile else None
        self.roots = [Path(r).resolve(strict=True) for r in roots]
        check(self.roots and all(p.is_dir() for p in self.roots), "请指定工程根目录")
        self.read_only = read_only
        check(read_only or output is not None, "写入副本需要 --output")
        self.output = Path(output).resolve() if output else None
        self.lock = RLock()
        self._reset()

    def _reset(self):
        self.original = self.project = self.path = None
        self.migration_source = None
        self.changes = {}
        self.locations = {}
        self.settings = {}
        self.libs = {}

    @property
    def opened(self):
        check(self.project is not None, "请先 open_project")
        return self.project

    @property
    def current(self):
        project = self.opened
        check(not isinstance(project, Gr7File), GR7_LIMIT)
        return project

    @property
    def dirty(self):
        return bool(self.changes or self.locations or self.settings or self.migration_source)

    @property
    def baseline(self):
        return self.migration_source[1] if self.migration_source else self.original

    @property
    def folders(self):
        return [*self.roots, *([self.output] if self.output else [])]

    def _resolve(self, filename, *, csv=False):
        fn = str(filename)
        p = Path(fn)
        win = PureWindowsPath(fn)
        check(
            fn
            and not fn.startswith(("\\\\", "//"))
            and "\0" not in fn
            and not any(
                ":" in s or DEVICE.fullmatch(s) or s.endswith((" ", ".")) and s != ".."
                for s in win.parts
                if s != win.anchor
            )
            and not (win.drive and not win.root)
            and (p.suffix.lower() == ".csv" if csv else p.suffix.lower() in PROJECTS),
            "仅接受本地变量 .csv 文件" if csv else "仅接受本地 .pro / .sul / .asc / .zip / .fpx 文件",
        )
        if not p.is_absolute():
            p = self.roots[0] / p
        path = p.resolve()
        check(
            path.suffix.lower() == p.suffix.lower()
            and any(path.is_relative_to(r) for r in self.folders)
            and not any(s.startswith(".staging-") for s in path.parts),
            "工程路径不在配置目录中",
        )
        return path

    def paths(self):
        results = set()
        for root in self.folders:
            for current, dirs, files in os.walk(root, followlinks=False):
                dirs[:] = sorted(
                    d
                    for d in dirs
                    if not d.startswith((".git", ".venv", ".staging-", "__pycache__"))
                    and (Path(current) / d).resolve() == Path(current) / d
                )
                for filename in sorted(files):
                    file = Path(current) / filename
                    if file.suffix.lower() in PROJECTS and not file.is_symlink():
                        results.add(str(file))
        return sorted(results)

    @staticmethod
    def _library(path, relative):
        part = PureWindowsPath(relative)
        check(
            not part.anchor
            and len(part.parts) == 2
            and part.parts[0].casefold() == "lib"
            and part.suffix.lower() == ".sul"
            and ":" not in relative
            and not DEVICE.fullmatch(part.name),
            "仅支持项目目录内的 lib/*.sul 相对引用",
        )
        local = path.parent.joinpath(*part.parts)
        check(local.resolve() == local and local.is_file(), f"配套库缺失或为链接 {relative}")
        return local

    def _libraries(self, project, path):
        result = {}
        for ref in project.libraries.values():
            try:
                result[ref] = digest(read_file(self._library(path, ref)))
            except (OSError, ValueError):
                result[ref] = None
        return result

    def read(self, filename, *, gr7=False):
        path = self._resolve(filename)
        check((path.suffix.lower() == ".fpx") == gr7, "需要 GR7 .fpx 文件" if gr7 else GR7_LIMIT)
        try:
            if gr7:
                return Gr7File(read_file(path), self.fpx_provider)
            return parse(read_file(path), path.suffix.lower())
        except PermissionError as exc:
            raise ValueError("工程被占用或不可读，请使用关闭的工程副本") from exc

    def load(self, filename):
        check(not self.dirty, "存在未保存修改，请先 save_project 或 discard_changes")
        path = self._resolve(filename)
        gr7 = path.suffix.lower() == ".fpx"
        project = self.read(path, gr7=gr7)
        libs = {} if gr7 else self._libraries(project, path)
        self.original = self.project = project
        self.path, self.libs = path, libs
        return self.status()

    def pro_bytes(self, filename):
        if filename:
            path = self._resolve(filename)
            check(path.suffix.lower() == ".pro", "底层容器报告仅适用于 .pro")
            return read_file(path)
        check(self.current.format == "pro", "底层容器报告仅适用于 .pro")
        return self.current.binary

    def container_report(self, filename, offset=0, limit=100, *, strings=False, query=""):
        from .container_report import report

        data = self.pro_bytes(filename)
        return report(data, offset, limit, strings=strings, query=query) | dict(
            format="pro",
            view="container_strings" if strings else "container",
            source="disk" if filename else "snapshot",
        )

    def inspection(self, filename=""):
        """A path inspects saved bytes without replacing the current snapshot or its draft."""
        if not filename:
            return self.current
        path = self._resolve(filename)
        if path.suffix.lower() == ".pro":
            from .structure import StructureProject

            return StructureProject(read_file(path))
        if path.suffix.lower() in (".asc", ".zip"):
            return AscProject(read_file(path), path.suffix.lower(), inspection=True)
        return self.read(path)

    def close(self):
        check(not self.dirty, "存在未保存修改，请先保存或撤销")
        self._reset()
        return self.status()

    def discard(self):
        if isinstance(self.project, SulLibrary) and self.path is None:
            self._reset()
            return self.status()
        if self.migration_source:
            self.path, self.original, self.libs = self.migration_source
            self.migration_source = None
        self.changes.clear()
        self.locations.clear()
        self.settings.clear()
        self.project = self.original
        return self.status()

    def status(self):
        info = dict(
            mode="read-only" if self.read_only else "offline-copy",
            roots=list(map(str, self.roots)),
            output=str(self.output) if self.output else None,
        )
        if self.project is None:
            return info | {"project": None}
        if isinstance(self.project, Gr7File):
            details = self.project.public()
            return (
                info
                | details
                | dict(
                    project=str(self.path),
                    dirty=list(self.changes),
                    editable=details["editable"] and not self.read_only,
                )
            )
        p = self.current
        if isinstance(p, SulLibrary):
            return (
                info
                | p.info()
                | dict(
                    format=p.format,
                    version=p.version,
                    project=str(self.path) if self.path else None,
                    sha256=self.original.sha256 if self.path else None,
                    staged_sha256=p.sha256,
                    new_library=self.path is None,
                    dirty=list(self.changes),
                    editable=not self.read_only,
                    tasks={},
                    libraries={},
                    plc=None,
                    networks=sum(i.get("networks", 0) for i in p.entries.values()),
                )
            )
        if getattr(p, "configuration_only", False):
            return info | dict(
                project=str(self.path),
                format=p.format,
                version=p.version,
                plc=p.plc,
                sha256=p.sha256,
                staged_sha256=p.sha256,
                configuration_only=True,
                inspection_only=True,
                editable=False,
                has_program_source=False,
                configuration=p.export_metadata,
                dirty=[],
                tasks=p.tasks,
                declared_tasks=len(p.exported_tasks),
                libraries={},
                counts=dict(Counter(e["kind"] for e in p.entries.values())),
                networks=0,
            )
        edited = list(dict.fromkeys([*self.changes, *(p.addresses[r][-1] for r in self.locations)]))
        return info | dict(
            project=str(self.path),
            format=p.format,
            version=p.version,
            plc=p.plc,
            cached_steps=p.cached_steps() if p.format == "pro" else None,
            sha256=self.original.sha256,
            staged_sha256=p.sha256,
            tasks=p.tasks,
            libraries=self.libs,
            user_libraries=p.user_libraries if p.format == "pro" else [],
            counts=dict(Counter(v["kind"] for v in p.entries.values())),
            networks=sum(v.get("networks", 0) for v in p.entries.values()),
            config_sha256=p.config.sha256 if p.format == "pro" else None,
            dirty=[p.entries[k]["name"] for k in edited]
            + sorted(self.settings)
            + (["plc_template"] if self.migration_source else []),
            migration=self.migration_info(),
            **(
                dict(
                    headerless=True,
                    inspection_only=True,
                    editable=False,
                    version_source="unknown",
                    latin1_fallback=p.legacy_encodings,
                )
                if getattr(p, "headerless", False)
                else {}
            ),
        )

    def source(self, name):
        item = self.current.find(name)
        key = item["id"]
        check(key in self.current.sources, "该对象没有程序本体")
        return item, self.current.sources[key]

    def network(self, name, number):
        item, src = self.source(name)
        check(item["language"] in LADDERS, "请选择 LD、FBD 或 LD_GR 程序")
        found = networks(src)
        check(1 <= number <= len(found), f"网络编号范围为 1..{len(found)}")
        return item, src, found[number - 1]

    def _writable(self):
        check(not self.read_only, "本会话只读")

    def migration_info(self):
        if not self.migration_source:
            return None
        return dict(
            application_sha256=self.baseline.sha256,
            template_sha256=self.original.sha256,
            from_plc=self.baseline.plc,
            to_plc=self.original.plc,
        )

    def model_plan(self, target_model=""):
        from .model_change import plan

        check(not self.dirty, "请先保存或撤销草稿")
        p = self.current
        self._unchanged()
        return plan(p, self.libs, target_model)

    def save_model(self, name, plan_sha256, target_model):
        self._writable()
        check(target_model, "请明确选择目标机型")
        report, candidate = self.model_plan(target_model)
        check(report["can_save"], "不支持该转换，请检查迁移预检中的 blockers")
        check(plan_sha256 == report["plan_sha256"], "转换计划有变化，请重新 inspect_plc_migration")
        return self._publish(name, candidate, report)

    def migration_plan(self, target_path, dst):
        src = self.current
        a, b = require_config(src), require_config(dst)
        target_libs = self._libraries(dst, self._resolve(target_path))
        blockers = []
        transfers = {}
        if self.dirty:
            blockers.append("先保存或撤销当前草稿")
        if a.plc == b.plc:
            blockers.append("目标机型与源机型相同")
        if not a.profile or not b.profile or a.problems or b.problems or not a.rows or not b.rows:
            blockers.append("机型或配置记录不受支持")
        if self.libs != target_libs or not all(self.libs.values()):
            blockers.append("配套库引用或文件摘要不一致，或库不可用")
        if src.tasks != dst.tasks:
            blockers.append("任务程序或执行顺序不同")

        def index(p):
            return {(i["kind"], i["name"]): i for i in p.entries.values()}

        x, y = index(src), index(dst)
        if x.keys() != y.keys() or len(x) != len(src.entries) or len(y) != len(dst.entries):
            blockers.append("工程对象集合不一致或存在重名")
        else:
            for label, left in x.items():
                right = y[label]
                if declaration(left) != declaration(right) or any(
                    left.get(k) != right.get(k)
                    for k in ("library", "language", "return_type", "networks")
                ):
                    blockers.append("声明、语言、网络数或库归属不同 " + left["name"])
                elif src.sources.get(left["id"]) != dst.sources.get(right["id"]):
                    if not left["editable"] or not right["editable"]:
                        blockers.append("包含不同的库本体 " + left["name"])
                    else:
                        transfers[right["id"]] = src.sources[left["id"]]
        if not blockers:
            try:
                data = dst.render(transfers)
                dst.verify(data, transfers)
            except ValueError as exc:
                blockers.append(str(exc))
        token = hash_json([src.sha256, self.libs, dst.sha256, target_libs])
        return (
            dict(
                blockers=blockers,
                template_compatible=not blockers,
                migration_sha256=token if not blockers else None,
                program_bodies=[dst.entries[k]["name"] for k in transfers],
            ),
            transfers,
            target_libs,
        )

    def stage_migration(self, target_path, expected_sha256):
        self._writable()
        path = self._resolve(target_path)
        dst = self.read(path)
        plan, transfers, libs = self.migration_plan(path, dst)
        check(not plan["blockers"], "无法使用该模板 " + "、".join(plan["blockers"][:3]))
        check(
            plan["migration_sha256"] == expected_sha256, "工程或模板已变化，请重新 inspect_plc_migration"
        )
        self._unchanged()
        # Build against the complete target project. Never patch either native type identifier.
        candidate = parse(dst.render(transfers), ".pro")
        check(candidate.config.sha256 == dst.config.sha256, "模板配置发生变化")
        self.migration_source = (self.path, self.original, self.libs)
        self.path, self.original, self.project, self.libs = path, dst, candidate, libs
        self.changes = transfers
        return self.status() | dict(saved=False)

    def _apply(self, changes, locations, settings=None):
        # Reparse before committing any session state. A failed edit leaves the previous draft intact.
        if settings is None:
            settings = self.settings
        args = {"settings": settings} if settings else {}
        data = self.original.render(changes, locations, **args)
        self.original.verify(data, changes, locations, **args)
        project = parse(data, self.path.suffix.lower())
        if locations:
            check_changed_addresses(project, locations, "修改的地址与已有变量重叠")
        self.project, self.changes, self.locations, self.settings = project, changes, locations, settings

    def set_settings(self, scope, changes, expected_sha256):
        self._writable()
        cfg = require_config(self.current)
        check(cfg.sha256 == expected_sha256, "配置摘要已变化，请重新读取")
        check(scope in ("connection", "system", "task", "pmx") and changes, "配置类型错误或未指定修改")
        staged = self.settings.copy()
        for ident, value in changes.items():
            key = f"{scope}:{ident}"
            cfg.validate(key, value)
            if self.original.config.field(key)["value"] == value:
                staged.pop(key, None)
            else:
                staged[key] = value
        # These edits leave the program text intact. Analyze before committing the new draft.
        impact = runtime_impact(self.current, staged) if scope == "pmx" else None
        self._apply(self.changes, self.locations, staged)
        current = self.current.config
        result = dict(saved=False, config_sha256=current.sha256, staged=sorted(staged))
        if scope == "pmx":
            result["pmx_runtime"] = impact
        if scope == "system":
            result["retention_impact"] = retention_changes(self.baseline, self.current)
        if scope == "connection":
            result["automatic_settings"] = [
                k for k in current.host if "Auto" in k and current.host[k][1] == "1"
            ]
        return result

    def _stage(self, item, text):
        self._writable()
        check(not getattr(self.current, "headerless", False), "无文件头 ASC 只读，不能修改")
        from .gr7_ladder import allows_device_edit

        check(
            item["editable"] or allows_device_edit(self.current, item),
            "外部库只读，不能通过修改工程缓存来修改 .sul",
        )
        check(
            text.strip() and "\0" not in text and len(text.encode("utf-16le")) < MAX_DATA,
            "正文为空、越界或含空字符",
        )
        key = item["id"]
        if isinstance(self.current, SulLibrary):
            self._unchanged()
            if self.current.sources[key] != text:
                self._stage_sul(self.current.with_source(key, text))
            return dict(
                name=item["name"],
                sha256=sha(text),
                dirty=item["name"] in self.changes,
                staged_sha256=self.current.sha256,
                saved=False,
            )
        changes = self.changes.copy()
        if text == self.original.sources[key]:
            changes.pop(key, None)
        else:
            changes[key] = text
        self._apply(changes, self.locations)
        return dict(name=item["name"], sha256=sha(text), dirty=key in changes, saved=False)

    def set_st(self, name, code, expected_sha256):
        item, current = self.source(name)
        check(item["language"] == "ST", "LD 请按网络修改")
        check(sha(current) == expected_sha256, "ST 摘要已变化，请重新读取")
        text = eol(code, current)
        if self.current.format != "pro" and not text.endswith("\n"):
            text += eol("\n", current)
        return self._stage(item, text)

    def set_ld_gr_device(self, name, number, row, column, address, expected_sha256):
        from .gr7_ladder import replace_device

        return self._edit_ld_gr(name, number, expected_sha256, replace_device, row, column, address)

    def set_ld_gr_rung(self, name, number, contacts, coil, expected_sha256):
        from .gr7_ladder import replace_series

        return self._edit_ld_gr(name, number, expected_sha256, replace_series, contacts, coil)

    def set_ld_gr_parallel(self, name, number, stages, outputs, expected_sha256):
        from .ld_gr_redraw import replace

        return self._edit_ld_gr(name, number, expected_sha256, replace, stages, outputs)

    def _edit_ld_gr(self, name, number, expected_sha256, edit, *args):
        from .gr7_ladder import allows_device_edit

        item, source, net = self.network(name, number)
        check(allows_device_edit(self.current, item), "请选择原生 .pro 中的 LD_GR 用户程序")
        check(sha(net[0]) == expected_sha256, "网络摘要已变化，请重新读取")
        value = edit(net[0], *args)
        result = self._stage(item, source[: net.start()] + value + source[net.end() :])
        return result | dict(network=number, network_sha256=sha(value), requires_full_compile=True)

    def set_network(self, name, number, content, expected_sha256):
        item, src, old = self.network(name, number)
        check(item["language"] in ("LD", "FBD"), "GR/GR7 导入的 LD_GR 梯形图仅供查阅")
        check(sha(old[0]) == expected_sha256, "网络摘要已变化，请重新读取")
        value = eol(content, old[0]).rstrip("\r\n")
        if network_type(old[0]) == "ST":
            begin, end = body_span(old[0])
            code = st_code(value)
            check(
                value == old[0][:begin] + code + old[0][end:],
                "内嵌 ST 只能修改正文，请使用 set_st_network",
            )
            return self.set_st_network(name, number, code, expected_sha256)
        blocks = networks(value)
        markers = re.findall(r"(?m)^[ \t]*((?:END_)?NETWORK_BODY)[ \t]*\r?$", value)
        check(
            len(blocks) == 1
            and blocks[0][0] == value
            and markers == ["NETWORK_BODY", "END_NETWORK_BODY"]
            and network_type(value) == item["language"]
            and not re.search(
                r"(?m)^\s*(?:END_)?(?:BODY|WORKSPACE|PROGRAM|FUNCTION_BLOCK|FUNCTION)\b", value
            )
            and len(TITLE.findall(value)) == 1,
            "只接受一个同类型的完整图形网络",
        )
        result = self._stage(item, src[: old.start()] + value + src[old.end() :])
        return result | {"network": number, "network_sha256": sha(value), "title": network_title(value)}

    def _network_code(self, code, src):
        from .asc import clean

        check(self.current.version == PRO775, "内嵌 ST 需使用 7.7.5.0 工程")
        check(
            code.strip() and "\0" not in code and len(code.encode("utf-16le")) < MAX_DATA,
            "ST 正文为空、过大或包含空字符",
        )
        check(
            not re.search(
                r"(?im)^[ \t]*(?:END_)?(?:BODY|WORKSPACE|PROGRAM|FUNCTION_BLOCK|FUNCTION|NET_WORK|NETWORK_\w+)\b",
                code,
            ),
            "ST 正文不能含工程或网络分隔行",
        )
        clean(code, True)
        return eol(code if code.endswith(("\n", "\r")) else code + "\n", src)

    def set_st_network(self, name, number, code, expected_sha256):
        item, src, old = self.network(name, number)
        check(network_type(old[0]) == "ST", "该网络不是 ST 网络")
        check(sha(old[0]) == expected_sha256, "网络摘要已变化，请重新读取")
        body = self._network_code(code, old[0])
        start, end = body_span(old[0])
        new = old[0][:start] + body + old[0][end:]
        result = self._stage(item, src[: old.start()] + new + src[old.end() :])
        return result | dict(network=number, network_sha256=sha(new), title=network_title(new))

    def insert_st_network(self, name, after_network, code, expected_sha256, title=""):
        item, src = self.source(name)
        check(item["language"] in ("LD", "FBD"), "请选择 LD 或 FBD 程序")
        check(sha(src) == expected_sha256, "本体摘要已变化，请重新读取")
        check(
            len(title) <= 200 and not re.search(r"[\x00-\x1f;]|\(\*|\*\)", title),
            "网络标题含分隔符或过长",
        )
        nets = networks(src)
        check(nets and 0 <= after_network <= len(nets), "插入位置超出已有网络范围")
        body = self._network_code(code, src)
        new = eol(
            "    NET_WORK\n        NETWORK_TYPE := NWTYPEST ;\n"
            "        NETWORK_LABEL :=  ;\n"
            f"        NETWORK_TITLE := {title} ;\n"
            "        NETWORK_BODY\n" + body + "        END_NETWORK_BODY\n    END_NET_WORK",
            src,
        )
        nl = eol("\n", src)
        if after_network:
            at = nets[after_network - 1].end()
            output = src[:at] + nl + new + src[at:]
        else:
            at = nets[0].start()
            output = src[:at] + new + nl + src[at:]
        result = self._stage(item, output)
        return result | dict(network=after_network + 1, network_sha256=sha(new), title=title)

    def set_address(self, name, variable, new_address, expected_address):
        self._writable()
        check(not getattr(self.current, "headerless", False), "无文件头 ASC 只读，不能修改")
        item = self.current.find(name)
        check(
            self.current.format in {"asc", "zip"} and item["kind"] == "GVL",
            "仅允许修改 ASC 或 ZIP 中已有 GVL 的固定地址",
        )
        rows = [v for v in item["variables"] if v["name"].casefold() == variable.casefold()]
        check(len(rows) == 1 and rows[0]["id"] in self.current.addresses, "未找到唯一的固定地址变量")
        row = rows[0]
        check(row["address"] == expected_address, "变量地址已变化，请重新读取")
        assert_valid_location(new_address)
        typ = row["type"].upper()
        family = (
            ("%IX", "%QX", "%MX")
            if typ == "BOOL"
            else ("%MD",)
            if typ in ("DINT", "UDINT", "DWORD", "REAL")
            else ("%MW",)
        )
        check(new_address.startswith(family), "地址类型与变量类型不匹配")
        locations = self.locations.copy()
        key = row["id"]
        before = next(v for v in self.original.entries[item["id"]]["variables"] if v["id"] == key)
        if new_address == before["address"]:
            locations.pop(key, None)
        else:
            locations[key] = new_address
        self._apply(self.changes, locations)
        return dict(name=name, variable=variable, address=new_address, saved=False)

    def _moved_rows(self):
        moves = []
        for key in sorted(self.settings):
            field = self.original.config.field(key)
            if field["scope"] != "system":
                continue
            row_id = field["row_id"]
            before = self.original.sysrows[row_id]
            after = self.current.sysrows[row_id]
            if before.offset != after.offset:
                moves.append(
                    dict(key=key, row_id=row_id, from_bytes=before.capacity, to_bytes=after.capacity)
                )
        return moves

    def check_sul_install(self, name, path, project_path=""):
        """Inspect an on-disk .pro without switching sessions or requiring an IDE/DLL."""
        if project_path:
            project = self._resolve(project_path)
            check(project.suffix.lower() == ".pro", "用户库安装前检查需要 .pro 工程")
        else:
            check(self.opened.format == "pro" and not self.dirty, "请打开已保存、无草稿的 .pro 工程")
            project = self._resolve(self.path)
        target = target_path(project, path)
        check(self._resolve(target) == Path(os.path.abspath(target)), "用户库路径包含链接")
        try:
            data = read_file(project)
        except PermissionError as exc:
            raise ValueError("工程被占用，无法核对库登记，停止安装") from exc
        if project_path:
            index = ProjectIndex(data)
        else:
            check(digest(data) == self.current.sha256, "源工程已变化，请重新 open_project 后检查用户库")
            index = self.current
        return plan_install(project, name, path, index.user_libraries) | dict(
            project_sha256=index.sha256
        )

    def sul(self):
        check(isinstance(self.opened, SulLibrary), "请先打开 .sul 用户库或新建用户库")
        return self.opened

    def create_sul(self, objects=None, format_code=101, version=VERSION):
        self._writable()
        check(not self.dirty, "存在未保存修改，请先保存或撤销")
        candidate = SulLibrary.create(format_code, objects, version)
        self._reset()
        self.original = candidate
        self._stage_sul(candidate)
        return self.status() | dict(saved=False)

    def _stage_sul(self, candidate):
        def index(p):
            return {v["name"]: v["definition_sha256"] for v in p.entries.values()}

        old = index(self.original) if self.path else {}
        new = index(candidate)
        # Native IDs are positional and shift when objects are inserted or removed.
        self.changes = {n: new.get(n) for n in old | new if old.get(n) != new.get(n)}
        self.project = candidate if self.changes else self.original

    def edit_sul(self, operation, name, expected_sha256, definition=""):
        self._writable()
        p = self.sul()
        check(p.sha256 == expected_sha256, "用户库摘要已变化，请读取最新 staged_sha256")
        self._unchanged()
        self._stage_sul(p.edit(operation, name, definition))
        return self.status() | dict(operation=operation, saved=False)

    def fpx(self):
        check(isinstance(self.opened, Gr7File), "请先打开原生 .fpx 工程")
        return self.opened.native()

    def inspect_fpx_batch(self, edits, spec=None, **kwargs):
        from .fpx_batch import inspect_batch

        if spec is not None:
            from .fpx_project import _prepare

            plan, native, _ = _prepare(spec)
            key = plan["plan_sha256"]
            source = dict(source="spec", source_plan_sha256=key)
        else:
            native = self.fpx()
            self._unchanged()
            key = self.opened.sha256
            source = dict(source="project", sha256=key)
        return inspect_batch(native, key, edits, **kwargs) | source

    def stage_fpx(self, expected_sha256, operation, **args):
        self._writable()
        check(self.opened.sha256 == expected_sha256, "FPX 工程摘要已变化，请获取当前 sha256")
        self._unchanged()
        native = self.fpx()
        if operation == "batch":
            from .fpx_batch import stage

            binary, prepared, change = stage(native, source_sha256=expected_sha256, **args)
        else:
            binary, prepared, change = native.edit(operation, **args)
        edited = Gr7File(binary, self.fpx_provider)
        check(edited.native().data == prepared.data, "FPX 回读与暂存的正文不一致")
        self.changes[f"{len(self.changes) + 1}.{operation}"] = change
        self.project = edited
        return dict(operation=operation, change=change, saved=False, sha256=edited.sha256)

    def preview(self, limit=12000, offset=0):
        if isinstance(self.opened, SulLibrary):
            p = self.sul()
            check(self.changes, "没有用户库暂存修改")
            source = self.original.sha256 if self.path else None
            before = self.original.text[self.original.start :] if self.path else ""
            text = diff(before, p.text[p.start :], "library.sul")
            return diff_slice(text, offset, limit) | dict(
                changed=list(self.changes),
                source_sha256=source,
                staged_sha256=p.sha256,
                diff_sha256=hash_json([source, p.sha256, sha(text)]),
            )
        if isinstance(self.opened, Gr7File):
            from .gr7_audit import audit

            check(self.changes, "没有 GR7 暂存修改")
            original, current = self.original.native(), self.fpx()
            delta = native_comparison(
                original.snapshot(),
                current.snapshot(),
                original.comment_digest(),
                current.comment_digest(),
            )
            text = json.dumps(self.changes, ensure_ascii=False, indent=2)
            return (
                diff_slice(text, offset, limit)
                | delta
                | dict(
                    changed=list(self.changes),
                    source_sha256=self.original.sha256,
                    staged_sha256=self.opened.sha256,
                    definition_audit=audit(current, limit=10),
                    diff_sha256=hash_json([self.original.sha256, self.opened.sha256, text]),
                )
            )
        current = self.current
        lines = []
        if self.migration_source:
            a, b = self.baseline.config, self.original.config
            lines.append(diff(a.plc + "\n", b.plc + "\n", "PLC type / Pro7 template"))
            lines.append("保留目标模板的硬件配置、编译选项及其他原生记录，以下程序差异相对模板。\n")
            for row in config_delta(a, b):
                lines.append(json.dumps(row, ensure_ascii=False) + "\n")
            lines.append("配置块变化 " + ", ".join(changed_keys(a.blocks, b.blocks)) + "\n")
        for k, new in sorted(self.changes.items()):
            label = f"{current.entries[k]['name']} (#{k})"
            lines.append(diff(self.original.sources[k], new, label))
        for row, loc in sorted(self.locations.items()):
            k = current.addresses[row][-1]
            obj = self.original.entries[k]
            v = next(v for v in obj["variables"] if v["id"] == row)
            lines.append(diff(v["address"] + "\n", loc + "\n", obj["name"] + "." + v["name"]))
        for key, value in sorted(self.settings.items()):
            before = self.original.config.field(key)
            label = f"{key} {before['group']} / {before['name']}"
            if before.get("unit"):
                label += f" ({before['unit']})"
            field = self.original.config.public(key) if before["scope"] != "pmx" else before
            if field.get("value_map"):
                label += f" ({field['decoded']} -> {field['value_map'][value]})"
            flags = current.config.field(key).get("flags")
            if before.get("flags") != flags:
                label += f" flags {before['flags']} -> {flags}"
            old, new = (json.dumps(v, ensure_ascii=False) + "\n" for v in [before["value"], value])
            lines.append(diff(old, new, label))
        text = "".join(lines)
        token = hash_json(
            [self.original.sha256, self.libs, current.sha256, sha(text), self.migration_info()]
        )
        return diff_slice(text, offset, limit) | dict(
            changed=self.status()["dirty"],
            pmx_runtime=runtime_impact(current, self.settings),
            moved_system_rows=self._moved_rows(),
            diff_sha256=token,
            source_sha256=self.original.sha256,
            staged_sha256=current.sha256,
            migration=self.migration_info(),
            retention_impact=retention_changes(self.baseline, current)
            if self.settings or self.migration_source
            else [],
        )

    def compare(self, other_path, kind="", shared_only=False):
        if isinstance(self.opened, Gr7File):
            check(not kind and not shared_only, "原生 FPX 比较不支持 kind 或 shared_only 筛选")
            return self.opened.compare(self.read(other_path, gr7=True))
        return compare(self.current, self.read(other_path), kind, shared_only)

    def _unchanged(self):
        if self.path is None and isinstance(self.project, SulLibrary):
            return
        if self.migration_source:
            self._check_files(*self.migration_source)
        self._check_files(self.path, self.original, self.libs)

    def _check_files(self, path, original, libs):
        check(
            self._resolve(path) == path and digest(read_file(path)) == original.sha256,
            "源文件已变化，请保留差异后重新打开",
        )
        for ref, expected in libs.items():
            check(
                expected and digest(read_file(self._library(path, ref))) == expected,
                f"库缺失或已变化 {ref}",
            )

    def compile_report(self, filename):
        p = self.current
        check(p.format == "pro" and not self.dirty, "请先打开已保存、无草稿的 .pro 工程")
        check(
            re.fullmatch(r"[\w -]{1,96}\.(?:txt|log)", filename, re.I)
            and not DEVICE.fullmatch(filename),
            "请指定工程同目录内的 .txt 或 .log 文件名",
        )
        path = self.path.with_name(filename)
        check(path.resolve() == path, "编译记录路径异常")
        self._check_files(self.path, p, {})
        check(path.is_file(), "未找到工程同目录的编译记录")
        before = path.stat().st_mtime_ns
        data = read_file(path, 4 * 1024 * 1024)
        check(before == path.stat().st_mtime_ns, "编译记录已变化，请重新读取")
        return summarize(data, p, before < self.path.stat().st_mtime_ns) | {"filename": filename}

    def review_copy(self, name, expected_sha256):
        self._writable()
        p = self.opened
        check(not getattr(p, "configuration_only", False), "纯配置 ASC 仅读取")
        check(not self.dirty, "有暂存修改，请先保存或撤销")
        check(expected_sha256 == p.sha256, "工程摘要不匹配，请重新 open_project")
        return self._publish(
            name,
            p,
            dict(
                operation="review_copy",
                changed=[],
                compiled_by_mcp=False,
                source_sha256=p.sha256,
                sha256=p.sha256,
                libraries=self.libs,
            ),
        )

    def create_gr7(self, name, plan_sha256, spec):
        from .fpx_project import plan

        self._writable()
        check(isinstance(plan_sha256, str) and plan_sha256, "请先 inspect_new_gr7_project")
        if "migrate_current" in spec:
            from .gr7_migration import plan as migrate

            report, project = migrate(self, spec, plan_sha256)
            return self._publish(name, project, report)
        report, project = plan(spec, provider=self.fpx_provider, plan_sha256=plan_sha256)
        fresh = Workspace(self.roots, self.output)
        fresh.fpx_provider = self.fpx_provider
        return fresh._publish(name, project, report)

    def create_pro7(self, name, plan_sha256, spec):
        from .new_project import plan

        self._writable()
        report, project = plan(spec)
        check(plan_sha256 == report["plan_sha256"], "新建计划有变化，请重新 inspect_new_pro7_project")
        # A fresh build has no source or sidecar libraries. Keep any open
        # engineering project and its staged changes in a separate session.
        fresh = Workspace(self.roots, self.output)
        return fresh._publish(name, project, report)

    def _csv_input(self, filename):
        path = self._resolve(filename, csv=True)
        data = read_file(path, 1024004)
        return data, dict(name=path.name, sha256=digest(data))

    def _csv_plan(self, plan, csv_path="", **items):
        from .asc import encoding

        project = self.current
        self._unchanged()
        if not csv_path:
            return plan(project, self.libs, **items)
        check(
            project.format == "pro" and not items.get("variables_csv"),
            "仅 .pro 支持 CSV 文件，路径和文本只能传一项",
        )
        data, source = self._csv_input(csv_path)
        bom, codec = encoding(data)
        try:
            items["variables_csv"] = data[len(bom) :].decode(codec)
        except UnicodeDecodeError:
            raise ValueError("请使用 UTF-8 或带 BOM 的 UTF-16 变量 CSV") from None
        check(items["variables_csv"], "CSV 文件为空")
        report, candidate = plan(project, self.libs, **items)
        report.pop("plan_sha256")
        report["csv_file"] = source
        return report | dict(plan_sha256=hash_json(report)), candidate

    def save_csv(self, name, owner, csv_sha256, **opts):
        from .variable_csv import export, file_bytes

        self._writable()
        check(not self.dirty and self.path is not None, "请先打开已保存、无草稿的工程")
        self._unchanged()
        report = export(self.current, owner, **opts)
        check(report["count"], "没有可保存的变量")
        check(report["csv_sha256"] == csv_sha256, "CSV 内容已变，请重新 export_variable_csv")
        data = file_bytes(report["csv_text"], report["format"] == "pro7.global")
        dest = self._new_folder(name)
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=self.output) as tmp:
            filename = name + ".csv"
            out = Path(tmp) / filename
            out.write_bytes(data)
            check(digest(read_file(out, 1024004)) == csv_sha256, "变量 CSV 磁盘回读不一致")
            self._unchanged()
            check(not dest.exists() and not dest.is_symlink(), "目标已存在")
            Path(tmp).rename(dest)
        return {k: v for k, v in report.items() if k not in ("csv_text", "file_base64")} | dict(
            path=str(dest / filename), verified=True, saved=True
        )

    def additions_plan(self, **items):
        from .additions import plan

        check(not self.dirty, "请先保存或撤销草稿，再新增原生对象")
        return self._csv_plan(plan, **items)

    def save_additions(self, name, plan_sha256, **items):
        self._writable()
        report, candidate = self.additions_plan(**items)
        check(plan_sha256 == report["plan_sha256"], "新增计划有变化，请重新 inspect_pro7_additions")
        return self._publish(name, candidate, report)

    def _donor(self, source_path):
        check(not self.dirty, "请先保存或撤销草稿，再从其他工程复制")
        self._unchanged()
        path = self._resolve(source_path)
        check(path != self.path, "请选择另一个工程或用户库")
        source = self.read(path)
        libs = self._libraries(source, path)
        self._check_files(path, source, libs)
        return path, source, libs

    def hardware_plan(self, source_path, groups, change_model=False):
        from .hardware import plan

        target = self.current
        donor = self._donor(source_path)
        report, candidate = plan(target, self.libs, donor[1], groups, change_model)
        return report, candidate, donor

    def save_hardware(self, name, plan_sha256, source_path, groups, change_model=False):
        self._writable()
        report, candidate, donor = self.hardware_plan(source_path, groups, change_model)
        check(
            report["can_save"] and report["plan_sha256"] == plan_sha256,
            "无变化或配置计划已变，请重新 inspect_pro7_hardware",
        )
        return self._publish(name, candidate, report, dependency=donor)

    def _copy_plan(self, source_path, **options):
        from .copy_pou import plan

        target = self.current
        path, source, libs = self._donor(source_path)
        report, candidate = plan(target, self.libs, source, source_libraries=libs, **options)
        return report, candidate, (path, source, libs)

    def copy_plan(self, source_path, **options):
        return self._copy_plan(source_path, **options)[0]

    def save_copy(self, name, plan_sha256, source_path, **options):
        self._writable()
        report, candidate, dependency = self._copy_plan(source_path, **options)
        check(report["can_save"], "有重名冲突或无新增项，请检查复制计划")
        check(plan_sha256 == report["plan_sha256"], "来源或复制计划有变化，请重新 inspect_pro7_copy")
        return self._publish(name, candidate, report, dependency=dependency)

    def variable_plan(self, **items):
        from .variable_edits import plan

        check(not self.dirty, "请先保存或撤销草稿，再修改声明")
        return self._csv_plan(plan, **items)

    def save_variables(self, name, plan_sha256, **items):
        self._writable()
        report, candidate = self.variable_plan(**items)
        check(report["can_save"], "未发现变量差异")
        check(plan_sha256 == report["plan_sha256"], "变量修改计划有变化，请重新 inspect_pro7_variables")
        return self._publish(name, candidate, report)

    def pmx_channels_plan(self, changes, interpolation=None):
        from .pmx import channels_plan

        check(not self.dirty, "请先保存或撤销草稿")
        p = self.current
        self._unchanged()
        return channels_plan(p, self.libs, changes, interpolation)

    def save_pmx_channels(self, name, plan_sha256, changes, interpolation=None):
        self._writable()
        report, candidate = self.pmx_channels_plan(changes, interpolation)
        check(plan_sha256 == report["plan_sha256"], "通道计划已变化，请重新 inspect_pmx_channels")
        return self._publish(name, candidate, report)

    def refactor_plan(self, changes):
        from .refactor import plan

        check(not self.dirty, "请先保存或撤销草稿")
        p = self.current
        self._unchanged()
        return plan(p, self.libs, changes)

    def save_refactor(self, name, plan_sha256, changes):
        self._writable()
        report, candidate = self.refactor_plan(changes)
        check(report["can_save"], "存在阻止重构的引用，请先处理 blockers")
        check(plan_sha256 == report["plan_sha256"], "重构计划已变化，请重新 inspect_pro7_refactor")
        return self._publish(name, candidate, report)

    def sfc_plan(self, chart, changes):
        from .sfc_edit import plan

        check(not self.dirty, "请先保存或撤销草稿")
        p = self.current
        self._unchanged()
        return plan(p, self.libs, chart, changes)

    def save_sfc(self, name, plan_sha256, chart, changes):
        self._writable()
        report, candidate = self.sfc_plan(chart, changes)
        check(plan_sha256 == report["plan_sha256"], "图形修改计划有变化，请重新 inspect_pro7_sfc")
        return self._publish(name, candidate, report)

    def downgrade_plan(self):
        from .downgrade import plan

        check(not self.dirty, "请先保存或撤销草稿，再检查降版")
        return plan(self.current, self.libs, lambda ref: read_file(self._library(self.path, ref)))

    def save_downgrade(self, name, plan_sha256):
        self._writable()
        report, candidate, converted = self.downgrade_plan()
        check(report["can_save"], "有不兼容项，先查看 inspect_pro7_downgrade 的 blockers")
        check(plan_sha256 == report["plan_sha256"], "转换计划有变化，请重新 inspect_pro7_downgrade")
        return self._publish(
            name,
            candidate,
            report
            | dict(
                operation="downgrade_pro7",
                compiled_by_mcp=False,
                sha256=candidate.sha256,
                changed=[item["object"] for item in report["conversions"]],
            ),
            converted,
        )

    def _new_folder(self, name):
        self._writable()
        check(
            re.fullmatch(r"[\w-]{1,64}", name) and not DEVICE.fullmatch(name),
            "副本名仅允许 1 至 64 个汉字、字母、数字、下划线或短横线，无扩展名",
        )
        check(self.output.resolve() == self.output, "输出目录已变化")
        self.output.mkdir(parents=True, exist_ok=True)
        dest = self.output / name
        check(not dest.exists() and not dest.is_symlink(), "副本目录已存在，请换名")
        return dest

    def _publish(self, name, p, result, converted=None, *, dependency=None, exported=None):
        self._writable()
        fresh = result.get("operation") in ("create_pro7_project", "create_gr7_project")
        if fresh:
            check(
                self.path is None and not self.libs and (isinstance(p, Gr7File) or not p.libraries),
                "新建工程不得继承源文件和外部库",
            )
        else:
            self._unchanged()
        dest = self._new_folder(name)
        filename = name + "." + p.format
        result = result | dict(path=str(dest / filename))
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=self.output) as tmp:
            root = Path(tmp)
            for ref, expected in self.libs.items():
                lib = self._library(self.path, ref)
                target = root.joinpath(*PureWindowsPath(ref).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                if converted and ref in converted:
                    target.write_bytes(converted[ref])
                    expected = result["libraries"][ref]
                    check(SulLibrary(read_file(target)).version == VERSION, "降版配套库版本不符")
                else:
                    target.write_bytes(read_file(lib))
                    shutil.copystat(lib, target)
                check(digest(read_file(target)) == expected, "配套库复制校验失败")
            if exported is not None:
                check(
                    result.get("operation") == "export" and result.get("export_file") == "program.asc",
                    "无效的导出清单",
                )
                asc = root / "program.asc"
                asc.write_bytes(exported)
                check(digest(read_file(asc)) == result["export_sha256"], "工程导出文件复核失败")
            out = root / filename
            out.write_bytes(p.binary)
            reread = read_file(out)
            check(reread == p.binary, "磁盘回读不一致")
            native = isinstance(p, Gr7File) and (
                fresh or self.dirty or result.get("operation") == "migrate_gr7"
            )
            if result.get("operation") in {
                "create_pro7_project",
                "pro7_hardware",
                "export",
                "downgrade_pro7",
                "pro7_additions",
                "pro7_copy",
                "pro7_repair",
                "pro7_variables",
                "pro7_sfc",
                "pro7_model",
            }:
                check(snapshot(read_project(reread)) == snapshot(p), "原生副本复核失败")
            elif isinstance(p, SulLibrary):
                check(SulLibrary(reread).text == p.text, "用户库副本回读不一致")
            elif native:
                check(
                    Gr7File(reread, self.fpx_provider).native().data == p.native().data,
                    "GR7 副本正文回读不一致",
                )
            elif self.dirty:
                args = {"settings": self.settings} if self.settings else {}
                self.original.verify(reread, self.changes, self.locations, **args)
            manifest = result | {
                "path": filename,
                "manifest_version": 3 if isinstance(p, Gr7File) else 2,
                "snapshot": snapshot(p),
            }
            if fresh and not native:
                manifest["settings"] = sorted(result["settings"])
            elif result.get("operation") == "pro7_hardware":
                manifest["changes"] = [entry["id"] for entry in result["changes"]]
                manifest["removed_fields"] = [entry["id"] for entry in result["removed_fields"]]
            elif result.get("operation") == "pro7_model":
                manifest["affected_fields"] = [entry["id"] for entry in result["affected_fields"]]
            if native:
                manifest.update(
                    manifest_version=4,
                    native_sections=p.native().snapshot(),
                    address_comments_sha256=p.native().comment_digest(),
                )
            (root / "review.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if not fresh:
                self._unchanged()
            if dependency:
                self._check_files(*dependency)
            check(not dest.exists(), "目标已存在")
            root.rename(dest)
        return result

    def save(self, name, diff_sha256):
        self._writable()
        p = self.opened
        preview = self.preview() if self.dirty else None
        check(
            preview and preview["diff_sha256"] == diff_sha256,
            "缺少变更或差异已变化，请 preview_changes",
        )
        if isinstance(p, SulLibrary):
            result = self._publish(
                name,
                p,
                dict(
                    operation="edit_sul" if self.path else "create_sul",
                    sha256=p.sha256,
                    source_sha256=preview["source_sha256"],
                    diff_sha256=diff_sha256,
                    libraries={},
                    changed=list(self.changes),
                    compiled_by_mcp=False,
                    requires_pro7_review=True,
                    format_code=p.format_code,
                ),
            )
            self.path = Path(result["path"])
            self.original = p
            self.changes = {}
            return result
        if isinstance(p, Gr7File):
            check(preview["changed_sections"], "没有实际程序或注释变化")
            result = self._publish(
                name,
                p,
                dict(
                    operation="edit_fpx",
                    sha256=p.sha256,
                    source_sha256=self.original.sha256,
                    diff_sha256=diff_sha256,
                    changed=list(self.changes),
                    changed_sections=preview["changed_sections"],
                    libraries={},
                    compiled_by_mcp=False,
                    requires_gr7_review=True,
                ),
            )
            self.path = Path(result["path"])
            self.original = p
            self.changes = {}
            return result
        result = self._publish(
            name,
            p,
            dict(
                migration=self.migration_info(),
                source_sha256=self.original.sha256,
                libraries=self.libs,
                diff_sha256=diff_sha256,
                changed=self.status()["dirty"],
                requires_full_compile=True,
                moved_system_rows=self._moved_rows(),
                compiled_by_mcp=False,
                sha256=p.sha256,
                issues=dict(Counter(d["code"] for d in validate(p, p.sources, self.libs))),
            ),
        )
        self.path = Path(result["path"])
        self.migration_source = None
        self.original = p
        self.changes = {}
        self.locations = {}
        self.settings = {}
        # Return program expressions to this client only. Keep them out of review.json.
        return result | dict(pmx_runtime=preview["pmx_runtime"])

    def verify_saved(self, filename):
        path = self._resolve(filename)
        check(self.output and path.parent.parent == self.output, "仅校验输出目录内由本工具生成的副本")
        manifest = path.with_name("review.json")
        check(manifest.resolve() == manifest, "复核清单路径异常")
        info = json.loads(read_file(manifest, 4 * 1024 * 1024).decode("utf-8"))
        gr7 = path.suffix.lower() == ".fpx"
        check(
            info.get("manifest_version") in ((3, 4) if gr7 else (1, 2))
            and info.get("path") == path.name,
            "复核清单与副本不对应",
        )
        saved = info["snapshot"]
        disk = self.read(path, gr7=gr7)
        actual = snapshot(disk)
        if gr7:
            result = dict(
                scope="header_and_hashes",
                same_binary=info["sha256"] == disk.sha256,
                same_header=saved["header_sha256"] == actual["header_sha256"],
                same_payload=saved["payload_sha256"] == actual["payload_sha256"],
                same_program=None,
                expected_sha256=info["sha256"],
                actual_sha256=disk.sha256,
                note=GR7_LIMIT,
            )
            if info["manifest_version"] == 4:
                result.update(
                    native_comparison(
                        info["native_sections"],
                        disk.native().snapshot(),
                        info.get("address_comments_sha256"),
                        disk.native().comment_digest(),
                    )
                )
            return result

        def indexed(s):
            index = {}
            for obj in s["objects"]:
                key = (obj["kind"], obj["name"], obj["library"])
                index.setdefault(key, Counter())[obj["sha256"]] += 1
            return index

        a, b = indexed(saved), indexed(actual)
        delta = [
            dict(kind=k[0], name=k[1], library=k[2])
            for k in sorted(a.keys() | b.keys())
            if a.get(k) != b.get(k)
        ]
        same_meta = all(actual[k] == saved[k] for k in ("plc", "tasks", "version"))
        sul_result = {}
        if isinstance(disk, SulLibrary):
            check("sul" in saved, "缺少用户库复核信息")
            same_meta = same_meta and saved["sul"] == actual["sul"]
            sul_result["same_library_content"] = (
                saved["sul"]["format_code"] == disk.format_code and saved["objects"] == actual["objects"]
            )
        if info.get("operation") == "export":
            asc = path.with_name("program.asc")
            sul_result["same_export"] = bool(
                asc.is_file()
                and asc.resolve() == asc
                and digest(read_file(asc)) == info.get("export_sha256")
            )
        same_libs = self._libraries(disk, path) == info["libraries"]
        previous, now = saved.get("configuration"), actual.get("configuration")
        if info["manifest_version"] == 2 and disk.format == "pro":
            check(isinstance(previous, dict), "缺少 PLC 配置复核信息")
        can_check = previous is not None and now is not None
        return dict(
            **sul_result,
            same_binary=info["sha256"] == disk.sha256,
            same_objects=not delta,
            changed_objects=delta,
            same_libraries=same_libs,
            same_metadata=same_meta,
            same_address_comments=saved["address_comments_sha256"] == actual["address_comments_sha256"]
            if saved.get("address_comments_sha256") is not None
            else None,
            same_configuration=previous == now if can_check else None,
            type_block_time_only=only_type_time_changed(
                saved.get("type_record"), actual.get("type_record")
            )
            if can_check
            else None,
            changed_settings=changed_keys(previous["fields"], now["fields"]) if can_check else None,
            changed_pmx_fields=changed_keys(saved["pmx"], actual["pmx"])
            if saved.get("pmx") is not None and actual.get("pmx") is not None
            else None,
            changed_blocks=changed_keys(previous["blocks"], now["blocks"]) if can_check else None,
            expected_sha256=info["sha256"],
            actual_sha256=disk.sha256,
        )
