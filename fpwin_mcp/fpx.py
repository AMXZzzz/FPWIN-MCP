"""Structural reader for the measured unprotected 16-bit GR7 FPX project layout.

File pointers are absolute big-endian fields. A network contains both a drawing
(section 40) and executable words (section 3). Neither representation is optional.
"""

from __future__ import annotations

import json
import re
import struct
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple

from . import fpx_codec
from .gr7 import HEADER_SIZE as HEADER
from .gr7 import SIGNATURE, valid_payload_size
from .project import check, digest

COMMON = (1, 2, 3, 4, 5, 6, 40, 56, 61, 62, 63, 60, 201, 202, 203, 301)
LAYOUTS = {
    "00c8004a": COMMON + (40960,),
    "00c80046": COMMON + (40960,),
    "00c80047": COMMON + (40960,),
    "00c80048": COMMON + (40960,),
    "00c80049": COMMON + (40960,),
    "006400a5": COMMON + (501, 40960),
    "006400ae": COMMON + (501, 7, 40960),
}
NOTE = "GR7 原生 PB 和网络编号从 1 开始。保留无程序步网络和未知图元。未验证运行行为，变更后应在 GR7 离线复核、转换。"
CELL = struct.Struct(">QBBBBHHHH")
KINDS = {
    0: "space",
    1: "contact",
    2: "latch",
    3: "coil",
    4: "wire",
    5: "continuation_5",
    6: "continuation_6",
    7: "logic_modifier",
    9: "function_field",
    10: "instruction",
    11: "instruction_field",
    12: "instruction_field",
    16: "step_start",
    17: "step_target",
}
PREFIX = {0: "X", 1: "Y", 2: "R", 3: "L", 4: "T", 21: "DT"}
# Section 61 also stores tagged comments. The second field is a sentinel,
# not a device number. No address or runtime semantics are inferred.
SPECIAL_COMMENT_TAGS = {0x020B, 0x0216, 0x0218, 0x0229}
MODES = ("normally_open", "normally_closed", "rising_edge", "falling_edge")
# Inferred from the sampled networks, not a vendor-specified binary encoding.
# Never interpret a word inside a multiword instruction as a stack operation.
STACK_HINTS = {"FF80": "ORS", "FF88": "ANS", "FF90": "PSHS", "FF98": "RDS", "FFA0": "POPS"}
# Only single-word, verified forms. Extended and computed operands are preserved.
BASES = {
    (1, 0, 0): (0x3800, 0x7800, 0xB800),
    (1, 1, 0): (0x5800, 0x9800),
    (1, 0, 1): (0x7000,),
    (1, 0, 2): (0x2900, 0x6900, 0xA900),
    (1, 1, 2): (0x0900, 0x4900, 0x8900),
    (3, 0, 1): (0xD000,),
    (3, 0, 2): (0xC900,),
}


def integer(data, pos, width=2):
    check(0 <= pos <= len(data) - width, "FPX 数值字段被截断")
    return int.from_bytes(data[pos : pos + width], "big")


def _retained_relay(r):
    return (
        r["device_code"] in (0, 1, 2, 3, 4)
        and r["value"] < (1024 if r["device_code"] == 4 else 1600)
        and (r["kind_code"] == 1 or r["device_code"] in (1, 2, 3))
        and r["layout"] == 0x1111
        and not r["flags"]
        and r["kind_code"] in (1, 2, 3)
        and "mode" in r
    )


def addr(device, value):
    if device not in PREFIX:
        return ""
    word, bit = divmod(value, 16)
    return PREFIX[device] + (f"{word or ''}{bit:X}" if device < 4 else str(value))


def bit_address(text):
    m = re.fullmatch(r"([RXY])([1-9][0-9]?)?([0-9A-F])", text.upper())
    check(m, "写入仅支持 X、Y、R 普通位地址，字编号 0 至 99，例如 R0、R1A")
    return "XYR".index(m[1]), int(m[2] or 0) * 16 + int(m[3], 16)


def device_address(text):
    """Address forms shared by the branch compiler and single-cell edits."""
    check(isinstance(text, str), "地址应为字符串")
    upper = text.upper()
    if re.fullmatch(r"T(?:0|[1-9][0-9]{0,3})", upper) and int(upper[1:]) < 1024:
        return 4, int(upper[1:])
    m = re.fullmatch(r"([XYRL])([1-9][0-9]{0,2})?([0-9A-F])", upper)
    check(m, "地址格式错误")
    dev = "XYRL".index(m[1])
    v = int(m[2] or 0) * 16 + int(m[3], 16)
    check(dev == 2 or v < 1600, "X、Y、L 仅支持字编号 0 至 99")
    return dev, v


def read_text(data, pos, end):
    size = integer(data, pos)
    next_pos = pos + 2 + 4 * size
    check(next_pos <= end, "GR7 字符串被截断")
    text = data[pos + 2 : pos + 2 + size * 2].decode("utf-16le")
    return text, next_pos


def encoded_text(text):
    raw = text.encode("utf-16le")
    check(
        len(raw) <= 64 and not any(ord(ch) < 32 for ch in text), "注释最多 32 个 UTF-16 单元，不含控制符"
    )
    return struct.pack(">H", len(raw) // 2) + raw + bytes(len(raw))


def rung(contacts, coil):
    """Generate a single row of 1..9 series contacts with an ordinary internal relay coil."""
    check(1 <= len(contacts) <= 9, "需要 1 至 9 个串联触点")
    fields = []
    words = []
    for i, s in enumerate(contacts):
        inverse = s.startswith("/")
        group, value = bit_address(s.removeprefix("/"))
        check(group == 2, "串联网络只支持 R 内部继电器")
        fields.append(CELL.pack(value, 1, int(inverse), 2, 1, 0, 0x1111, 1, i))
        words.append((0x6900 if i else 0xA900) - (0x2000 if inverse else 0) + value)
    for _ in range(9 - len(fields)):
        fields.append(CELL.pack(0, 4, 0, 0, 1, 0, 0x1111, 65535, 65535))
    group, value = bit_address(coil)
    check(group == 2, "串联网络仅允许 R 线圈")
    fields.append(CELL.pack(value, 3, 0, 2, 1, 0, 0x1111, 1, len(words)))
    words.append(0xC900 + value)
    return b"".join(struct.pack(">H", v) for v in words), b"".join(fields)


class ZeroStartRecord(NamedTuple):
    """Preserve a GR7 upload's stored zero without losing the PB-relative cursor."""

    words: bytes
    grid: bytes
    marker: int


def zero_start_allowed(marker, grid):
    # Measured on an FP-XH upload: retained drawings, empty comments and a
    # blank terminator. Never infer zero start for any executable step.
    return marker == 0x0001 or (marker in (0x0100, 0x0200) and grid == (bytes(16) + b"\xff" * 4) * 10)


@dataclass(frozen=True)
class Network:
    code: int
    grid: int
    words: bytes
    image: bytes
    logical_start: int | None = None

    @property
    def sha(self):
        return digest(self.words + self.image)

    @property
    def count(self):
        return len(self.words) // 2

    @property
    def start(self):
        return self.logical_start if self.logical_start is not None else integer(self.image, 2, 4)

    @property
    def retained_drawing(self):
        if self.count or not (
            self.image[:2] == b"\x02\x01"
            or (self.logical_start is not None and self.image[:2] == b"\x00\x01")
        ):
            return False
        from .fpx_layout import describe_layout

        return describe_layout(self) is not None

    def rows(self, include_wires=True):
        for i, fields in enumerate(CELL.iter_unpack(self.image[12:])):
            value, kind, mode, device, links, flags, layout, size, offset = fields
            if not include_wires and kind in (0, 4):
                continue
            row = dict(
                row=i // 10 + 1,
                column=i % 10 + 1,
                kind=KINDS.get(kind, "unknown"),
                kind_code=kind,
                value=value,
                mode_code=mode,
                device_code=device,
                links=links,
                flags=flags,
                layout=layout,
                step_count=size if size != 65535 else None,
                step_offset=offset if offset != 65535 else None,
                editable=False,
            )
            if kind in (1, 2, 3):
                row.update(operand=addr(device, value), usage="contact" if kind == 1 else "coil")
                if flags and device == 2 and flags in (0x160, 0x1C0, 0x1D0):
                    row["operand"] = f"I{(flags - 0x100) >> 4:X}" + row["operand"]
                if kind == 1 and mode < len(MODES):
                    row["mode"] = MODES[mode]
                elif kind == 2 and mode in (0, 4):
                    row["mode"] = "set" if mode == 0 else "reset"
                elif kind == 2 and mode == 8 and device == 2:
                    row["mode"] = "alternate"
                elif kind == 3 and not mode:
                    row["mode"] = "normal"
                if mnemonic := self.mnemonic(kind, mode, offset, size, flags):
                    row["mnemonic"] = mnemonic
                row["editable"] = self.editable_device(fields) is not None
            elif kind == 9 and mode == 32 and device == 31:
                row.update(instruction="F" + str(value), kind="function")
            elif kind in (9, 11, 12) and mode in (0, 32):
                from .fpx_instructions import field

                if kind == 11 and device in (2, 3, 4) and size != 65535:
                    row.update(operand=f"T{value}", usage="argument")
                elif operand := field(value, device, flags):
                    row.update(operand=operand, usage="argument")
            yield row

    def mnemonic(self, kind, mode, start, size, flags=0):
        """Cross-check a measured contact or output word pattern against its grid mode."""
        if not size or size > 3 or start + size > self.count:
            return None
        first = integer(self.words, 2 * start)
        last = integer(self.words, 2 * (start + size - 1))
        prefix = first & 0xFFF0
        if kind == 2 and size == 3:
            return {(0, 0xF8EE): "SET", (4, 0xF8EF): "RST", (8, 0xF8ED): "ALT"}.get((mode, first))
        if size > 2:
            return None
        if kind == 3 and not mode and last >> 13 == 6 and (size == 1 or prefix == 0xFFF0):
            return "OT"
        if kind != 1 or mode >= len(MODES) or last >> 14 == 3 or bool(last & 0x2000) == (mode == 1):
            return None
        if (
            mode < 2
            and size == 2
            and prefix != 0xFFF0
            and not (flags in (0x1C0, 0x1D0) and first == 0xE80F | (flags - 0x100))
        ):
            return None
        if mode >= 2 and (size != 2 or prefix not in (0xE8E0, 0xE8F0, 0xFFF0)):
            return None
        return ("OR", "AN", "ST")[last >> 14] + ("", "/", "↑", "↓")[mode]

    def editable_device(self, fields):
        from .fpx_instructions import writable_basic

        _, kind, mode, _, _, flags, layout, size, index = fields
        if flags or layout != 0x1111 or self.image[:2] != b"\x02\x00":
            return None
        mnemonic = self.mnemonic(kind, mode, index, size)
        block = mnemonic and writable_basic(fields, mnemonic)
        if (
            block
            and len(block) == size
            and self.words[2 * index : 2 * (index + size)] == struct.pack(f">{size}H", *block)
        ):
            return mnemonic
        return None

    def steps(self, indices):
        """Map a page of 16-bit words to exactly the spans recorded by the GR7 editor."""
        items = {
            i: dict(
                step=self.start + i,
                word=self.words[2 * i : 2 * i + 2].hex().upper(),
                cells=[],
                source="raw",
            )
            for i in indices
        }
        if not items:
            return []
        for cell in self.rows():
            start, size = cell["step_offset"], cell["step_count"]
            if start is None or not size:
                continue
            for i in range(max(start, indices.start), min(start + size, indices.stop)):
                details = {
                    k: cell[k]
                    for k in (
                        "row",
                        "column",
                        "kind",
                        "mode",
                        "operand",
                        "mnemonic",
                        "instruction",
                        "step_count",
                    )
                    if k in cell
                }
                items[i]["cells"].append(dict(word_in_cell=i - start, **details))
                items[i]["source"] = "grid"
        for item in items.values():
            if not item["cells"] and item["word"] in STACK_HINTS:
                item.update(source="inferred_stack", inferred_mnemonic=STACK_HINTS[item["word"]])
        return list(items.values())

    def series(self):
        """Reject branches and noncanonical grid records, even when they look like a simple row."""
        if self.image[:2] != b"\x02\x00" or len(self.image) != 212:
            return None
        raw = self.image[12:]
        if not self.words and raw == (bytes(16) + b"\xff" * 4) * 10:
            return dict(contacts=[], coil="")
        cells = list(CELL.iter_unpack(raw))
        args = []
        for value, kind, mode, dev, *_ in cells[:9]:
            if kind == 4:
                break
            if kind != 1 or mode not in (0, 1) or dev != 2 or value >= 1600:
                return None
            args.append(("/" if mode else "") + addr(2, value))
        if not args or cells[-1][0] >= 1600:
            return None
        dest = addr(2, cells[-1][0])
        if rung(args, dest) == (self.words, raw):
            return dict(contacts=args, coil=dest)
        return None

    def meta(self, n):
        return dict(
            number=n,
            sha256=self.sha,
            start_step=self.start,
            **(dict(stored_start_step=0, zero_start=True) if self.logical_start is not None else {}),
            steps=self.count,
            rows=integer(self.image, 10),
            type_code=self.image[0],
            flag=self.image[1],
            series=self.series(),
        )


def read_networks(buf, c, ce, g, ge, spans):
    """Decode a PB's code and drawing records using the caller's pointer origin."""
    count = integer(buf, c)
    check(
        c + 16 <= ce
        and not any(buf[c + 2 : c + 16])
        and buf[g : g + 32] == b"\x0a" + bytes(31)
        and integer(buf, g + 32) == count,
        "程序区和梯形图区网络数量不一致",
    )
    c += 16
    nets = []
    step = 0
    for start, stop in spans(g + 34, count, ge):
        size = integer(buf, c, 4)
        nxt = c + 16 + 2 * size
        image = buf[start:stop]
        placeholder = bool(
            not size
            and step
            and len(image) >= 212
            and integer(image, 2, 4) == 0
            and zero_start_allowed(integer(image, 0), image[12:])
        )
        check(
            nxt <= ce
            and not any(buf[c + 4 : c + 16])
            and len(image) >= 212
            and len(image) == 12 + 200 * integer(image, 10)
            and (integer(image, 2, 4) == step or placeholder)
            and integer(image, 6, 4) == size,
            "原生程序步、网络位置或网格尺寸不一致",
        )
        net = Network(c, start, buf[c + 16 : nxt], image, step if placeholder else None)
        if placeholder and integer(image, 0) == 0x0001:
            from .fpx_layout import describe_layout

            check(describe_layout(net) is not None, "保留图形含未知图元、连接或无效步号")
        if size:
            for *_, length, idx in CELL.iter_unpack(image[12:]):
                check((length == idx == 65535) or idx + length <= size, "元件的程序步引用越界")
        nets.append(net)
        c = nxt
        step += size
    check(c == ce, "程序步区存在未解析数据")
    return nets


def validate_header(header):
    check(
        len(header) == HEADER and header.startswith(SIGNATURE) and integer(header, 16, 4) == HEADER,
        "FPX 文件头签名或长度异常",
    )
    profile = header[8:12].hex()
    check(
        profile in LAYOUTS and integer(header, 20) == len(LAYOUTS[profile]),
        "未验证的 GR7 机型或文件目录布局",
    )
    check(
        header[12:16] == bytes(4)
        and header[22:362] == bytes(340)
        and header[416:422] == b"\x00\x01" + bytes(4)
        and header[426:] == b"\xff\xff" + bytes(4) + b"\xff" * 16,
        "文件保护标记或头部布局不受支持，仅处理已验证的普通工程",
    )
    return profile


def pad_body(buf, source=None):
    """Retain the input convention on aligned edits. New projects use a full block."""
    pad = -len(buf) % 16
    if not pad and (source is None or source.padding_bytes):
        pad = 16
    buf.extend(bytes(pad))


class Native:
    """Pointers in self.refs are the only absolute addresses relocated on a length change."""

    @classmethod
    def open(cls, raw, provider=None):
        profile = validate_header(raw[:HEADER])
        size = integer(raw, 422, 4)
        check(
            size >= 11 * len(LAYOUTS[profile]) and valid_payload_size(len(raw) - HEADER, size),
            "FPX 文件长度与目录不一致",
        )
        if provider is not None:
            provider.check_header(raw[:HEADER])
        transform = provider.transform if provider is not None else fpx_codec.transform
        payload = transform(raw[HEADER:])
        check(transform(payload, encode=True) == raw[HEADER:], "FPX 容器回编码不一致")
        return cls(raw[:HEADER] + payload, provider)

    def __init__(self, data, provider=None, *, defer_encoding=False):
        self.provider = provider
        self.defer_encoding = defer_encoding
        self.profile = validate_header(data[:HEADER])
        end = HEADER + integer(data, 422, 4)
        check(
            valid_payload_size(len(data) - HEADER, end - HEADER) and not any(data[end:]),
            "正文长度或尾部填充异常",
        )
        self.data = data[:end]
        self.padding_bytes = len(data) - end
        self.read_only_reason = None
        self.refs = {}
        self.sections = {}
        self.programs = []
        self.networks = []
        self.comments = {}
        self.special_comments = {}
        ids = LAYOUTS[self.profile]
        check(end >= HEADER + 11 * len(ids), "FPX 目录被截断")
        starts = []
        for i, k in enumerate(ids):
            pos = HEADER + 11 * i
            check(integer(data, pos) == k and data[pos + 2] == 16, "FPX 目录记录类型异常")
            starts.append(self.ptr(pos + 3))
        check(
            starts[0] == HEADER + 11 * len(ids) and starts == sorted(starts) and starts[-1] < end,
            "FPX 分区越界",
        )
        for i, k in enumerate(ids):
            self.sections[k] = (starts[i], starts[i + 1] if i + 1 < len(ids) else end)
        self.read_programs()
        self.read_other_sections()
        self.read_comments()
        self._last_pb_check = None
        if self.read_only_reason and self.empty_variants():
            self.read_only_reason = "存在启用状态未确认的零步 PB，常规编辑和整机仿真关闭。仅可在其他已启用 PB 上预检 fixed_device 等长改址。"

    def padded_data(self):
        return self.data + bytes(self.padding_bytes)

    @property
    def editable(self):
        return self.read_only_reason is None

    def require_known_flags(self):
        check(self.editable, self.read_only_reason)

    def empty_variants(self):
        """Return unconfirmed PB numbers only if all are blank/comment-only."""
        from .fpx_parallel import EMPTY
        from .fpx_project import _notes, _parts, _record

        unknown = []
        for i, block in enumerate(self.programs):
            if block["enabled"] is not None:
                continue
            if block.get("enable_flags") != [1, 0] or block["steps"]:
                return []
            try:
                comments = _notes(_parts(self, 62)[i], [_record(net) for net in self.networks[i]])
            except ValueError:
                return []
            for n, net in enumerate(self.networks[i]):
                marker = b"\x01\x00" if n in comments else b"\x02\x00"
                if net.image[:2] != marker or net.image[12:] != CELL.pack(*EMPTY) * 10:
                    return []
            unknown.append(i + 1)
        return unknown

    def ptr(self, pos):
        target = integer(self.data, pos, 8)
        check(HEADER <= target < len(self.data), "FPX 指针越界")
        self.refs[pos] = target
        return target

    def spans(self, pos, count, end, gap=0):
        check(0 < count <= 65535 and pos + count * 8 + gap <= end, "FPX 指针表超出分区")
        starts = [self.ptr(pos + 8 * i) for i in range(count)] + [end]
        check(
            starts[0] == pos + count * 8 + gap
            and all(a < b for a, b in zip(starts[:-1], starts[1:], strict=True)),
            "FPX 索引与记录区不一致",
        )
        return list(zip(starts[:-1], starts[1:], strict=True))

    def read_programs(self):
        buf = self.data
        pb, end = self.sections[2]
        n = integer(buf, pb + 39)
        check(1 <= n <= 1024, "程序块数量异常")
        names = self.spans(pb + 41, n, end, 10)
        codes = self.spans(self.sections[3][0], n, self.sections[3][1])
        grids = self.spans(self.sections[40][0], n, self.sections[40][1])
        for i, ((p, e), (c, ce), (g, ge)) in enumerate(zip(names, codes, grids, strict=True), 1):
            labels = []
            for _ in range(3):
                text, p = read_text(buf, p, e)
                labels.append(text)
            check(p + 25 == e, f"PB #{i} 描述记录长度异常")
            check(integer(buf, p + 3) == i, f"PB #{i} 程序块顺序异常")
            flags = (buf[p + 2], buf[p + 6])
            check(
                flags in ((0, 0), (1, 1), (1, 0)) and buf[p + 5] == 1 and not any(buf[p + 7 : e]),
                f"未支持的 PB #{i} 标志或保留字段",
            )
            # Some GR7 files carry (1, 0). The two fields cannot be treated
            # as duplicate enable bits or silently normalized on a rebuild.
            known = flags[0] == flags[1]
            if not known:
                self.read_only_reason = "存在启用状态未确认的 PB，仅支持只读分析，不能改写或整机仿真。"
            nets = read_networks(buf, c, ce, g, ge, self.spans)
            count, step = len(nets), sum(n.count for n in nets)
            self.programs.append(
                dict(
                    object_id=i,
                    name=labels[0],
                    names=labels,
                    enabled=bool(flags[0]) if known else None,
                    **({} if known else {"enable_flags": list(flags)}),
                    networks=count,
                    networks_with_steps=sum(bool(x.count) for x in nets),
                    steps=step,
                )
            )
            self.networks.append(nets)

    def read_other_sections(self):
        size = len(self.programs)
        for k in (60, 62):
            a, b = self.sections[k]
            self.spans(a, size, b)
        a, b = self.sections[63]
        check(self.ptr(a) == a and self.ptr(a + 8) == a + 48, "不支持的局部数据布局")
        self.spans(a + 48, size, b)
        a, b = self.sections[61]
        (self.comment_start, self.comment_end), (local, stop) = self.spans(a, 2, b)
        self.spans(local, size, stop)
        if 501 in self.sections:
            a, b = self.sections[501]
            check(integer(self.data, a, 4) == 3 and b - a == 3512, "未支持的 PMX 子表")
            for i, off in enumerate((40, 104, 508)):
                check(self.ptr(a + 8 + 12 * i) == a + off, "PMX 子表地址异常")

    def read_comments(self):
        b = self.data
        p = self.comment_start
        n = integer(b, p, 4)
        p += 32
        check(n * 14 <= self.comment_end - p, "I/O 注释记录数异常")
        for _ in range(n):
            check(p + 14 <= self.comment_end, "I/O 注释记录被截断")
            tag, device, value = struct.unpack_from(">HHI", b, p)
            if tag == 0xFFFF and device != 0xFFFF:
                table, key = self.comments, (device, value)
            else:
                check(tag in SPECIAL_COMMENT_TAGS and device == 0xFFFF, "未识别的 I/O 注释记录")
                table, key = self.special_comments, (tag, value)
            check(key not in table, "I/O 注释键重复")
            pos = p + 8
            labels = []
            p = pos
            for _ in range(3):
                text, p = read_text(b, p, self.comment_end)
                labels.append(text)
            table[key] = (pos, labels)
        check(p == self.comment_end, "I/O 注释表长度不一致")

    def index(self, name):
        candidates = [i for i, p in enumerate(self.programs) if name.casefold() == p["name"].casefold()]
        if re.fullmatch(r"#[1-9][0-9]{0,3}", name):
            i = int(name[1:]) - 1
            candidates = [i] if i < len(self.programs) else []
        check(len(candidates) == 1, "请指定唯一的 PB 名称或 #序号")
        return candidates[0]

    def select(self, name, number):
        i = self.index(name)
        check(1 <= number <= len(self.networks[i]), "GR7 网络编号越界")
        return self.networks[i][number - 1]

    def summary(self):
        from .fpx_instructions import summary as instruction_summary

        ops = Counter()
        total = Counter()
        mnemonics = Counter()
        stack = Counter()
        coverage = Counter(grid=0, inferred_stack=0, raw=0)
        for nets in self.networks:
            for net in nets:
                bound = bytearray(net.count)
                for row in net.rows():
                    total[row["kind"]] += 1
                    if "instruction" in row:
                        ops[row["instruction"]] += 1
                    if "mnemonic" in row:
                        mnemonics[row["mnemonic"]] += 1
                    start, size = row["step_offset"], row["step_count"]
                    if net.count and start is not None and size:
                        bound[start : start + size] = b"\x01" * size
                coverage["grid"] += bound.count(1)
                for i, used in enumerate(bound):
                    if not used:
                        word = net.words[2 * i : 2 * i + 2].hex().upper()
                        if word in STACK_HINTS:
                            stack[STACK_HINTS[word]] += 1
                            coverage["inferred_stack"] += 1
                        else:
                            coverage["raw"] += 1
        return dict(
            language="FPX",
            program_decoded=True,
            programs=self.programs,
            profile_code=self.profile,
            padding_bytes=self.padding_bytes,
            preserved_empty_pbs=self.empty_variants(),
            read_only_reason=self.read_only_reason,
            total_networks=sum(len(nets) for nets in self.networks),
            zero_start_networks=sum(
                net.logical_start is not None for nets in self.networks for net in nets
            ),
            networks_with_steps=sum(p["networks_with_steps"] for p in self.programs),
            steps=sum(p["steps"] for p in self.programs),
            elements=dict(total),
            instructions=dict(ops),
            mnemonics=dict(mnemonics),
            inferred_stack=dict(stack),
            step_coverage=dict(coverage),
            address_comments=len(self.comments),
            special_comments=len(self.special_comments),
            comment_records=len(self.comments) + len(self.special_comments),
            **instruction_summary(self.networks),
            note=NOTE
            + (self.read_only_reason or "")
            + (
                " 本机 GR7 2.21 无法打开此 ET 机型样本，改写仅通过文件级复核。"
                if self.profile == "006400ae"
                else ""
            ),
        )

    def network(self, name, n, include_wires):
        from .fpx_instructions import decode
        from .fpx_network_edit import redraw_topology
        from .fpx_parallel import recover
        from .fpx_project import network_notes

        net = self.select(name, n)
        rows = list(net.rows(include_wires))
        enabled = self.programs[self.index(name)]["enabled"]
        structural = {
            (op["row"], op["column"]): op
            for op in decode(net)
            if op.get("structural_only") or op["mnemonic"] in ("ALT", "NOT")
        }
        # A single instruction may span several fields. Never advertise its
        # operands as individually writable when their step ranges intersect.
        coverage = [0] * (net.count + 1)
        if net.count:
            for *_, length, start in CELL.iter_unpack(net.image[12:]):
                if length != 65535:
                    coverage[start] += 1
                    coverage[start + length] -= 1
            for i in range(1, net.count):
                coverage[i] += coverage[i - 1]
        for row in rows:
            if op := structural.get((row["row"], row["column"])):
                row.update(
                    mnemonic=op["mnemonic"],
                    operands=op["operands"],
                    structural_only=op.get("structural_only", False),
                )
                if op.get("structural_only"):
                    row["editable"] = False
            if row["editable"]:
                start = row["step_offset"]
                row["editable"] = (
                    self.editable
                    and enabled
                    and all(coverage[i] == 1 for i in range(start, start + row["step_count"]))
                )
            if row.get("operand"):
                device = (
                    4
                    if row["kind_code"] == 11 and row["operand"].startswith("T")
                    else row["device_code"]
                )
                row["comments"] = (
                    self.comments.get((device, row["value"]), (None, []))[1]
                    if row["operand"] == addr(device, row["value"])
                    else []
                )
        topology = recover(net)
        retained = net.retained_drawing
        if retained:
            for r in rows:
                r["drawing_editable"] = self.editable and _retained_relay(r)
        return net.meta(n) | dict(
            name=name,
            enabled=enabled,
            language="FPX",
            includes_wires=include_wires,
            topology=topology,
            retained_drawing=retained,
            redraw_topology=redraw_topology(net) if topology is None else None,
            network_comments=network_notes(self, self.index(name)).get(n)
            if net.image[:2] == b"\x01\x00"
            else None,
        ), rows

    def devices(self, query, usage):
        check(
            usage in ("", "coil", "contact", "argument", "unreferenced"),
            "原生用途可选 contact、coil、argument、unreferenced",
        )
        groups = {}
        for (dev, value), (_, labels) in self.comments.items():
            name = addr(dev, value) or f"#{dev}/{value}"
            groups[name] = (labels, [])
        for pb, nets in zip(self.programs, self.networks, strict=True):
            for n, net in enumerate(nets, 1):
                for r in net.rows(False):
                    if name := r.get("operand"):
                        groups.setdefault(name, ([], []))[1].append(
                            dict(
                                name=pb["name"],
                                object_id=pb["object_id"],
                                network=n,
                                row=r["row"],
                                column=r["column"],
                                usage=r["usage"],
                                has_steps=bool(net.count),
                            )
                        )
        needle = query.strip().upper()
        tagged = {f"#{tag}/65535/{value}": (tag, value) for tag, value in self.special_comments}
        exact = needle in groups or needle in tagged
        matches = []
        for name, (labels, refs) in groups.items():
            if exact:
                if name != needle:
                    continue
            elif needle not in name and not any(needle in label.upper() for label in labels):
                continue
            if usage == "unreferenced" and refs:
                continue
            for ref in refs or [None]:
                if usage in ("", "unreferenced") or (ref and ref["usage"] == usage):
                    matches.append(dict(operand=name, comments=labels, reference=ref))
        if not usage:
            for name, (tag, value) in tagged.items():
                _, labels = self.special_comments[tag, value]
                if name == needle or (
                    not exact and (needle in name or any(needle in label.upper() for label in labels))
                ):
                    matches.append(
                        dict(
                            operand=name,
                            comments=labels,
                            reference=None,
                            comment_key=[tag, 65535, value],
                        )
                    )
        return matches

    def comment_digest(self):
        # GR7 can reorder its I/O table on save. Compare by address, including all languages.
        values = sorted(
            (device, value, labels) for (device, value), (_, labels) in self.comments.items()
        )
        values.extend(
            (tag, 65535, value, labels)
            for (tag, value), (_, labels) in sorted(self.special_comments.items())
        )
        return digest(json.dumps(values, separators=(",", ":")).encode("ascii"))

    def snapshot(self):
        # Remove only relocation fields so untouched sections compare across length changes.
        raw = bytearray(self.data)
        for k in self.refs:
            raw[k : k + 8] = bytes(8)
        return {str(k): digest(raw[a:b]) for k, (a, b) in self.sections.items()}

    def rewrite(self, changes, allowed):
        """Splice validated records, relocate known pointers, reparse and compare other sections."""
        self.require_known_flags()
        return self._rewrite_records(changes, allowed)

    def _rewrite_records(self, changes, allowed):
        raw = bytearray(self.data)
        moves = [(pos + size, len(new) - size) for pos, size, new in changes if len(new) != size]
        for pos, target in self.refs.items():
            delta = sum(shift for end, shift in moves if end <= target)
            if delta:
                struct.pack_into(">Q", raw, pos, target + delta)
        last = len(raw)
        for start, length, new in sorted(changes, reverse=True):
            check(HEADER <= start and start + length <= last, "FPX 修改区间重叠")
            raw[start : start + length] = new
            last = start
        struct.pack_into(">I", raw, 422, len(raw) - HEADER)
        raw[380:398] = datetime.now().strftime("%Y/%m/%d%H:%M:%S").encode("ascii")
        if raw[398:416] in (bytes(18), b"-" * 18):
            raw[398:416] = self.data[380:398]
        pad_body(raw, self)
        new = Native(bytes(raw), self.provider, defer_encoding=self.defer_encoding)
        before, after = self.snapshot(), new.snapshot()
        check({int(k) for k in before if before[k] != after[k]} == allowed, "FPX 修改涉及未预期分区")
        if self.defer_encoding:
            return None, new
        transform = self.provider.transform if self.provider is not None else fpx_codec.transform
        binary = bytes(raw[:HEADER]) + transform(bytes(raw[HEADER:]), encode=True)
        return binary, new

    def edit_network(self, name, n, words, grid):
        from .fpx_motion import check_grid

        i = self.index(name)
        old = self.select(name, n)
        check_grid(self.profile, grid, previous=old.image[12:])
        check(self.programs[i]["enabled"] and old.image[:2] == b"\x02\x00", "仅编辑已启用的普通网络")
        check(old.words != words or old.image[12:] != grid, "网络没有变化")
        size = len(words) // 2
        changes = [
            (old.code, 16 + len(old.words), struct.pack(">I12x", size) + words),
            (old.grid + 6, len(old.image) - 6, struct.pack(">IH", size, len(grid) // 200) + grid),
        ]
        if old.logical_start is not None and size:
            changes.append((old.grid + 2, 4, struct.pack(">I", old.start)))
        if delta := size - old.count:
            for later in self.networks[i][n:]:
                if later.logical_start is not None:
                    continue
                changes.append((later.grid + 2, 4, struct.pack(">I", later.start + delta)))
        binary, new = self.rewrite(changes, {3, 40})
        current = new.select(name, n)
        check(current.words == words and current.image[12:] == grid, "程序步与网格回读不一致")
        for previous, updated in zip(self.networks, new.networks, strict=True):
            for a, b in zip(previous, updated, strict=True):
                if a is not old:
                    # Only the absolute start step can move in a subsequent network.
                    check(
                        a.words == b.words and a.image[:2] == b.image[:2] and a.image[6:] == b.image[6:],
                        "非目标网络发生了变化",
                    )
        return binary, new

    def edit(self, operation, **args):
        self.require_known_flags()
        from .fpx_control import move_mce, remap, renumber
        from .fpx_instructions import copy_network, set_operand
        from .fpx_network_edit import control_splice, patch_network, redraw_retained, splice, transfer
        from .fpx_parallel import replace
        from .fpx_process import redirect
        from .fpx_process import remap as step_map
        from .fpx_project import edit_block
        from .gr7_settings import set_retention, set_serial

        methods = {
            "serial": set_serial,
            "retention": set_retention,
            "drawing_device": Native.set_drawing_device,
            "redraw_retained": redraw_retained,
            "rung": Native.set_rung,
            "device": Native.set_device,
            "comment": Native.set_comment,
            "parallel": replace,
            "splice": splice,
            "control_splice": control_splice,
            "program": edit_block,
            "branches": patch_network,
            "transfer": transfer,
            "operand": set_operand,
            "linked_control": renumber,
            "control_map": remap,
            "step_map": step_map,
            "step_links": redirect,
            "move_mce": move_mce,
            "copy": copy_network,
        }
        check(isinstance(operation, str) and operation in methods, "未知编辑方案")
        return methods[operation](self, **args)

    def set_drawing_device(self, name, number, row, column, address):
        net = self.select(name, number)
        _, cells = self.network(name, number, False)
        target = next((r for r in cells if (r["row"], r["column"]) == (row, column)), None)
        check(target and target.get("drawing_editable"), "仅支持可复原、零步的保留绘图中的普通位")
        device, value = device_address(address)
        check(
            device == target["device_code"] and value < 1600 and value != target["value"],
            "请选择另一个同类普通位地址",
        )
        pos = 12 + ((row - 1) * 10 + column - 1) * CELL.size
        literal = struct.pack(">Q", value)
        raw, other = self.rewrite([(net.grid + pos, 8, literal)], {40})
        actual = other.select(name, number)
        check(
            other.refs == self.refs
            and actual.words == net.words == b""
            and actual.image == net.image[:pos] + literal + net.image[pos + 8 :],
            "保留绘图地址复核失败",
        )
        return (
            raw,
            other,
            dict(
                pb=name,
                network=number,
                row=row,
                column=column,
                before=target["operand"],
                after=addr(device, value),
                drawing_only=True,
                executable_changed=False,
            ),
        )

    def set_rung(self, name, number, contacts, coil):
        before = self.select(name, number).series()
        check(before is not None, "仅替换原生空白行或完全匹配的 R 串联网络")
        code, grid = rung(contacts, coil)
        binary, new = self.edit_network(name, number, code, grid)
        after = new.select(name, number).series()
        check(after is not None, "串联网络复核失败")
        return binary, new, dict(pb=name, network=number, before=before, after=after)

    def set_device(self, name, number, row, column, address, *, preserve_empty=False):
        from .fpx_instructions import decode, matches, writable_basic
        from .fpx_parallel import recover

        net = self.select(name, number)
        check(1 <= row <= integer(net.image, 10) and 1 <= column <= 10, "元件行列越界")
        pos = ((row - 1) * 10 + column - 1) * 20
        fields = CELL.unpack_from(net.image, 12 + pos)
        mnemonic = net.editable_device(fields)
        check(mnemonic, "仅支持已核验的单步或多步触点、线圈")
        if mnemonic == "ALT":
            check(matches(net, decode(net)), "ALT 的条件或网格未核实")
        device, value = device_address(address)
        check(device == fields[3] and value != fields[0], "请选择同一元件类型的其他地址")
        size, idx = fields[-2:]
        block = writable_basic((value, *fields[1:]), mnemonic)
        check(block, "目标地址超出已验证的范围")
        check(
            sum(
                1
                for *_, count, offset in CELL.iter_unpack(net.image[12:])
                if count and offset < idx + size and idx < offset + count
            )
            == 1,
            "元件共享程序步，拒绝局部替换",
        )
        words, grid = bytearray(net.words), bytearray(net.image[12:])
        words[2 * idx : 2 * (idx + size)] = struct.pack(f">{len(block)}H", *block)
        struct.pack_into(">Q", grid, pos, value)
        delta = len(block) - size
        if preserve_empty:
            protected = self.empty_variants()
            check(
                protected and not delta and self.programs[self.index(name)]["enabled"] is True,
                "fixed_device 仅适用于含特殊空块工程的其他启用块，且必须等长",
            )
            check(matches(net, decode(net), step_ladder=True), "原网络未通过逐字重建")
        if delta:
            check(recover(net) is not None, "变更程序步数需要可完整重建的网络")
            struct.pack_into(">H", grid, pos + 16, len(block))
            for i, (*_, offset) in enumerate(CELL.iter_unpack(net.image[12:])):
                if idx < offset < 65535:
                    struct.pack_into(">H", grid, i * CELL.size + 18, offset + delta)
        if preserve_empty:
            # Only the exact value field and the verified span of its instruction
            # can change. No PB metadata, other networks, or pointers are rebuilt.
            edits = [
                (net.grid + 12 + pos, 8, bytes(grid[pos : pos + 8])),
                (net.code + 16 + 2 * idx, 2 * size, bytes(words[2 * idx : 2 * (idx + size)])),
            ]
            binary, new = self._rewrite_records(edits, {3, 40})
            after = new.select(name, number)
            check(
                new.refs == self.refs
                and new.programs == self.programs
                and new.empty_variants() == protected
                and new.padding_bytes == self.padding_bytes
                and after.image == net.image[:12] + grid
                and after.words == words
                and matches(after, decode(after), step_ladder=True),
                "等长改址的程序、网格或 PB 标志回读不一致",
            )
        else:
            binary, new = self.edit_network(name, number, bytes(words), bytes(grid))
        saved = new.select(name, number)
        changed = CELL.unpack_from(saved.image, 12 + pos)
        check(saved.editable_device(changed) == mnemonic and changed[0] == value, "元件指令回读不一致")
        if delta:
            check(recover(saved) is not None, "程序步变更后网格复核失败")
        return (
            binary,
            new,
            dict(
                pb=name,
                network=number,
                row=row,
                column=column,
                before=addr(device, fields[0]),
                after=addr(device, value),
                **(dict(preserved_empty_pbs=protected) if preserve_empty else {}),
            ),
        )

    def set_comment(self, address, comment):
        key = bit_address(address)
        encoded = encoded_text(comment)
        check(comment.strip(), "请填写非空注释")
        if key in self.comments:
            pos, labels = self.comments[key]
            before = labels[0]
            check(before != comment, "注释没有变化")
            changes = [(pos, 2 + 4 * integer(self.data, pos), encoded)]
        else:
            before = None
            # Preserve existing record order. Batches extend a canonical spec in key order.
            insert = self.comment_start + 32
            if self.defer_encoding:
                insert = next(
                    (pos - 8 for k, (pos, _) in self.comments.items() if k > key), self.comment_end
                )
            changes = [
                (
                    self.comment_start,
                    4,
                    struct.pack(">I", len(self.comments) + len(self.special_comments) + 1),
                ),
                (insert, 0, struct.pack(">HHI", 65535, *key) + encoded + bytes(4)),
            ]
        binary, new = self.rewrite(changes, {61})
        expected = {k: texts for k, (_, texts) in self.comments.items()}
        expected[key] = [comment, *expected.get(key, ["", "", ""])[1:]]
        check({k: texts for k, (_, texts) in new.comments.items()} == expected, "注释复核失败")
        check(
            {k: v[1] for k, v in self.special_comments.items()}
            == {k: v[1] for k, v in new.special_comments.items()},
            "特殊注释发生变化",
        )
        return binary, new, dict(address=address, before=before, after=comment)
