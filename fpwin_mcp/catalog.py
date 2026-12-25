"""Pro7 object/declaration/content tables with verified, non-splitting index updates."""

from __future__ import annotations

import re
import struct
from itertools import pairwise

from .project import check, uint
from .slots import FREE, LEAF, PAGE, USED

TABLES = {2: b"SCOBJ_TAB", 4: b"SCDECL_TAB", 6: b"SCCONT_TAB"}
HEADER = USED + struct.pack("<II", 401, 383)
LAYOUT = "Pro7 数据表或索引布局不匹配，不允许新增"
FULL = "新增需要拆分索引页，未写入工程"


def _put(buf, pos, value):
    struct.pack_into("<I", buf, pos, value)


def _key(table, payload):
    return payload[:8] if table == 6 else struct.pack(">I", uint(payload))


class Catalog:
    """Work on a private copy. Never infer a live row from a signature alone."""

    def __init__(self, data):
        self.buf = bytearray(data)
        self.end = uint(data, 8) + 1
        check(uint(data) == len(data) - 1 and uint(data, 12) == PAGE and self.end <= len(data), LAYOUT)
        self.meta, self.pages, self.rows = {}, {}, {}
        spans = []
        for hit in re.finditer(re.escape(HEADER), data):
            start = hit.start() + 18
            meta = start + 255
            if meta + 128 > self.end:
                continue
            table = uint(data, meta + 76)
            if table not in range(2, 8):
                continue
            name = TABLES[table & ~1] + (b".idx" if table % 2 else b".dat")
            check(
                table not in self.meta
                and data.startswith(name + b" ", start)
                and struct.unpack_from("<III", data, meta) == (2029, 0, 2029),
                LAYOUT,
            )
            self.meta[table] = meta
            spans.append((start - 18, meta + 128))
        check(len(self.meta) == 6, LAYOUT)
        for table in TABLES:
            used, free = self._chain(table, spans)
            self._index(table + 1, used, spans)
            if table == 6:
                self._index(table, free, spans)
        spans.sort()
        check(all(b <= c for (_, b), (c, _) in pairwise(spans)), LAYOUT)

    def _chain(self, table, spans):
        data = self.buf
        at = uint(data, self.meta[table] + 16)
        limit = self.end
        live, free = {}, {}
        while at:
            check(0 < at <= limit - 18, LAYOUT)
            tag = data[at : at + 2]
            size, length, kind, prev = struct.unpack_from("<4I", data, at + 2)
            check(kind == table and 18 <= size <= limit - at and length <= size - 18, LAYOUT)
            spans.append((at, at + size))
            if tag == USED:
                check(length >= (8 if table == 6 else 4), LAYOUT)
                payload = bytes(data[at + 18 : at + 26])
                key = _key(table, payload)
                check(key not in live and (table == 6 or uint(payload) <= self.high(table)), LAYOUT)
                live[key] = at
            else:
                check(tag == FREE and length == 0, LAYOUT)
                free[struct.pack(">III", table, size, at)] = None
            limit, at = at, prev
        check(len(free) == uint(data, self.meta[table] + 24), LAYOUT)
        return live, free

    def _page(self, page, table, width, spans, leaf=True):
        b = self.buf
        check(0 < page <= self.end - PAGE and page % PAGE == 0, LAYOUT)
        link = 0xFFFFFFFF if table == 6 else 0
        check(
            b[page : page + 18] == USED + struct.pack("<4I", PAGE, PAGE - 18, table, link)
            and b[page + 30 : page + 36] == (LEAF if leaf else bytes(6)),
            LAYOUT,
        )
        count, size = struct.unpack_from("<HH", b, page + 26)
        check(size == count * width and size <= PAGE - 36, LAYOUT)
        spans.append((page, page + PAGE))
        return [bytes(b[i : i + width]) for i in range(page + 36, page + 36 + size, width)]

    def _index(self, table, expected, spans):
        b, m = self.buf, self.meta[table]
        root, first = uint(b, m + 28), uint(b, m + 72)
        width = 12 if table >= 6 else 8
        check(uint(b, m + 24) == len(expected), LAYOUT)
        if not first and table == 6:
            check(not root and not expected, LAYOUT)
            return
        check(root and first, LAYOUT)
        if root == first:
            children = [(first, b"\xff" * (width - 4))]
        else:
            check(table != 6, LAYOUT)
            root_rows = self._page(root - 18, table, width, spans, False)
            children = [(uint(row), row[4:]) for row in root_rows]
            check(
                children and children[0][0] == first and children[-1][1] == b"\xff" * (width - 4), LAYOUT
            )
        prev, lower = 0, b""
        self.pages[table] = []
        self.rows[table] = {}
        for i, (ptr, upper) in enumerate(children):
            page = ptr - 18
            entries = self._page(page, table, width, spans)
            nxt = children[i + 1][0] if i + 1 < len(children) else 0
            check(uint(b, ptr) == nxt and uint(b, ptr + 4) == prev and lower < upper, LAYOUT)
            for row in entries:
                key = row if table == 6 else row[4:]
                check(lower < key and (table == 6 or key <= upper) and key in expected, LAYOUT)
                check(table == 6 or uint(row) == expected[key], LAYOUT)
                self.rows[table][key] = page
                lower = key
            self.pages[table].append((page, upper))
            prev, lower = ptr, upper
        check(len(self.rows[table]) == len(expected), LAYOUT)

    def _entry(self, table, key, offset=None, replace=False):
        check(table in self.pages, "正文扩容需要已有的空闲页索引")
        page = next(p for p, upper in self.pages[table] if table == 6 or key <= upper)
        data = self.buf
        count, size = struct.unpack_from("<HH", data, page + 26)
        prefix = 0 if table == 6 else 4
        width = prefix + len(key)
        start = page + 36
        rows = [bytes(data[j : j + width]) for j in range(start, start + size, width)]
        entry = key if table == 6 else struct.pack("<I", offset) + key
        if replace:
            check(self.rows[table].get(key) == page, LAYOUT)
            index = next(i for i, row in enumerate(rows) if row[prefix:] == key)
            rows[index] = entry
        else:
            check(key not in self.rows[table], LAYOUT)
            check(size + width <= PAGE - 36, FULL)
            rows.append(entry)
            rows.sort(key=lambda row: row[prefix:])
            self.rows[table][key] = page
            struct.pack_into("<HH", data, page + 26, count + 1, size + width)
            self._increment(table, 24)
        data[start : start + width * len(rows)] = b"".join(rows)

    def _increment(self, table, field):
        pos = self.meta[table] + field
        check(uint(self.buf, pos) < 0x7FFFFFFE, LAYOUT)
        _put(self.buf, pos, uint(self.buf, pos) + 1)

    def high(self, table):
        return uint(self.buf, self.meta[table] + 20)

    def move_system(self, old, raw, packed):
        """Keep the declaration key and file size. Merge the old slot into its predecessor."""
        buf, pos = self.buf, old.offset
        prev = uint(buf, pos + 14)
        size = uint(buf, pos + 2)
        check(
            buf[pos : pos + 2] == USED
            and uint(buf, pos + 10) == 4
            and uint(old.data, 8) == 61
            and buf[pos + 18 : pos + 18 + len(old.data)] == old.data
            and 0 < prev < pos
            and buf[prev : prev + 2] == USED
            and prev + uint(buf, prev + 2) == pos,
            LAYOUT,
        )
        tail = self.meta[4] + 16
        cursor = uint(buf, tail)
        child = None
        while cursor and cursor != pos:
            child, cursor = cursor, uint(buf, cursor + 14)
        check(cursor == pos, LAYOUT)
        payload = old.data[:14] + struct.pack("<I", len(raw)) + packed
        length = 18 + len(payload)
        at = self.end
        check(buf[at : at + length] == b"\xff" * length, "工程尾部预留空间不足")
        _put(buf, prev + 2, pos + size - prev)
        _put(buf, child + 14 if child else tail, prev)
        buf[pos : pos + size] = bytes(size)
        buf[at : at + length] = (
            USED + struct.pack("<4I", length, len(payload), 4, uint(buf, tail)) + payload
        )
        _put(buf, tail, at)
        self._entry(5, _key(4, payload), at, True)
        self.end += length
        _put(buf, 8, self.end - 1)

    def write(self, table, payload, old=None):
        """Append once per new key or replace a known, indexed whole content row."""
        data = self.buf
        size = 18 + len(payload)
        key = _key(table, payload)
        if old is not None:
            check(table == 6 and uint(payload, 4) == 0, LAYOUT)
            at = old.offset
            page = self.rows[7].get(key)
            check(
                page
                and data[at : at + 14] == USED + struct.pack("<3I", old.capacity, len(old.data), 6)
                and data[at + 18 : at + 18 + len(old.data)] == old.data
                and key == old.data[:8],
                LAYOUT,
            )
            if size <= old.capacity:
                _put(data, at + 6, len(payload))
                data[at + 18 : at + old.capacity] = payload.ljust(old.capacity - 18, b"\0")
                return
            data[at : at + 2] = FREE
            _put(data, at + 6, 0)
            self._entry(6, struct.pack(">III", 6, old.capacity, at))
        elif table != 6:
            check(uint(payload) == self.high(table) + 1, LAYOUT)
        at = self.end
        end = at + size
        check(end <= 64 * 1024 * 1024 and data[at:end] == b"\xff" * (min(end, len(data)) - at), LAYOUT)
        if end > len(data):
            data.extend(b"\xff" * (((end + 32767) // 32768) * 32768 - len(data)))
            _put(data, 0, len(data) - 1)
        tail = self.meta[table] + 16
        data[at:end] = USED + struct.pack("<4I", size, len(payload), table, uint(data, tail)) + payload
        _put(data, tail, at)
        self._increment(table, 20)
        self._entry(table + 1, key, at, old is not None)
        self.end = end
        _put(data, 8, end - 1)

    def finish(self):
        result = bytes(self.buf)
        Catalog(result)
        return result
