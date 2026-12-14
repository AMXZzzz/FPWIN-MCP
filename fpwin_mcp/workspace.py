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

from .analysis import address_issues, assert_valid_location, declaration, hash_json, inventory, validate
from .asc import EXTENSIONS, AscProject
from .project import MAX_DATA, TITLE, Project, check, digest, network_title, networks

MAX_FILE = 128 * 1024 * 1024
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
        if declaration(x) != declaration(y):
            different.append("declarations")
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
    if suffix == ".pro":
        return Project(data)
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
    return {
        "objects": inventory(project, project.sources),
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
    def __init__(self, roots, output=None, read_only=False):
        self.roots = [Path(r).resolve(strict=True) for r in roots]
        check(self.roots and all(p.is_dir() for p in self.roots), "请指定工程根目录")
        self.read_only = read_only
        check(read_only or output is not None, "写入副本需要 --output")
        self.output = Path(output).resolve() if output else None
        self.lock = RLock()
        self._reset()

    def _reset(self):
        self.original = self.project = self.path = None
        self.changes = {}
        self.locations = {}
        self.libs = {}

    @property
    def current(self):
        check(self.project is not None, "请先 open_project")
        return self.project

    @property
    def dirty(self):
        return bool(self.changes or self.locations)

    @property
    def folders(self):
        return [*self.roots, *([self.output] if self.output else [])]

    def _resolve(self, filename):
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
            and p.suffix.lower() in EXTENSIONS,
            "仅接受本地 .pro / .asc / .zip 文件",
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
                    if file.suffix.lower() in EXTENSIONS and not file.is_symlink():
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

    def read(self, filename):
        path = self._resolve(filename)
        try:
            return parse(read_file(path), path.suffix.lower())
        except PermissionError as exc:
            raise ValueError("工程被占用或不可读，请使用关闭的工程副本") from exc

    def load(self, filename):
        check(not self.dirty, "存在未保存修改，请先 save_project 或 discard_changes")
        path = self._resolve(filename)
        project = self.read(path)
        libs = self._libraries(project, path)
        self.original = self.project = project
        self.path, self.libs = path, libs
        return self.status()

    def close(self):
        check(not self.dirty, "存在未保存修改，请先保存或撤销")
        self._reset()
        return self.status()

    def discard(self):
        self.changes.clear()
        self.locations.clear()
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
        p = self.current
        edited = list(dict.fromkeys([*self.changes, *(p.addresses[r][-1] for r in self.locations)]))
        return info | dict(
            project=str(self.path),
            format=p.format,
            version=p.version,
            plc=p.plc,
            sha256=self.original.sha256,
            staged_sha256=p.sha256,
            tasks=p.tasks,
            libraries=self.libs,
            counts=dict(Counter(v["kind"] for v in p.entries.values())),
            networks=sum(v.get("networks", 0) for v in p.entries.values()),
            dirty=[p.entries[k]["name"] for k in edited],
        )

    def source(self, name):
        item = self.current.find(name)
        key = item["id"]
        check(key in self.current.sources, "该对象没有程序本体")
        return item, self.current.sources[key]

    def network(self, name, number):
        item, src = self.source(name)
        check(item["language"] == "LD", "请选择 LD 程序")
        found = networks(src)
        check(1 <= number <= len(found), f"网络编号范围为 1..{len(found)}")
        return item, src, found[number - 1]

    def _writable(self):
        check(not self.read_only, "本会话只读")

    def _apply(self, changes, locations):
        # Reparse before committing any session state. A failed edit leaves the previous draft intact.
        data = self.original.render(changes, locations)
        self.original.verify(data, changes, locations)
        project = parse(data, self.path.suffix.lower())
        if locations:
            overlap = [
                i
                for i in address_issues(project)
                if i["code"] == "address_overlap"
                and (i["variable_id"] in locations or i["other"]["variable_id"] in locations)
            ]
            check(not overlap, "修改的地址与已有变量重叠")
        self.project, self.changes, self.locations = project, changes, locations

    def _stage(self, item, text):
        self._writable()
        check(item["editable"], "外部库只读，不能通过修改工程缓存来修改 .sul")
        check(
            text.strip() and "\0" not in text and len(text.encode("utf-16le")) < MAX_DATA,
            "正文为空、越界或含空字符",
        )
        key = item["id"]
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

    def set_network(self, name, number, content, expected_sha256):
        item, src, old = self.network(name, number)
        check(sha(old[0]) == expected_sha256, "网络摘要已变化，请重新读取")
        value = eol(content, old[0]).rstrip("\r\n")
        blocks = networks(value)
        markers = re.findall(r"(?m)^[ \t]*((?:END_)?NETWORK_BODY)[ \t]*\r?$", value)
        check(
            len(blocks) == 1
            and blocks[0][0] == value
            and markers == ["NETWORK_BODY", "END_NETWORK_BODY"]
            and len(re.findall(r"(?m)^[ \t]*NETWORK_TYPE\s*:=\s*NWTYPELD\s*;", value)) == 1
            and not re.search(
                r"(?m)^\s*(?:END_)?(?:BODY|WORKSPACE|PROGRAM|FUNCTION_BLOCK|FUNCTION)\b", value
            )
            and len(TITLE.findall(value)) == 1,
            "只接受一个完整的 LD 网络",
        )
        result = self._stage(item, src[: old.start()] + value + src[old.end() :])
        return result | {"network": number, "network_sha256": sha(value), "title": network_title(value)}

    def set_address(self, name, variable, new_address, expected_address):
        self._writable()
        item = self.current.find(name)
        check(
            self.current.format != "pro" and item["kind"] == "GVL",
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

    def preview(self, limit=12000, offset=0):
        current = self.current
        lines = []
        for k, new in sorted(self.changes.items()):
            label = f"{current.entries[k]['name']} (#{k})"
            lines.append(diff(self.original.sources[k], new, label))
        for row, loc in sorted(self.locations.items()):
            k = current.addresses[row][-1]
            obj = self.original.entries[k]
            v = next(v for v in obj["variables"] if v["id"] == row)
            lines.append(diff(v["address"] + "\n", loc + "\n", obj["name"] + "." + v["name"]))
        text = "".join(lines)
        token = hash_json([self.original.sha256, self.libs, current.sha256, sha(text)])
        return diff_slice(text, offset, limit) | dict(
            changed=self.status()["dirty"],
            diff_sha256=token,
            source_sha256=self.original.sha256,
            staged_sha256=current.sha256,
        )

    def compare(self, other_path, kind="", shared_only=False):
        return compare(self.current, self.read(other_path), kind, shared_only)

    def _unchanged(self):
        check(
            self._resolve(self.path) == self.path
            and digest(read_file(self.path)) == self.original.sha256,
            "源文件已变化，请保留差异后重新打开",
        )
        for ref, expected in self.libs.items():
            check(
                expected and digest(read_file(self._library(self.path, ref))) == expected,
                f"库缺失或已变化 {ref}",
            )

    def save(self, name, diff_sha256):
        self._writable()
        p = self.current
        check(
            re.fullmatch(r"[\w-]{1,64}", name) and not DEVICE.fullmatch(name),
            "副本名仅允许 1 至 64 个汉字、字母、数字、下划线或短横线，无扩展名",
        )
        check(
            self.dirty and self.preview()["diff_sha256"] == diff_sha256,
            "缺少变更或差异已变化，请 preview_changes",
        )
        self._unchanged()
        check(self.output.resolve() == self.output, "输出目录已变化")
        self.output.mkdir(parents=True, exist_ok=True)
        dest = self.output / name
        check(not dest.exists() and not dest.is_symlink(), "副本目录已存在，请换名")
        filename = name + "." + p.format
        result = dict(
            path=str(dest / filename),
            source_sha256=self.original.sha256,
            libraries=self.libs,
            diff_sha256=diff_sha256,
            changed=self.status()["dirty"],
            requires_full_compile=True,
            compiled_by_mcp=False,
            sha256=p.sha256,
            issues=dict(Counter(d["code"] for d in validate(p, p.sources, self.libs))),
        )
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=self.output) as tmp:
            root = Path(tmp)
            for ref, expected in self.libs.items():
                lib = self._library(self.path, ref)
                target = root.joinpath(*PureWindowsPath(ref).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(read_file(lib))
                check(digest(read_file(target)) == expected, "配套库复制校验失败")
                shutil.copystat(lib, target)
            out = root / filename
            out.write_bytes(p.binary)
            reread = read_file(out)
            check(reread == p.binary, "磁盘回读不一致")
            self.original.verify(reread, self.changes, self.locations)
            manifest = result | {"path": filename, "manifest_version": 1, "snapshot": snapshot(p)}
            (root / "review.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self._unchanged()
            check(not dest.exists(), "目标已存在")
            root.rename(dest)
        self.path = dest / filename
        self.original = p
        self.changes = {}
        self.locations = {}
        return result

    def verify_saved(self, filename):
        path = self._resolve(filename)
        check(self.output and path.parent.parent == self.output, "仅校验输出目录内由本工具生成的副本")
        manifest = path.with_name("review.json")
        check(manifest.resolve() == manifest, "复核清单路径异常")
        info = json.loads(read_file(manifest, 4 * 1024 * 1024).decode("utf-8"))
        check(
            info.get("manifest_version") == 1 and info.get("path") == path.name, "复核清单与副本不对应"
        )
        saved = info["snapshot"]
        disk = self.read(path)
        actual = snapshot(disk)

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
        same_libs = self._libraries(disk, path) == info["libraries"]
        return dict(
            same_binary=info["sha256"] == disk.sha256,
            same_objects=not delta,
            changed_objects=delta,
            same_libraries=same_libs,
            same_metadata=same_meta,
            expected_sha256=info["sha256"],
            actual_sha256=disk.sha256,
        )
