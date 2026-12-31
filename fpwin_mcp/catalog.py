"""Pro7 object/declaration/content tables with verified leaf pages and two-level indexes."""

from __future__ import annotations

import re
import struct
from itertools import pairwise

from .project import CONTENT_PAGE, check, uint
from .slots import FREE, LEAF, PAGE, USED

TABLES = {2: b"SCOBJ_TAB", 4: b"SCDECL_TAB", 6: b"SCCONT_TAB"}
HEADER = USED + struct.pack("<II", 401, 383)
LAYOUT = "Pro7 数据表或索引布局不匹配，不允许新增"
FULL = "原生索引超出已验证的两层容量，未写入工程"


def _put(buf, pos, value):
    struct.pack_into("<I", buf, pos, value)


def _key(table, payload):
    # Content indexes store the ID in little endian, then a big-endian fragment ordinal.
    if table == 6:
        return payload[:4] + struct.pack(">I", uint(payload, 4))
    return struct.pack(">I", uint(payload))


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
                and struct.unpack_from("<III", data, meta)
                in ((2029, 0, 2029), (0xFFFFFFFF, 0, 0xFFFFFFFF)),
                LAYOUT,
            )
            self.meta[table] = meta
            spans.append((start - 18, meta + 128))
        check(len(self.meta) == 6, LAYOUT)
        for table in TABLES:
            used, free = self._chain(table, spans)
            self._index(table + 1, used, spans)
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
        link = 0xFFFFFFFF if not table % 2 else 0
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
        free_index = table % 2 == 0
        width = 12 if table == 7 or free_index else 8
        check(uint(b, m + 24) == len(expected), LAYOUT)
        if not first and free_index:
            check(not root and not expected, LAYOUT)
            return
        check(root and first, LAYOUT)
        key_size = width if free_index else width - 4
        if root == first:
            children = [(first, b"\xff" * key_size)]
        else:
            root_rows = self._page(root - 18, table, key_size + 4, spans, False)
            children = [(uint(row), row[4:]) for row in root_rows]
            check(children and children[0][0] == first and children[-1][1] == b"\xff" * key_size, LAYOUT)
        prev, lower = 0, b""
        self.pages[table] = []
        self.rows[table] = {}
        for i, (ptr, upper) in enumerate(children):
            page = ptr - 18
            entries = self._page(page, table, width, spans)
            nxt = children[i + 1][0] if i + 1 < len(children) else 0
            check(uint(b, ptr) == nxt and uint(b, ptr + 4) == prev and lower < upper, LAYOUT)
            for row in entries:
                key = row if free_index else row[4:]
                check(lower < key <= upper and key in expected, LAYOUT)
                check(free_index or uint(row) == expected[key], LAYOUT)
                self.rows[table][key] = page
                lower = key
            self.pages[table].append((page, upper))
            prev, lower = ptr, upper
        check(len(self.rows[table]) == len(expected), LAYOUT)

    def _entry(self, table, key, offset=None, replace=False):
        check(table in self.pages, "正文扩容需要已有的空闲页索引")
        free_index = table % 2 == 0
        page = next(p for p, upper in self.pages[table] if key <= upper)
        data = self.buf
        count, size = struct.unpack_from("<HH", data, page + 26)
        prefix = 0 if free_index else 4
        width = prefix + len(key)
        start = page + 36
        rows = [bytes(data[j : j + width]) for j in range(start, start + size, width)]
        entry = key if free_index else struct.pack("<I", offset) + key
        if replace:
            check(self.rows[table].get(key) == page, LAYOUT)
            index = next(i for i, row in enumerate(rows) if row[prefix:] == key)
            rows[index] = entry
        else:
            check(key not in self.rows[table], LAYOUT)
            rows.append(entry)
            rows.sort(key=lambda row: row[prefix:])
            self._increment(table, 24)
            if size + width > PAGE - 36 - width:
                self._split(table, page, rows, prefix)
                return
            self.rows[table][key] = page
            struct.pack_into("<HH", data, page + 26, count + 1, size + width)
        data[start : start + width * len(rows)] = b"".join(rows)

    def _new_page(self, table, leaf=True):
        pos = (self.end + PAGE - 1) // PAGE * PAGE
        self._reserve(pos + PAGE)
        link = 0 if table % 2 else 0xFFFFFFFF
        header = USED + struct.pack("<4I", PAGE, PAGE - 18, table, link) + bytes(12)
        self.buf[pos : pos + PAGE] = (header + (LEAF if leaf else bytes(6))).ljust(PAGE, b"\0")
        self.end = pos + PAGE
        _put(self.buf, 8, self.end - 1)
        return pos

    def _split(self, table, page, rows, prefix):
        """Split one sorted leaf, retaining the original high key on the right."""
        pages = self.pages[table]
        key_size = len(rows[0]) - prefix
        root_size = key_size + 4
        check((len(pages) + 1) * root_size <= PAGE - 36, FULL)
        i = next(j for j, (p, _) in enumerate(pages) if p == page)
        high = pages[i][1]
        mid = len(rows) // 2
        low = rows[mid - 1][prefix:]
        meta = self.meta[table]
        buf = self.buf
        root = uint(buf, meta + 28) - 18
        if len(pages) == 1:
            check(root == page, LAYOUT)
            root = self._new_page(table, False)
            _put(buf, meta + 28, root + 18)
        right = self._new_page(table)
        nxt = uint(buf, page + 18)
        _put(buf, page + 18, right + 18)
        _put(buf, right + 18, nxt)
        _put(buf, right + 22, page + 18)
        if nxt:
            _put(buf, nxt + 4, right + 18)
        pages[i : i + 1] = [(page, low), (right, high)]
        for dest, upper, batch in ((page, low, rows[:mid]), (right, high, rows[mid:])):
            payload = b"".join(batch)
            struct.pack_into("<HH", buf, dest + 26, len(batch), len(payload))
            buf[dest + 36 : dest + PAGE] = payload.ljust(PAGE - 36, b"\0")
            marker = dest + 36 + prefix + ((PAGE - 36) // len(rows[0]) - 1) * len(rows[0])
            buf[marker : marker + key_size] = upper
            for row in batch:
                self.rows[table][row[prefix:]] = dest
        contents = b"".join(struct.pack("<I", pos + 18) + bound for pos, bound in pages)
        struct.pack_into("<HH", buf, root + 26, len(pages), len(contents))
        buf[root + 36 : root + PAGE] = contents.ljust(PAGE - 36, b"\0")

    def _rebalance_declarations(self):
        """Keep the existing leaves and links after removing an entire block of CPU defaults."""
        data, pages = self.buf, self.pages[5]
        root = uint(data, self.meta[5] + 28) - 18
        check(len(pages) > 1 and len(self.rows[5]) >= len(pages), "移除记录将产生空索引页")
        check(struct.unpack_from("<HH", data, root + 26) == (len(pages), 8 * len(pages)), LAYOUT)
        rows = []
        for page, _ in pages:
            count, size = struct.unpack_from("<HH", data, page + 26)
            check(size == count * 8, LAYOUT)
            start = page + 36
            rows.extend(bytes(data[i : i + 8]) for i in range(start, start + size, 8))
        check([entry[4:] for entry in rows] == sorted(self.rows[5]), LAYOUT)
        # The last cell is the upper bound, excluded from the live row count.
        capacity = (PAGE - 36) // 8 - 1
        for i, (page, _) in enumerate(pages):
            part = rows[i * len(rows) // len(pages) : (i + 1) * len(rows) // len(pages)]
            check(0 < len(part) <= capacity, LAYOUT)
            high = part[-1][4:] if i + 1 < len(pages) else b"\xff" * 4
            start = page + 36
            struct.pack_into("<HH", data, page + 26, len(part), 8 * len(part))
            data[start : start + 8 * capacity] = b"".join(part).ljust(8 * capacity, b"\0")
            struct.pack_into("<I4s", data, start + 8 * capacity, 0, high)
            struct.pack_into("<I4s", data, root + 36 + i * 8, page + 18, high)
            pages[i] = (page, high)
            for entry in part:
                self.rows[5][entry[4:]] = page

    def _create_free_index(self, table):
        """Allocate a leaf for the native free-slot list of a data table."""
        meta = self.meta[table]
        check(
            table in TABLES
            and table not in self.pages
            and not uint(self.buf, meta + 24)
            and not uint(self.buf, meta + 28)
            and not uint(self.buf, meta + 72),
            LAYOUT,
        )
        pos = self._new_page(table)
        # c-tree searches for reusable space past the last actual slot.
        # The final key-sized cell is the page's upper bound, not a live row.
        # A zero sentinel causes the IDE to follow the null right link (#237).
        high = pos + 36 + ((PAGE - 36) // 12 - 1) * 12
        self.buf[high : high + 12] = b"\xff" * 12
        for i in (28, 72):
            _put(self.buf, meta + i, pos + 18)
        self.pages[table] = [(pos, b"\xff" * 12)]
        self.rows[table] = {}

    def retire(self, table, old):
        """Remove the entire logical record, including trailing content fragments."""
        if table == 6 and old.parts:
            for part in reversed(old.parts):
                self._retire(table, part)
            return
        self._retire(table, old)

    def _retire(self, table, old):
        check(
            (table == 2 and uint(old.data, 8) in (6, 7, 11, 12, 14, 15, 16, 17, 25, 26, 27, 31, 32))
            or (table == 4 and uint(old.data, 8) in (50, 51, 52, 53, 61))
            or table == 6,
            LAYOUT,
        )
        data, at = self.buf, old.offset
        key = _key(table, old.data)
        index = table + 1
        page = self.rows[index].get(key)
        check(
            page
            and data[at : at + 14] == USED + struct.pack("<3I", old.capacity, len(old.data), table)
            and data[at + 18 : at + 18 + len(old.data)] == old.data,
            LAYOUT,
        )
        count, size = struct.unpack_from("<HH", data, page + 26)
        start = page + 36
        width = len(key) + 4
        rows = [bytes(data[i : i + width]) for i in range(start, start + size, width)]
        entry = struct.pack("<I", at) + key
        check(rows.count(entry) == 1, LAYOUT)
        check(count > 1 or (table == 4 and uint(old.data, 8) == 61), "移除记录将产生空索引页")
        rows.remove(entry)
        data[start : start + size] = b"".join(rows) + bytes(width)
        struct.pack_into("<HH", data, page + 26, count - 1, size - width)
        pos = self.meta[index] + 24
        _put(data, pos, uint(data, pos) - 1)
        del self.rows[index][key]
        if count == 1:
            self._rebalance_declarations()
        self._free(table, old)

    def _free(self, table, old):
        """Preserve the row's predecessor link and index its capacity for Pro7 reuse."""
        if table not in self.pages:
            self._create_free_index(table)
        data, at = self.buf, old.offset
        data[at : at + 2] = FREE
        _put(data, at + 6, 0)
        data[at + 18 : at + old.capacity] = bytes(old.capacity - 18)
        self._entry(table, struct.pack(">III", table, old.capacity, at))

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

    def replace_variable(self, old, raw):
        check(uint(old.data, 8) in (50, 51, 52, 53), LAYOUT)
        self.replace_declaration(old, raw)

    def replace_declaration(self, old, raw):
        """Preserve declaration identity and reindex a growing variable in the private buffer."""
        from .project import pack_record

        buf, at = self.buf, old.offset
        key = _key(4, old.data)
        check(
            uint(old.data, 8) in (50, 51, 52, 53, 61)
            and key in self.rows[5]
            and buf[at : at + 14] == USED + struct.pack("<3I", old.capacity, len(old.data), 4)
            and buf[at + 18 : at + 18 + len(old.data)] == old.data,
            LAYOUT,
        )
        payload = old.data[:14] + struct.pack("<I", len(raw)) + pack_record(raw, old.capacity - 36)
        size = len(payload) + 18
        if size <= old.capacity:
            _put(buf, at + 6, len(payload))
            buf[at + 18 : at + old.capacity] = payload.ljust(old.capacity - 18, b"\0")
            return
        tail = self.meta[4] + 16
        self._free(4, old)
        dest = self.end
        self._reserve(dest + size)
        buf[dest : dest + size] = (
            USED + struct.pack("<4I", size, len(payload), 4, uint(buf, tail)) + payload
        )
        _put(buf, tail, dest)
        self.end += size
        _put(buf, 8, self.end - 1)
        self._entry(5, key, dest, True)

    def replace_object(self, old, name, *, csv_rehearsal=False):
        """Keep the object identity, parent, type and attributes when extending its name."""
        from .project import string

        kinds = (13,) if csv_rehearsal else (12, 15, 16, 17)
        check(string(old.data, 23)[1] == len(old.data) and uint(old.data, 8) in kinds, LAYOUT)
        encoded = name.encode("utf-16le")
        payload = old.data[:23] + struct.pack("<I", len(encoded) // 2) + encoded
        buf, at = self.buf, old.offset
        key = _key(2, old.data)
        check(
            key in self.rows[3]
            and buf[at : at + 14] == USED + struct.pack("<3I", old.capacity, len(old.data), 2)
            and buf[at + 18 : at + 18 + len(old.data)] == old.data,
            LAYOUT,
        )
        if len(payload) + 18 <= old.capacity:
            _put(buf, at + 6, len(payload))
            buf[at + 18 : at + old.capacity] = payload.ljust(old.capacity - 18, bytes(1))
            return
        self._free(2, old)
        tail = self.meta[2] + 16
        size = len(payload) + 18
        dest = self.end
        self._reserve(dest + size)
        buf[dest : dest + size] = (
            USED + struct.pack("<4I", size, len(payload), 2, uint(buf, tail)) + payload
        )
        _put(buf, tail, dest)
        self.end += size
        _put(buf, 8, self.end - 1)
        self._entry(3, key, dest, True)

    def _reserve(self, end):
        data, at = self.buf, self.end
        check(end <= 64 * 1024 * 1024 and data[at:end] == b"\xff" * (min(end, len(data)) - at), LAYOUT)
        if end > len(data):
            data.extend(b"\xff" * (((end + 32767) // 32768) * 32768 - len(data)))
            _put(data, 0, len(data) - 1)

    def _reuse_slot(self, table, payload):
        size = 18 + len(payload)
        choices = (
            key for key in sorted(self.rows.get(table, {})) if struct.unpack(">III", key)[1] >= size
        )
        key = next(choices, None)
        if key is None:
            return False
        t, capacity, at = struct.unpack(">III", key)
        data = self.buf
        check(t == table and data[at : at + 14] == FREE + struct.pack("<3I", capacity, 0, table), LAYOUT)
        page = self.rows[table].pop(key)
        count, total = struct.unpack_from("<HH", data, page + 26)
        start = page + 36
        entries = [bytes(data[i : i + 12]) for i in range(start, start + total, 12)]
        check(entries.count(key) == 1, LAYOUT)
        entries.remove(key)
        data[start : start + total] = b"".join(entries) + bytes(12)
        struct.pack_into("<HH", data, page + 26, count - 1, total - 12)
        pos = self.meta[table] + 24
        _put(data, pos, uint(data, pos) - 1)
        data[at : at + 2] = USED
        _put(data, at + 6, len(payload))
        data[at + 18 : at + capacity] = payload.ljust(capacity - 18, bytes(1))
        self._increment(table, 20)
        self._entry(table + 1, _key(table, payload), at)
        return True

    def write(self, table, payload, old=None, *, reuse=False):
        """Index all parts of an SCCONT payload. Retire stale tails when shrinking."""
        if table == 6:
            check(not uint(payload, 4), LAYOUT)
            prior = old.parts if old and old.parts else (old,) if old else ()
            width = CONTENT_PAGE - 8
            count = (len(payload) - 8 + width - 1) // width
            check(count >= 1, LAYOUT)
            for i in range(count):
                part = payload[:4] + struct.pack("<I", i) + payload[8 + i * width : 8 + (i + 1) * width]
                self._write_row(table, part, prior[i] if i < len(prior) else None)
            for extra in reversed(prior[count:]):
                self._retire(table, extra)
            return
        self._write_row(table, payload, old, reuse=reuse)

    def _write_row(self, table, payload, old=None, *, reuse=False):
        data = self.buf
        size = 18 + len(payload)
        key = _key(table, payload)
        if old is not None:
            check(table == 6, LAYOUT)
            at = old.offset
            page = self.rows[7].get(key)
            check(
                page
                and data[at : at + 14] == USED + struct.pack("<3I", old.capacity, len(old.data), 6)
                and data[at + 18 : at + 18 + len(old.data)] == old.data
                and key == _key(table, old.data),
                LAYOUT,
            )
            if size <= old.capacity:
                _put(data, at + 6, len(payload))
                data[at + 18 : at + old.capacity] = payload.ljust(old.capacity - 18, b"\0")
                return
            self._free(6, old)
        elif table != 6:
            check(uint(payload) == self.high(table) + 1, LAYOUT)
            if reuse and self._reuse_slot(table, payload):
                return
        at = self.end
        end = at + size
        self._reserve(end)
        tail = self.meta[table] + 16
        data[at:end] = USED + struct.pack("<4I", size, len(payload), table, uint(data, tail)) + payload
        _put(data, tail, at)
        self._increment(table, 20)
        self.end = end
        _put(data, 8, end - 1)
        self._entry(table + 1, key, at, old is not None)

    def finish(self):
        result = bytes(self.buf)
        Catalog(result)
        return result
