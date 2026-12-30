"""Offline Pro7 project records and lossless network boundaries."""

from __future__ import annotations

import hashlib
import re
import struct
import zlib
from dataclasses import dataclass

VERSION = "7.7.4.0"
PRO775 = "7.7.5.0"
VERSIONS = (VERSION, "7.7.4.1", PRO775)
# Only the inspection path can opt in. Never promote an old file to an editable version.
INSPECT_75 = re.compile(r"7\.5\.[0-9]{1,2}\.[0-9]{1,2}")
MAX_DATA = 16 * 1024 * 1024
CONTENT_PAGE = 32000
KINDS = {15: "PRG", 16: "FB", 17: "FUN", 12: "DUT", 13: "GVL"}
LADDERS = ("LD", "LD_GR", "FBD")
GRAPHICS = {6: "LD", 7: "FBD", 107: "LD_GR"}
NET = re.compile(r"^[ \t]*NET_WORK[ \t]*\r?\n.*?^[ \t]*END_NET_WORK[ \t]*(?=\r?$)", re.M | re.S)
TITLE = re.compile(r"^[ \t]*NETWORK_TITLE[ \t]*:=[ \t]*(.*?)[ \t]*;[ \t]*\r?$", re.M)
NETWORK_TYPE = re.compile(r"(?m)^[ \t]*NETWORK_TYPE[ \t]*:=[ \t]*NWTYPE(\w+)[ \t]*;[ \t]*\r?$")
BODY_MARK = re.compile(r"(?m)^[ \t]*((?:END_)?NETWORK_BODY)[ \t]*\r?$")


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pack_record(raw, available):
    """Keep the current slot. Try a smaller zlib stream for a tight record."""
    packed = zlib.compress(raw, 9)
    if len(packed) > available and len(raw) <= 65536:
        from zopfli.zlib import compress

        compact = compress(bytes(raw), numiterations=15)
        if len(compact) < len(packed):
            return compact
    return packed


def uint(data, pos=0):
    check(0 <= pos <= len(data) - 4, "记录缺少数值字段")
    return struct.unpack_from("<I", data, pos)[0]


def string(data, pos=0):
    end = pos + 4 + 2 * uint(data, pos)
    check(end <= len(data), "字符串长度越界")
    return data[pos + 4 : end].decode("utf-16le"), end


def ids(data, pos=0):
    n = uint(data, pos)
    check(n <= (len(data) - pos - 4) // 4, "引用列表超出记录长度")
    return struct.unpack_from(f"<{n}I", data, pos + 4)


def address(loc):
    m = re.fullmatch(r"%(IX|QX|MX)(\d+)\.(?:(\d+)\.)?(\d+)", loc)
    if m:
        kind, word, middle, bit = m.groups()
        if (kind == "MX") == bool(middle) and (kind != "MX" or word == "0") and int(bit) < 16:
            number = int(middle or word)
            return (
                {"IX": "X", "QX": "Y", "MX": "R"}[kind]
                + (str(number) if number else "")
                + format(int(bit), "X")
            )
    m = re.fullmatch(r"%M([WD])5\.(\d+)", loc)
    return (("DT" if m[1] == "W" else "DDT") + m[2]) if m else ""


@dataclass(frozen=True)
class Record:
    offset: int
    capacity: int
    data: bytes
    parts: tuple[Record, ...] = ()

    def unpack(self, start):
        expected = uint(self.data, start - 4)
        check(expected <= MAX_DATA, "记录解压长度超限")
        stream = zlib.decompressobj()
        raw = stream.decompress(self.data[start:], expected + 1)
        check(
            stream.eof and len(raw) == expected and not stream.unused_data,
            f"压缩记录长度不符 @{self.offset}",
        )
        return raw


def records(data):
    # FAFA marks used records. Ignore free slots (FCFC) and matches inside data.
    for hit in re.finditer(rb"(?=\xfa\xfa)", data):
        pos = hit.start()
        if pos + 18 > len(data):
            continue
        size, used, table, prev = struct.unpack_from("<IIII", data, pos + 2)
        if table not in (2, 4, 6) or not (4 <= used <= size - 18) or pos + size > len(data):
            continue
        if prev and data[prev : prev + 2] not in (b"\xfa\xfa", b"\xfc\xfc"):
            continue
        yield table, Record(pos, size, data[pos + 18 : pos + 18 + used])


def join_content(rows):
    """Reassemble the continuous zlib stream. Only the first row stores its lengths."""
    first = rows.get(0)
    check(first and len(first.data) >= 18, "正文缺少第零片")
    length = 12 - struct.unpack_from("<i", first.data, 8)[0]
    check(CONTENT_PAGE < length <= MAX_DATA + 65536, "分片正文长度无效")
    count = (length - 8 + CONTENT_PAGE - 9) // (CONTENT_PAGE - 8)
    check(set(rows) == set(range(count)), "正文分片编号不连续")
    chunks = tuple(rows[i] for i in range(count))
    check(
        all(len(r.data) == CONTENT_PAGE for r in chunks[:-1])
        and len(chunks[-1].data) == length - (count - 1) * (CONTENT_PAGE - 8),
        "正文分片边界不一致",
    )
    payload = first.data[:8] + b"".join(r.data[8:] for r in chunks)
    rec = Record(first.offset, sum(r.capacity for r in chunks), payload, chunks)
    rec.unpack(16)
    return rec


def networks(source):
    matches = list(NET.finditer(source))
    markers = re.findall(r"(?m)^[ \t]*((?:END_)?NET_WORK)[ \t]*\r?$", source)
    check(markers == ["NET_WORK", "END_NET_WORK"] * len(matches), "梯形图网络分隔不完整")
    return matches


def network_title(block):
    match = TITLE.search(block)
    return match[1] if match else ""


def network_type(block):
    names = NETWORK_TYPE.findall(block)
    check(len(names) == 1, "网络类型缺失或重复")
    return {"LDGR": "LD_GR"}.get(names[0], names[0])


def body_span(block):
    marks = list(BODY_MARK.finditer(block))
    check([m[1] for m in marks] == ["NETWORK_BODY", "END_NETWORK_BODY"], "网络本体分隔不完整")
    return marks[0].end() + 1, marks[1].start()


def st_code(block):
    check(network_type(block) == "ST", "所选网络不是内嵌 ST")
    start, end = body_span(block)
    return block[start:end]


def sections(language, source):
    """Return each executable section with its original network number, if any."""
    if language not in LADDERS:
        yield language, source, {}
        return
    for i, net in enumerate(networks(source), 1):
        kind = network_type(net[0])
        yield kind, st_code(net[0]) if kind == "ST" else net[0], {"network": i}


def ladder_count(text, language, version=VERSION):
    """LD_GR is the distinct IEC body produced by the Pro7 GR/GR7 importer."""
    marker = "NWTYPE" + language.replace("_", "")
    nets = networks(text)
    headers = re.findall(r"(?m)^[ \t]*NETWORK_LIST_TYPE\s*:=\s*(\w+)\s*;", text)
    check(
        headers == [marker] and len(NETWORK_TYPE.findall(text)) == len(nets),
        "梯形图网络类型与本体不匹配",
    )
    for net in nets:
        kind = network_type(net[0])
        check(
            kind == language or (kind == "ST" and version in (PRO775, None)),
            f"{version} 的 {language} 本体不支持 {kind} 网络",
        )
        body_span(net[0])
    return len(nets)


def expected_entries(project, changes):
    """Only the number of networks is allowed to change when inserting an ST network."""
    expected = project.entries.copy()
    for key, src in changes.items():
        obj = expected[key]
        if obj.get("language") in LADDERS:
            expected[key] = obj | {"networks": ladder_count(src, obj["language"], project.version)}
    return expected


class ProjectView:
    """Objects visible to all supported offline formats."""

    entries: dict[int, dict]
    sources: dict[int, str]

    def find(self, name):
        if re.fullmatch(r"#\d+", name):
            key = int(name[1:])
            check(key in self.entries, f"对象 {name} 不存在")
            return self.entries[key]
        matches = [v for v in self.entries.values() if v["name"].casefold() == name.casefold()]
        check(len(matches) == 1, f"对象 {name} 不存在或有重名，可用 #编号 指定")
        return matches[0]


class ProjectIndex:
    """Read the saved object directory, including libraries, even before POUs are imported."""

    format = "pro"
    legacy = False

    def __init__(self, binary: bytes):
        self.binary = binary
        self.sha256 = digest(binary)
        self._identity()
        self.objects, self.contents, self.decls = {}, {}, {}
        self.libraries = {}
        self.sysrows = {}
        fragments = {}
        for table, rec in records(binary):
            raw = rec.data
            key = uint(raw)
            if not key:
                continue
            if table == 2 and len(raw) >= 27:
                name = string(raw, 23)[0]
                check(key not in self.objects, f"对象编号重复 {key}")
                self.objects[key] = (name, uint(raw, 4), uint(raw, 8))
            elif table == 4 and len(raw) >= 18 and uint(raw, 8) == 61:
                check(key not in self.sysrows, f"系统配置行重复 {key}")
                self.sysrows[key] = rec
            elif table == 4 and len(raw) >= 18 and uint(raw, 8) in (50, 51, 52, 53):
                check(key not in self.decls, f"声明编号重复 {key}")
                self.decls[key] = rec
            elif (
                table == 6
                and len(raw) >= 8
                and (
                    uint(raw, 4)
                    or (len(raw) == CONTENT_PAGE and struct.unpack_from("<i", raw, 8)[0] < 12 - len(raw))
                )
            ):
                parts = fragments.setdefault(key, {})
                number = uint(raw, 4)
                check(number not in parts, f"正文分片编号重复 {key}/{number}")
                parts[number] = rec
            elif (
                table == 6
                and len(raw) >= 18
                and not uint(raw, 4)
                and struct.unpack_from("<i", raw, 8)[0] == 12 - len(raw)
                and raw[16] == 0x78
            ):
                check(key not in self.contents, f"正文编号重复 {key}")
                self.contents[key] = rec
        for key, parts in fragments.items():
            check(key not in self.contents, "完整正文后出现多余分片")
            self.contents[key] = join_content(parts)
        roots = [k for k, (_, parent, kind) in self.objects.items() if not parent and kind == 0]
        check(len(roots) == 1, "无法确定工程根目录")
        self.root = roots[0]
        for k, (_, _parent, kind) in self.objects.items():
            if kind == 24:
                self.libraries[k] = string(self.content(k), 24 if self.legacy else 32)[0]
                check(self.libraries[k], "外部库引用为空")

    @property
    def user_libraries(self):
        # The navigator name need not match the .sul file stem.
        return [dict(id=k, name=self.objects[k][0], path=ref) for k, ref in self.libraries.items()]

    def _identity(self):
        self.version = self._attribute(b"Pro!Vers:")
        check(self.version in VERSIONS, f"支持 {', '.join(VERSIONS)}，读到 {self.version}")
        self.plc = self._attribute(b"PLC!Type:")

    def _attribute(self, key):
        values = set(re.findall(re.escape(key) + rb"\0([^\0]{1,256})", self.binary))
        check(len(values) == 1, "文件头缺失或不唯一 " + key.decode())
        return values.pop().decode("ascii")

    def content(self, key):
        check(key in self.contents, f"找不到正文 {key}")
        return self.contents[key].unpack(16)


class GraphicProjectRequired(ValueError):
    """An ordinary editable project cannot represent the SFC body."""


class ProgramIndex(ProjectIndex, ProjectView):
    """Read the navigation tree from its actual directory and binding records."""

    inspection = False

    def __init__(self, binary: bytes):
        super().__init__(binary)
        self.tasks, self.entries, self.sources = {}, {}, {}
        self.ladder_suffixes = {}
        self.addresses = {}
        # GR7 I/O comments use unnamed type-51 declarations. They do not declare variables.
        self.address_comments = []
        self.task_slots = {}
        self.task_details = []
        root = self.root
        for folder, (_, owner, kind) in self.objects.items():
            if self.legacy and (owner == root or owner in self.libraries) and kind == 13:
                self._entry(folder, self.objects[folder][0], kind, self.libraries.get(owner, ""))
            if kind not in (3, 4, 18, 42) or (owner != root and owner not in self.libraries):
                continue
            for key in ids(self.content(folder)):
                check(key in self.objects, f"目录引用的对象不存在 {key}")
                name, parent, typ = self.objects[key]
                check(parent == folder, f"目录引用不一致 {key}")
                if kind == 18:
                    self._task(key, name)
                else:
                    check(typ in KINDS, f"未知对象类型 {typ}")
                    self._entry(key, name, typ, self.libraries.get(owner, ""))
        expected = {k for k, (_, _, t) in self.objects.items() if t in KINDS}
        check(self.entries and set(self.entries) == expected, "存在未解析或未归属的工程对象")

    def _task(self, key, name):
        task, pos = self.content(key), 4
        fields = {}
        for field in ("single", "interval", "priority"):
            fields[field], pos = string(task, pos)
        programs = []
        slots = []
        for i, row in enumerate(ids(task, pos + 4)):
            check(row in self.decls, f"缺少任务记录 {row}")
            rec = self.decls[row]
            check(uint(rec.data, 4) == key and uint(rec.data, 8) == 53, "任务引用不一致")
            value = string(rec.unpack(18))[0]
            if value:
                programs.append(value)
                slots.append((pos + 8 + 4 * i, row, value))
        self.task_details.append(
            dict(
                id=key,
                name=name,
                **fields,
                programs=programs,
                bindings=[dict(id=row, program=value) for _, row, value in slots],
            )
        )
        if programs:
            check(name not in self.tasks, "存在同名任务")
            self.tasks[name] = programs
            self.task_slots[name] = (key, slots)

    def _variables(self, key):
        values = []
        offset = 84 if self.objects[key][2] == 12 and not self.legacy else 4
        for row in ids(self.content(key), offset):
            check(row in self.decls, f"缺少声明记录 {row}")
            rec = self.decls[row]
            typ = uint(rec.data, 8)
            check(uint(rec.data, 4) == key and typ in (50, 51, 52), f"变量归属不符 {row}")
            raw = rec.unpack(18)
            name, p = string(raw)
            p += 4
            if not self.legacy:
                _, p = string(raw, p)  # 7.x declaration GUID
            p += 2
            fields = []
            while p < len(raw):
                field, p = string(raw, p)
                fields.append(field)
            if not name:
                if typ == 51 and len(fields) == 5 and fields[3] and fields[0].strip():
                    self.address_comments.append(
                        dict(address=fields[3], comment=fields[0].strip(), scope=fields[4])
                    )
                continue
            check(len(fields) == {50: 4, 51: 5, 52: 3}[typ], f"未知变量格式 {name}")
            loc = fields[3] if typ == 51 else ""
            values.append(
                dict(
                    id=row,
                    name=name,
                    type=fields[1],
                    initial=fields[2],
                    scope=fields[-1] if typ != 52 else "STRUCT",
                    address=loc,
                    fp=address(loc),
                    comment=fields[0].strip(),
                )
            )
        return values

    def _entry(self, key, name, typ, library):
        check(key not in self.entries, f"对象被重复引用 {key}")
        item = dict(id=key, name=name, kind=KINDS[typ], library=library, editable=False)
        header = key
        if typ in (15, 16, 17):
            data = self.content(key)
            offset = 0 if self.legacy else 84
            check(len(data) >= offset + 8, f"程序记录不完整 {name}")
            header, body = struct.unpack_from("<II", data, offset)
            check(
                header in self.objects
                and body in self.objects
                and self.objects[header][1:] == (key, 11)
                and self.objects[body][1] == key,
                "程序关联不一致",
            )
            body_type = self.objects[body][2]
            if body_type in (5, 8) and not self.inspection:
                raise GraphicProjectRequired(
                    "IL / SFC 请用 inspect_project_structure(path=工程路径) 检查"
                )
            raw = self.content(body)
            if body_type == 8:
                lang = "SFC"
                source = None
            elif body_type == 5:
                lang = "IL"
                source = raw.decode("utf-16le")
            elif body_type == 26:
                source, pos = string(raw)
                check(pos == len(raw) - 1, "未知 ST 结尾")
                lang = "ST"
            else:
                # 7.7.5 newly saved graphical bodies have a one-byte trailer.
                # Untouched 7.7.4 records in an upgraded project can still lack it.
                if len(raw) % 2:
                    check(self.version == PRO775 and raw[-1] in (0, 1), "未知图形本体尾标记")
                    self.ladder_suffixes[key] = raw[-1:]
                    raw = raw[:-1]
                source = raw.decode("utf-16le")
                check(
                    self.objects[body][2] in GRAPHICS
                    and source.strip().startswith("BODY")
                    and source.strip().endswith("END_BODY"),
                    "未知梯形图格式",
                )
                lang = GRAPHICS[self.objects[body][2]]
                item["networks"] = (
                    len(networks(source)) if self.legacy else ladder_count(source, lang, self.version)
                )
            if source is not None:
                check("\0" not in source, "代码含空字符")
                self.sources[key] = source
            item.update(
                language=lang,
                body_id=body,
                header_id=header,
                return_type=string(data, offset + 24)[0] if typ == 17 else "",
                editable=not self.inspection and not library and lang != "LD_GR",
            )
        item["variables"] = self._variables(header)
        self.entries[key] = item


class Project(ProgramIndex):
    def __init__(self, binary: bytes):
        from .configuration import Configuration

        super().__init__(binary)
        self.config = Configuration(self, self.root, self.sysrows)

    def cached_steps(self):
        """Observed single ROM_Download segment, never proof of a build."""
        if not self.plc.startswith("FP-XH ") and not self.config.known_layout:
            return None
        blocks = [
            self.content(k)
            for k, (_, parent, kind) in self.objects.items()
            if kind == 105
            and k in self.contents
            and self.objects.get(parent, ("",))[0] == "ROM_Download"
        ]
        code = [b for b in blocks if len(b) > 4]
        if len(code) == 1 and code[0].startswith(b"\xff" * 4) and len(code[0]) % 2 == 0:
            return (len(code[0]) - 4) // 2
        return None

    def body_order(self, keys):
        # Reproducible allocation even if the client staged edits in a different order.
        check(all(k in self.sources for k in keys), "请选择已有的程序本体")
        return sorted(keys, key=lambda k: self.contents[self.entries[k]["body_id"]].offset)

    def render(self, changes, locations=None, settings=None):
        """Build a copy and retain the original project's version."""
        check(not locations, "二进制工程声明只读")
        output = bytearray(self.binary)
        if settings:
            self.config.write(self, output, settings)
        for key in self.body_order(changes):
            source = changes[key]
            item = self.entries[key]
            if item.get("language") == "LD_GR":
                from .gr7_ladder import allows_device_edit, verify_device_changes

                check(allows_device_edit(self, item), "不可修改此 LD_GR 本体")
                verify_device_changes(self.sources[key], source)
            else:
                check(item["editable"], "外部库和声明只读")
            if item["language"] == "ST":
                raw = source.encode("utf-16le")
                raw = struct.pack("<I", len(raw) // 2) + raw + self.content(item["body_id"])[-1:]
            else:
                ladder_count(source, item["language"], self.version)
                suffix = self.ladder_suffixes.get(key, b"")
                if self.version == PRO775 and "NWTYPEST" in source and not suffix:
                    suffix = b"\0"
                raw = source.encode("utf-16le") + suffix
            self.write_body(output, item, raw)
        return bytes(output)

    def write_body(self, output, item, raw):
        check(len(raw) <= MAX_DATA, "正文过大")
        block = self.contents[item["body_id"]]
        room = block.capacity - 34
        packed = pack_record(raw, room)
        pos = block.offset
        if block.parts or len(packed) > room or len(packed) + 16 > CONTENT_PAGE:
            from .catalog import Catalog

            # Allocate through both indexes, including when another body or a
            # setting has already consumed the tail. Never append a second part.
            try:
                db = Catalog(output)
                payload = block.data[:8] + struct.pack("<iI", -4 - len(packed), len(raw)) + packed
                db.write(6, payload, block)
                output[:] = db.finish()
            except ValueError as exc:
                raise ValueError(
                    f"{item['name']} 压缩后需 {len(packed)} 字节，无法更新正文索引。{exc}"
                ) from exc
            return
        struct.pack_into("<I", output, pos + 6, 16 + len(packed))
        struct.pack_into("<iI", output, pos + 26, -4 - len(packed), len(raw))
        output[pos + 34 : pos + 34 + len(packed)] = packed

    def verify(self, binary, changes, locations=None, settings=None):
        check(not locations, "二进制工程声明只读")
        other = type(self)(binary)
        self.config.verify(other.config, settings or {})
        check(
            binary == self.render(changes, settings=settings)
            and len(binary) >= len(self.binary)
            and other.version == self.version
            and other.entries == expected_entries(self, changes)
            and other.address_comments == self.address_comments
            and other.objects == self.objects
            and other.tasks == {k: (settings or {}).get("task:" + k, v) for k, v in self.tasks.items()}
            and other.sources == self.sources | changes
            and getattr(other, "charts", {}) == getattr(self, "charts", {})
            and other.libraries == self.libraries
            and other.plc == self.plc,
            "保存后复读结果与预期不一致",
        )
        return other.sha256
