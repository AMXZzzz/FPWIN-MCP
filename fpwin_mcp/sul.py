"""Standalone Pro7 user libraries, independent of the referencing .pro file."""

from __future__ import annotations

import re
import time
import uuid
from collections import Counter
from datetime import UTC, datetime

from . import sul_codec as codec
from .asc import LANGUAGE, OBJECT, POU, IecObjects, clean
from .project import MAX_DATA, VERSION, check, digest

STAMP = re.compile(
    r"(?m)^\(\*\$MODIFICATIONDATE_UTC:(?P<role>USERLIB:|GVL:)?(?P<time>\d{1,11})"
    r" \(= \d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2} UTC\)\*\)\r\n"
)
GUID = re.compile(r"\{[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}\}")
DECL = re.compile(r"(?m)^[ \t]*(\w+)(?=[ \t]*(?:AT[ \t]+%|:(?!=)))")
EMPTY_GVL = (
    "CONFIGURATION scConfiguration\r\n\t(**)\r\n\tRESOURCE scResource ON scResourceType\r\n"
    "\r\n\t\tVAR_GLOBAL\r\n\t\tEND_VAR\r\n\r\n\r\n\tEND_RESOURCE\r\nEND_CONFIGURATION\r\n"
)
KINDS = {**POU, "TYPE": "DUT", "CONFIGURATION": "GVL"}


def stamp(role, seconds):
    date = datetime.fromtimestamp(seconds, UTC).strftime("%d.%m.%Y %H:%M:%S")
    return f"(*$MODIFICATIONDATE_UTC:{role}{seconds} (= {date} UTC)*)\r\n"


def identity(definition):
    obj = OBJECT.match(definition)
    check(
        obj and obj[1] in KINDS and obj[1] != "PROGRAM",
        "用户库只接受 TYPE、FUNCTION、FUNCTION_BLOCK 或 CONFIGURATION 定义",
    )
    kind = KINDS[obj[1]]
    return kind, "GVL" if kind == "GVL" else obj[2]


def validate_object(item, definition):
    """Only accept the library declaration layouts we can read back."""
    kind = item["kind"]
    if kind == "DUT":
        check(re.search(r"(?m)^[ \t]*STRUCT[ \t]*\r?$", clean(definition)), "仅支持 STRUCT 类型的 DUT")
    elif kind == "GVL":
        plain = clean(definition)
        check(
            re.search(r"(?m)^[ \t]*RESOURCE\s+scResource\s+ON\s+scResourceType\s*$", plain)
            and re.search(r"(?m)^[ \t]*VAR_GLOBAL\b", plain)
            and re.search(r"(?m)^[ \t]*END_RESOURCE\b", plain),
            "用户库 GVL 需要 scResource 和 VAR_GLOBAL",
        )
    elif kind == "FUN":
        check(item["return_type"], "函数缺少返回类型")
    labels = [v["name"].casefold() for v in item["variables"]]
    check(len(set(labels)) == len(labels), "对象包含重复声明")


def mask_guids(text):
    clean_text = clean(text)
    if not GUID.search(clean_text):
        return clean_text
    # Only declaration identifiers can carry a GUID. Preserve string initializers verbatim.
    opaque = clean(clean_text, hide_strings=True)
    return GUID.sub(lambda m: " " * len(m[0]) if opaque[m.start()] == "{" else m[0], clean_text)


def contains_id(definition):
    body = LANGUAGE.search(clean(definition))
    head = definition[: body.start()] if body else definition
    return GUID.search(clean(head, hide_strings=True))


def slots(definition):
    """Positions in the declaration only. Keep comments, strings and executable text intact."""
    masked = mask_guids(definition)
    start = OBJECT.match(masked)
    check(start, "缺少用户库对象头")
    lang = LANGUAGE.search(masked)
    end = lang.start() if lang else len(masked)
    if start[1] != "CONFIGURATION":
        yield "@object", start.end(2)
    for row in DECL.finditer(masked, start.end(), end):
        label = row[1].casefold()
        if label not in ("en", "eno") or start[1] not in POU:
            yield label, row.end(1)


def identifiers(definition):
    """Remove only genuine declaration GUIDs. Do not rewrite brace literals in ST."""
    parts = []
    last = 0
    existing = {}
    for label, pos in slots(definition):
        hit = GUID.match(definition, pos)
        if hit:
            check(label not in existing, "标识符重名，不能确定 GUID 归属")
            existing[label] = hit[0]
            parts.append(definition[last:pos])
            last = hit.end()
    parts.append(definition[last:])
    return "".join(parts), existing


def tag(definition, fmt, previous=None):
    definition = (
        definition.replace("\r\n", "\n").replace("\r", "\n").strip().replace("\n", "\r\n") + "\r\n"
    )
    check(
        definition.strip() and len(definition.encode("utf-16le")) <= MAX_DATA and "\0" not in definition,
        "对象为空、过大或含空字符",
    )
    check(
        not re.search(r"(?i)\(\*(?:FPWIN Pro:|\$MODIFICATIONDATE_UTC:|\$GVL_NAME:)", definition),
        "请只传单个对象定义，不含文件头、时间戳或 GVL_NAME",
    )
    kind, name = identity(definition)
    check(not name[0].isdigit(), "对象名不能以数字开头")
    clean_def, given = identifiers(definition)
    check(
        not given and not contains_id(clean_def),
        "请使用不带 GUID 的定义，标识由库维护",
    )
    marker = LANGUAGE.search(clean(definition))
    check(not marker or marker[1] != "LD_GR", "LD_GR 本体只读")
    if fmt == 101:
        old = identifiers(previous)[1] if previous else {}
        lookup = list(slots(clean_def))
        check(len(dict(lookup)) == len(lookup), "对象包含重复声明")
        last = 0
        parts = []
        for label, pos in lookup:
            key = old.get(label) or "{" + str(uuid.uuid4()).upper() + "}"
            parts.extend((definition[last:pos], key))
            last = pos
        parts.append(definition[last:])
        definition = "".join(parts)
    return kind, name, definition


def section(kind, definition, now):
    if kind == "GVL":
        return stamp("GVL:", now) + definition
    return stamp("", 0 if kind == "DUT" else now) + definition + "\r\n"


class SulLibrary(IecObjects):
    def __init__(self, binary):
        super().__init__(binary, "sul")
        self.format_code, self.text = codec.decode(binary)
        self.version = codec.header_version(self.text)
        self.parts = {}
        text = self.text
        markers = list(STAMP.finditer(text))
        check(
            len(markers) >= 2
            and markers[0].start() == len(codec.HEADERS[self.version])
            and markers[0]["role"] == "USERLIB:"
            and markers[-1]["role"] == "GVL:"
            and not any(m["role"] for m in markers[1:-1]),
            "不支持的用户库时间戳或目录",
        )
        self.modified_utc = int(markers[0]["time"])
        self.start = markers[0].end()
        self.guid_count = 0
        masked = mask_guids(text)
        self._read("library.sul", text, masked=masked, implicit_gvl=True)
        check(len(markers) == len(self.entries) + 1, "用户库对象与时间戳不匹配")
        unique = set()
        guids = set()
        for key, item in self.entries.items():
            mark = markers[key]
            end = markers[key + 1].start() if key + 1 < len(markers) else len(text)
            raw = text[mark.end() : end]
            check(identity(raw) == (item["kind"], item["name"]), "库对象目录与定义不一致")
            validate_object(item, raw)
            check(item["name"].casefold() not in unique, "用户库对象名称冲突")
            unique.add(item["name"].casefold())
            check((item["kind"] == "GVL") == bool(mark["role"]), "用户库需要唯一的末尾 GVL")
            self.parts[key] = (mark.start(), mark.end(), end)
            user, ids = identifiers(raw)
            slots_list = list(slots(user))
            check(not contains_id(user), "存在未识别的 GUID 字段")
            expected = len(slots_list) if self.format_code == 101 else 0
            unique_ids = {value.upper() for value in ids.values()}
            check(
                len(ids) == expected
                and len(unique_ids) == expected
                and not guids.intersection(unique_ids),
                "用户库 GUID 缺失或重复",
            )
            guids.update(unique_ids)
            item["guid_count"] = len(ids)
            item["modified_utc"] = int(mark["time"])
            item["definition_sha256"] = digest(raw.encode("utf-16le"))
        self.guid_count = len(guids)

    @classmethod
    def from_text(cls, fmt, text):
        other = cls(codec.encode(text, fmt))
        check(other.text == text and other.format_code == fmt, "用户库重新编码后正文或格式变化")
        return other

    @classmethod
    def create(cls, fmt=101, objects=None, version=VERSION):
        check(version in codec.HEADERS, "用户库版本不支持")
        check(fmt in codec.FORMATS, "SUL 格式仅支持 99、101")
        defs = objects if objects is not None else []
        check(
            isinstance(defs, list) and len(defs) <= 512 and all(isinstance(s, str) for s in defs),
            "请给出至多 512 个对象定义字符串",
        )
        check(sum(len(s) for s in defs) <= MAX_DATA // 2, "用户库定义过大")
        now = int(time.time())
        pieces = []
        gvl = None
        for body in defs:
            kind, name, raw = tag(body, fmt)
            if kind == "GVL":
                check(gvl is None, "每个库只有一个 GVL")
                gvl = section(kind, raw, now)
            else:
                pieces.append(section(kind, raw, now))
        text = (
            codec.HEADERS[version]
            + stamp("USERLIB:", now)
            + "".join(pieces)
            + (gvl or section("GVL", EMPTY_GVL, 0))
        )
        new = cls.from_text(fmt, text)
        check(len(new.entries) == len(pieces) + 1, "库对象数与预期不符")
        return new

    def info(self):
        return dict(
            format_code=self.format_code,
            modified_utc=self.modified_utc,
            guid_count=self.guid_count,
            counts=dict(Counter(x["kind"] for x in self.entries.values())),
            standalone=True,
        )

    def raw(self, key):
        _, start, end = self.parts[key]
        return self.text[start:end]

    def definition(self, key):
        return identifiers(self.raw(key))[0].rstrip("\r\n") + "\r\n"

    def _change(self, start, end, replacement, now):
        content = self.text[self.start : start] + replacement + self.text[end:]
        return self.from_text(
            self.format_code, codec.HEADERS[self.version] + stamp("USERLIB:", now) + content
        )

    def edit(self, operation, name, definition=""):
        check(operation in ("add", "replace", "remove"), "操作请选择 add、replace 或 remove")
        now = max(int(time.time()), self.modified_utc + 1)
        if operation == "add":
            check(
                all(item["name"].casefold() != name.casefold() for item in self.entries.values()),
                "库内已有同名对象",
            )
            kind, label, raw = tag(definition, self.format_code)
            check(label == name and kind != "GVL", "对象名须与定义相同，已有 GVL 请使用 replace")
            start = end = self.parts[len(self.parts)][0]
            replacement = section(kind, raw, now)
            count = len(self.entries) + 1
        else:
            item = self.find(name)
            key = item["id"]
            start, _, end = self.parts[key]
            if operation == "remove":
                check(not definition and item["kind"] != "GVL", "不能移除库 GVL，remove 无需定义")
                replacement = ""
                count = len(self.entries) - 1
            else:
                check(item.get("language") != "LD_GR", "LD_GR 本体只读")
                kind, label, raw = tag(definition, self.format_code, self.raw(key))
                check((kind, label) == (item["kind"], item["name"]), "替换时名称和类型必须保持不变")
                check(raw.rstrip() != self.raw(key).rstrip(), "对象没有变化")
                replacement = section(kind, raw, now)
                count = len(self.entries)
        new = self._change(start, end, replacement, now)
        check(len(new.entries) == count, "操作必须只涉及一个对象")
        return new

    def with_source(self, key, source):
        item = self.entries[key]
        check(item["editable"], "此用户库本体只读")
        check("(*$MODIFICATIONDATE_UTC:" not in source, "用户库本体不能包含目录时间戳")
        _, begin, finish = self.spans[key]
        start, head, end = self.parts[key]
        check(head <= begin <= finish <= end, "用户库本体越界")
        now = max(int(time.time()), self.modified_utc + 1)
        new = self._change(
            start, end, stamp("", now) + self.text[head:begin] + source + self.text[finish:end], now
        )
        check(
            self.sources | {key: source} == new.sources
            and self.spans.keys() == new.spans.keys()
            and all(new.entries[k]["variables"] == obj["variables"] for k, obj in self.entries.items()),
            "正文修改影响了其他定义",
        )
        return new
