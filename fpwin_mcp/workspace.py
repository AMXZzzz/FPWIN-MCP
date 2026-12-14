"""One offline workspace per MCP connection. No project write-through."""
from __future__ import annotations

import difflib
import json
import re
import tempfile
from pathlib import Path, PureWindowsPath
from collections import Counter

from .project import Project, check, digest, networks, network_title, TITLE, MAX_DATA


def sha(text):
    return digest(text.encode("utf-8"))


def crlf(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


def describe(item):
    return {k: v for k, v in item.items() if k != "variables"} | {"variable_count": len(item["variables"])}


def compare(left, right, sources):
    """Keep object IDs out of cross-project comparisons."""
    def mapping(project):
        result = {}
        for item in project.entries.values():
            if not item["variables"] and item["id"] not in project.sources:
                continue
            key = (item["kind"], item["name"].casefold(), item["library"].casefold())
            check(key not in result, "存在同一库内重名的对象")
            result[key] = item
        return result

    def declaration(item):
        return [{k: v for k, v in var.items() if k != "id"} for var in item["variables"]]

    a, b = mapping(left), mapping(right)
    changes = []
    for key in sorted(a.keys() | b.keys()):
        x, y = a.get(key), b.get(key)
        label = {field: (x or y)[field] for field in ("kind", "name", "library")}
        if not x or not y:
            changes.append(label | {"only_in": "current" if x else "other"})
            continue
        different = []
        if sources.get(x["id"]) != right.sources.get(y["id"]):
            different.append("source")
        if declaration(x) != declaration(y):
            different.append("declarations")
        different.extend(k for k in ("language", "return_type") if x.get(k) != y.get(k))
        if different:
            changes.append(label | {"different": different})
    return dict(objects_compared=len(a.keys() | b.keys()), differences=changes,
                same_tasks=left.tasks == right.tasks, same_plc=left.plc == right.plc)


class Workspace:
    def __init__(self, roots, output):
        self.roots = [Path(root).resolve(strict=True) for root in roots]
        check(self.roots and all(p.is_dir() for p in self.roots), "请指定工程根目录")
        self.output = Path(output).resolve()
        self.project = None
        self.path = None
        self.changes = {}
        self.libs = {}

    def _resolve(self, filename):
        path = Path(filename)
        check(not str(filename).startswith(("\\\\", "//")) and path.suffix.lower() == ".pro",
              "仅接受本地 .pro 文件")
        if not path.is_absolute():
            path = self.roots[0] / path
        path = path.resolve()
        check(path.suffix.lower() == ".pro" and any(path.is_relative_to(r) for r in [*self.roots, self.output]),
              "工程路径不在配置目录中")
        check(path.is_file() and 0 < path.stat().st_size <= 128 * 1024 * 1024, "找不到工程或文件超过 128 MiB")
        return path

    @staticmethod
    def _library(path, relative):
        part = PureWindowsPath(relative)
        check(not part.anchor and len(part.parts) == 2 and part.parts[0].casefold() == "lib"
              and part.suffix.lower() == ".sul" and ":" not in relative and not part.is_reserved(),
              "仅支持项目目录内的 lib/*.sul 相对引用")
        local = path.parent.joinpath(*part.parts)
        check(local.resolve() == local and local.is_file() and local.stat().st_size <= 128 * 1024 * 1024,
              f"配套库缺失、为链接或过大 {relative}")
        return local

    def load(self, filename):
        check(not self.changes, "存在未保存修改，请先 save_project 或 discard_changes")
        path = self._resolve(filename)
        try:
            project = Project(path.read_bytes())
        except PermissionError as exc:
            raise ValueError("工程被占用或不可读，请使用关闭的工程副本") from exc
        libs = {}
        for ref in project.libraries.values():
            try:
                libs[ref] = digest(self._library(path, ref).read_bytes())
            except (ValueError, OSError):
                libs[ref] = None
        self.project, self.path, self.libs = project, path, libs
        return self.status()

    @property
    def current(self):
        check(self.project is not None, "请先 open_project")
        return self.project

    def status(self):
        info = dict(mode="offline-copy", roots=list(map(str, self.roots)), output=str(self.output))
        if self.project is None:
            return info | {"project": None}
        p = self.current
        return info | dict(project=str(self.path), version=p.version, plc=p.plc, sha256=p.sha256,
                           tasks=p.tasks, libraries=self.libs,
                           counts=dict(Counter(v["kind"] for v in p.entries.values() if v["id"] in p.sources or v["variables"])),
                           networks=sum(v.get("networks", 0) for v in p.entries.values()),
                           dirty=[p.entries[k]["name"] for k in self.changes])

    def source(self, name):
        item = self.current.find(name)
        key = item["id"]
        check(key in self.current.sources, "该对象没有程序本体")
        return item, self.changes.get(key, self.current.sources[key])

    def network(self, name, number):
        item, src = self.source(name)
        check(item["language"] == "LD", "请选择 LD 程序")
        found = networks(src)
        check(1 <= number <= len(found), f"网络编号范围为 1..{len(found)}")
        return item, src, found[number-1]

    def _stage(self, item, text):
        check(item["editable"], "外部库只读，不能通过修改工程缓存来修改 .sul")
        check(text.strip() and "\0" not in text and len(text.encode("utf-16le")) < MAX_DATA, "正文为空、越界或含空字符")
        key = item["id"]
        changes = self.changes.copy()
        if text == self.current.sources[key]:
            changes.pop(key, None)
        else:
            changes[key] = text
        self.current.render(changes)  # Check compressed size before accepting the edit.
        self.changes = changes
        return dict(name=item["name"], sha256=sha(text), dirty=key in changes, saved=False)

    def set_st(self, name, code, expected_sha256):
        item, current = self.source(name)
        check(item["language"] == "ST", "LD 请按网络修改")
        check(sha(current) == expected_sha256, "ST 摘要已变化，请重新读取")
        return self._stage(item, crlf(code))

    def set_network(self, name, number, content, expected_sha256):
        item, src, old = self.network(name, number)
        check(sha(old[0]) == expected_sha256, "网络摘要已变化，请重新读取")
        value = crlf(content).rstrip("\r\n")
        blocks = networks(value)
        check(len(blocks) == 1 and blocks[0][0] == value and
              value.count("NET_WORK") == 2 and value.count("NETWORK_BODY") == 2 and
              re.search(r"(?m)^[ \t]*NETWORK_TYPE\s*:=\s*NWTYPELD\s*;", value) and
              re.search(r"(?ms)^[ \t]*NETWORK_BODY[ \t]*\r\n.*?^[ \t]*END_NETWORK_BODY[ \t]*\r?$", value) and
              len(TITLE.findall(value)) == 1, "只接受一个完整的 LD 网络")
        result = self._stage(item, src[:old.start()] + value + src[old.end():])
        return result | {"network": number, "network_sha256": sha(value), "title": network_title(value)}

    def preview(self, limit=12000):
        check(100 <= limit <= 50000, "limit 范围为 100..50000")
        names, lines = [], []
        for k, new in self.changes.items():
            name = self.current.entries[k]["name"]
            names.append(name)
            lines.extend(difflib.unified_diff(self.current.sources[k].splitlines(keepends=True),
                                              new.splitlines(keepends=True), name, name, n=2))
        text = "".join(lines)
        return dict(changed=names, diff=text[:limit], truncated=len(text) > limit, diff_sha256=sha(text))

    def compare(self, other_path):
        p = self.current
        other = Project(self._resolve(other_path).read_bytes())
        return compare(p, other, p.sources | self.changes) | {"other_sha256": other.sha256}

    def _unchanged(self):
        check(self._resolve(str(self.path)) == self.path and digest(self.path.read_bytes()) == self.current.sha256,
              "源工程已变化，请重新打开")
        for ref, expected in self.libs.items():
            check(expected and digest(self._library(self.path, ref).read_bytes()) == expected, f"库缺失或已变化 {ref}")

    def save(self, name, diff_sha256):
        p = self.current
        check(re.fullmatch(r"[\w-]{1,64}", name) and not PureWindowsPath(name).is_reserved(),
              "副本名仅允许 1 至 64 个汉字、字母、数字、下划线或短横线，无扩展名")
        check(self.changes and self.preview()["diff_sha256"] == diff_sha256, "缺少变更或差异已变化，请 preview_changes")
        self._unchanged()
        check(self.output.resolve() == self.output, "输出目录已变化")
        self.output.mkdir(parents=True, exist_ok=True)
        dest = self.output / name
        check(not dest.exists() and not dest.is_symlink(), "副本目录已存在，请换名")
        binary = p.render(self.changes)
        filename = name + ".pro"
        result = dict(path=str(dest / filename), source_sha256=p.sha256, libraries=self.libs,
                      diff_sha256=diff_sha256, changed=self.status()["dirty"],
                      requires_full_compile=True, compiled_by_mcp=False)
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=self.output) as tmp:
            root = Path(tmp)
            for ref, expected in self.libs.items():
                lib = self._library(self.path, ref)
                target = root.joinpath(*PureWindowsPath(ref).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(lib.read_bytes())
                check(digest(target.read_bytes()) == expected, "配套库复制校验失败")
                import shutil
                shutil.copystat(lib, target)
            out = root / filename
            out.write_bytes(binary)
            reread = out.read_bytes()
            check(reread == binary, "磁盘回读不一致")
            result["sha256"] = p.verify(reread, self.changes)
            (root / "review.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            self._unchanged()
            check(not dest.exists(), "目标已存在")
            root.rename(dest)  # Same-volume publication. Windows refuses existing destinations.
        self.changes.clear()
        self.load(str(dest / filename))
        return result
