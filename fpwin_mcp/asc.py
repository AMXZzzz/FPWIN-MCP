"""Read and patch the UTF-16/UTF-8 ASC subset produced by FPWIN standard exports.

Object and variable IDs are deterministic within a file. Source spans refer to the
original decoded text, so editing a body never reformats the other objects.
"""

from __future__ import annotations

import codecs
import copy
import io
import re
import stat
import zipfile
from pathlib import PureWindowsPath

from .project import (
    INSPECT_75,
    LADDERS,
    MAX_DATA,
    VERSION,
    VERSIONS,
    ProjectView,
    address,
    check,
    digest,
    expected_entries,
    ladder_count,
)

MAX_ARCHIVE = 64 * 1024 * 1024
MAX_MEMBERS = 256
EXTENSIONS = {".pro", ".asc", ".zip"}
OBJECT = re.compile(
    r"(?m)^[ \t]*(FUNCTION_BLOCK|FUNCTION|PROGRAM|TYPE|CONFIGURATION|GLOBAL_VARIABLE_LIST)"
    r"[ \t\r\n]+(\w+)\b"
)
POU = {"FUNCTION_BLOCK": "FB", "FUNCTION": "FUN", "PROGRAM": "PRG"}
LANGUAGE = re.compile(r"(?m)^[ \t]*'(ST|LD|FBD|LD_GR)'[ \t]*\r?\n[ \t]*(BODY)[ \t]*\r?\n")
VARS = re.compile(r"(?m)^[ \t]*(VAR(?:_\w+)?(?:[ \t]+(?:RETAIN|CONSTANT))?|STRUCT)[ \t]*\r?\n")
ROW = re.compile(
    r"(?m)^[ \t]*(?P<name>\w+)\b[ \t]*(?:AT[ \t]+(?P<address>[^\s:;]+)[ \t]*)?"
    r":[ \t]*(?P<type>[^:;\r\n]+?)[ \t]*(?::=[ \t]*(?P<initial>[^\r\n]*?))?;[ \t]*$"
)
PLACEHOLDER = re.compile(r"@''\s*:\s*@''\s*;")
TOKEN = re.compile(r"""'(?:\$[^\r\n]|[^'\r\n$])*'|"(?:\$[^\r\n]|[^"\r\n$])*"|//[^\r\n]*|\(\*|\*\)""")
BRACKET = re.compile(r"\(\*|\*\)")


def clean(text: str, hide_strings: bool = False) -> str:
    """Mask comments without shifting line/character positions. Handle nested IEC comments."""
    pieces = []
    start = cursor = 0
    while token := TOKEN.search(text, cursor):
        cursor = token.end()
        if token[0].startswith(("'", '"')) and not hide_strings:
            continue
        if token[0] == "(*":
            depth = 1
            while depth:
                match = BRACKET.search(text, cursor)
                check(match, "ASC 注释未闭合")
                depth += 1 if match[0] == "(*" else -1
                cursor = match.end()
        elif token[0] == "*)":
            continue
        pieces.extend(
            (text[start : token.start()], re.sub(r"[^\r\n]", " ", text[token.start() : cursor]))
        )
        start = cursor
    return "".join(pieces) + text[start:]


def encoding(data):
    for marker, codec in (
        (codecs.BOM_UTF16_LE, "utf-16le"),
        (codecs.BOM_UTF16_BE, "utf-16be"),
        (codecs.BOM_UTF8, "utf-8"),
    ):
        if data.startswith(marker):
            return marker, codec
    return b"", "utf-8"


def members(data):
    """Never extract an input archive. Reject links, ambiguous paths and unbounded expansion."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        check(0 < len(entries) <= MAX_MEMBERS, "ZIP 成员数量超限或为空")
        check(sum(f.file_size for f in entries) <= MAX_ARCHIVE, "ZIP 解压总量超过 64 MiB")
        names = set()
        for f in entries:
            path = PureWindowsPath(f.filename)
            key = str(path).casefold()
            check(
                path.parts
                and not path.anchor
                and ".." not in path.parts
                and ":" not in f.filename
                and "\x00" not in f.orig_filename
                and key not in names
                and all(not part.endswith((" ", ".")) for part in path.parts)
                and not stat.S_ISLNK(f.external_attr >> 16),
                "ZIP 含不安全路径或同名成员",
            )
            check(
                not f.flag_bits & 1 and f.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                "ZIP 仅支持未加密的 Store / Deflate",
            )
            check(f.file_size <= MAX_DATA, "单个 ZIP 成员超过 16 MiB")
            names.add(key)
            yield f.filename, archive.read(f)


def replace_members(data, changed):
    target = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as archive, zipfile.ZipFile(target, "w") as out:
        out.comment = archive.comment
        for f in archive.infolist():
            content = changed[f.filename] if f.filename in changed else archive.read(f)
            out.writestr(copy.copy(f), content)
    return target.getvalue()


class IecObjects(ProjectView):
    """Read shared IEC declarations and exact body spans in ASC exports and Pro7 user libraries."""

    def __init__(self, binary, file_format):
        self.binary = binary
        self.sha256 = digest(binary)
        self.format = file_format
        self.version = VERSION
        # Full SCB exports can include PLC identity and task assignments.
        self.tasks = {}
        self.full_exports = set()
        self.exported_tasks = {}
        self.asc_charts = {}
        self.asc_bodies = {}
        self.plc = None
        self.libraries = {}
        self.entries = {}
        self.sources = {}
        self.spans = {}
        self.addresses = {}
        self.keys = set()
        self._row = 0

    def _read(self, file, text, *, masked=None, implicit_gvl=False):
        if masked is None:
            masked = clean(text)
        pos = 0
        while obj := OBJECT.search(masked, pos):
            check(not masked[pos : obj.start()].strip(), f"{file} 有不支持的对象或语法")
            kind, name = obj.groups()
            end_pattern = re.compile(r"(?m)^[ \t]*END_" + kind + r"\b[ \t]*;?[ \t]*\r?$")
            end = end_pattern.search(masked, obj.end())
            check(end, f"{file} 缺少 END_{kind}")
            body = masked[obj.end() : end.start()]
            if kind == "CONFIGURATION" and file in self.full_exports:
                task_pattern = re.compile(
                    r"(?m)^[ \t]*TASK\s+(\w+|@'[^'\r\n]+')\s*\(\s*SINGLE\s*:=\s*([^,]+),"
                    r"\s*INTERVAL\s*:=\s*([^,]+),\s*PRIORITY\s*:=\s*([0-9]+)\s*\)\s*;?[ \t]*\r?$"
                )
                for task_match in task_pattern.finditer(body):
                    name_raw, single, interval, priority = task_match.groups()
                    title = name_raw[2:-1] if name_raw.startswith("@'") else name_raw
                    check(title not in self.exported_tasks, "ASC 中的任务声明重复")
                    self.exported_tasks[title] = (single.strip(), interval.strip(), priority)
                binding = re.compile(
                    r"(?m)^[ \t]*PROGRAM[ \t]+(\w+)[ \t]+WITH[ \t]+(\w+|@'[^'\r\n]+')[ \t]*:[ \t]*scProgramType[ \t]*;?[ \t]*\r?$"
                )
                for match in binding.finditer(body):
                    task = match[2]
                    task = task[2:-1] if task.startswith("@'") else task
                    self.tasks.setdefault(task, []).append(match[1])
                body = binding.sub("", body)
            check(not OBJECT.search(body), f"{file} 对象分隔错误 {name}")
            if kind == "CONFIGURATION":
                gvl = re.findall(r"\(\*\$GVL_NAME:\s*(\w+)\s*\*\)", text[pos : obj.start()])
                if implicit_gvl:
                    check(not gvl and name == "scConfiguration", "不支持的用户库 GVL 格式")
                    name = "GVL"
                else:
                    check(len(gvl) == 1, f"{file} 缺少 GVL_NAME")
                    name = gvl[0]
            key = len(self.entries) + 1
            object_kind = POU.get(kind, "DUT" if kind == "TYPE" else "GVL")
            unique = (object_kind, name.casefold())
            check(unique not in self.keys, f"ASC 对象重名 {name}")
            self.keys.add(unique)
            item = dict(
                id=key, name=name, kind=object_kind, member=file, library="", editable=kind in POU
            )
            header_end = end.start()
            sfc_marker = re.compile(r"(?m)^[ \t]*'SFC'[ \t]*\r?\n").search(masked, obj.end(), header_end)
            if kind in POU and sfc_marker and not LANGUAGE.search(masked, obj.end(), sfc_marker.start()):
                from .sfc_asc import parse

                check(kind == "PROGRAM" and file in self.full_exports, "仅支持完整工程导出的 SFC")
                stop = re.search(
                    r"(?m)^[ \t]*END_BODY[ \t]*\s*\Z", masked[sfc_marker.end() : header_end]
                )
                check(stop, "缺少 SFC 总 END_BODY")
                start = sfc_marker.end()
                code = text[start : start + stop.start()].strip()
                parse(self, key, code)
                item.update(language="SFC", return_type="", editable=False)
                self.sources[key] = code
                header_end = sfc_marker.start()
            elif kind in POU:
                marker = LANGUAGE.search(masked, obj.end(), header_end)
                check(marker, f"{name} 仅支持 ST、LD、FBD 与 LD_GR 本体")
                stop = re.compile(r"(?m)^[ \t]*END_BODY[ \t]*\r?$").search(
                    masked, marker.end(), header_end
                )
                check(stop and not masked[stop.end() : header_end].strip(), f"{name} 本体分隔错误")
                header_end = marker.start()
                lang = marker[1]
                start, finish = marker.end(), stop.start()
                ret = (
                    masked[obj.end() :].split("\n", 1)[0].strip().lstrip(":").strip()
                    if kind == "FUNCTION"
                    else ""
                )
                if lang in LADDERS:
                    start, finish = marker.start(2), stop.end()
                    if text[finish : finish + 1] == "\n":
                        finish += 1
                    item["networks"] = ladder_count(text[start:finish], lang, self.version)
                    item["editable"] = lang != "LD_GR"
                self.spans[key] = (file, start, finish)
                self.sources[key] = text[start:finish]
                item.update(language=lang, return_type=ret)
            item["variables"] = self._declarations(file, text, masked, obj.end(), header_end, key)
            self.entries[key] = item
            pos = end.end()
        check(pos and not masked[pos:].strip(), f"{file} 没有对象或含未识别的内容")

    def _declarations(self, file, text, masked, start, end, owner):
        values = []
        while section := VARS.search(masked, start, end):
            kind = section[1]
            terminator = "END_STRUCT" if kind == "STRUCT" else "END_VAR"
            close = re.compile(r"(?m)^[ \t]*" + terminator + r"\b").search(masked, section.end(), end)
            check(close, f"{file} 缺少 {terminator}")
            start = close.end()
            offset = section.end()
            for raw in masked[offset : close.start()].splitlines(keepends=True):
                line = raw.rstrip("\r\n")
                if line.strip() and not PLACEHOLDER.fullmatch(line.strip()):
                    m = ROW.fullmatch(line)
                    if not m:
                        raise ValueError(
                            f"{file} 第 {text.count(chr(10), 0, offset) + 1} 行不支持该声明"
                        )
                    self._row += 1
                    loc = m["address"] or ""
                    comment = text[offset + len(line.rstrip()) : offset + len(line)].strip()
                    if not comment and (self.format == "sul" or file in self.full_exports):
                        # Pro7 writes field descriptions below the declaration in user libraries.
                        begin = offset + len(raw)
                        if following := re.compile(r"[ \t]*(\(\*.*?\*\))", re.S).match(
                            text, begin, close.start()
                        ):
                            comment = following[1]
                    if comment.startswith("(*") and comment.endswith("*)"):
                        comment = comment[2:-2].strip()
                    scope = "_".join(kind.split())
                    row = dict(
                        id=self._row,
                        name=m["name"],
                        type=m["type"].strip(),
                        initial=(m["initial"] or "").strip(),
                        scope=scope,
                        address=loc,
                        fp=address(loc),
                        comment=comment,
                    )
                    values.append(row)
                    if loc and scope.startswith("VAR_GLOBAL"):
                        self.addresses[self._row] = (
                            file,
                            offset + m.start("address"),
                            offset + m.end("address"),
                            owner,
                        )
                offset += len(raw)
        return values


class AscProject(IecObjects):
    """Portable project view over an individual ASC file or a versioned import ZIP."""

    def __init__(self, binary, suffix, *, inspection=False):
        super().__init__(binary, suffix[1:])
        self.inspection = inspection
        self.documents = {}
        self.members = {}
        data = members(binary) if suffix == ".zip" else [("source.asc", binary)]
        for name, raw in data:
            self.members[name] = digest(raw)
            if name.lower().endswith(".asc"):
                check(0 < len(raw) <= MAX_DATA, "ASC 为空或超过 16 MiB")
                bom, codec = encoding(raw)
                text = raw[len(bom) :].decode(codec)
                start = 0
                if text.startswith("BEGIN_OBJECT PROJECT"):
                    end = re.search(r"(?m)^END_OBJECT PROJECT\r?\n", text)
                    check(end and not self.full_exports, "完整 ASC 头缺失或重复")
                    stack = []
                    for field in re.finditer(
                        r"(?m)^(BEGIN|END)_OBJECT ([A-Z0-9_]+)\r?$", text[: end.end()]
                    ):
                        if field[1] == "BEGIN":
                            stack.append(field[2])
                        else:
                            check(stack and stack.pop() == field[2], "完整 ASC 配置块不匹配")
                    check(not stack, "完整 ASC 配置块未闭合")
                    start = end.end()
                    plc = re.search(r"(?m)^PlcType=([^\r\n]{1,150})\r?$", text[:start])
                    self.plc = plc[1] if plc else None
                    self.full_exports.add(name)
                header = re.search(
                    r"\(\*FPWIN Pro:[^\r\n]*\s+VERSION:([\d.]+)\s*\*\)", text[start : start + 512]
                )
                check(
                    "\x00" not in text
                    and header
                    and (header[1] in VERSIONS or (inspection and INSPECT_75.fullmatch(header[1]))),
                    f"{name} 缺少支持的 FPWIN Pro 文件头",
                )
                check(not self.documents or self.version == header[1], "ZIP 内 ASC 版本不一致")
                self.version = header[1]
                self.documents[name] = (text, bom, codec)
                if start:
                    outer = re.search(r"(?m)^Version=([\d.]+)\r?$", text[:start])
                    check(outer and outer[1] == self.version, "完整 ASC 内外版本不匹配")
                    tail = clean(text[start:])
                    block = re.match(r"\s*PLC_CONFIG\s+END_PLC_CONFIG\b", tail)
                    check(block, "未知完整 ASC 工程配置")
                    self._read(name, text, masked=" " * (start + block.end()) + tail[block.end() :])
                else:
                    self._read(name, text)
        check(self.entries, "未找到可识别的 ASC 对象")

    def render(self, changes, locations=None):
        check(not self.inspection, "只读结构视图不能写入")
        edits = {}
        for key, source in changes.items():
            check(self.entries[key]["editable"], "该程序本体只读")
            file, start, end = self.spans[key]
            edits.setdefault(file, []).append((start, end, source))
        for row, loc in (locations or {}).items():
            file, start, end, _ = self.addresses[row]
            edits.setdefault(file, []).append((start, end, loc))
        changed = {}
        for file, ranges in edits.items():
            text, bom, codec = self.documents[file]
            for start, end, s in sorted(ranges, reverse=True):
                text = text[:start] + s + text[end:]
            changed[file] = bom + text.encode(codec)
        if not changed:
            return self.binary
        if self.format == "asc":
            return changed["source.asc"]
        return replace_members(self.binary, changed)

    def verify(self, binary, changes, locations=None):
        other = AscProject(binary, "." + self.format)
        expected = copy.deepcopy(expected_entries(self, changes))
        for item in expected.values():
            for v in item["variables"]:
                if v["id"] in (locations or {}):
                    loc = locations[v["id"]]
                    v.update(address=loc, fp=address(loc))
        changed = {self.spans[k][0] for k in changes} | {self.addresses[r][0] for r in locations or {}}
        check(
            other.version == self.version
            and other.tasks == self.tasks
            and other.exported_tasks == self.exported_tasks
            and other.plc == self.plc
            and other.entries == expected
            and other.sources == self.sources | changes
            and self.members.keys() == other.members.keys()
            and all(other.members[n] == h for n, h in self.members.items() if n not in changed),
            "ASC/ZIP 回读结果与预期不一致",
        )
        return other.sha256
