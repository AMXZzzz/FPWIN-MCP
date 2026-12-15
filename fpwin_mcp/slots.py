"""Reuse a preallocated Pro7 declaration slot without growing files or splitting index pages.

Only the measured table 4 free-space leaf and table 5 row pointer are changed.
Entry counts, high keys, links to other pages and physical record boundaries stay fixed.
"""

from __future__ import annotations

import struct
from itertools import pairwise

from .project import Record, check, records, uint

PAGE = 2048
LEAF = b"\0\0\0\0\0\1"
FREE = b"\xfc\xfc"
USED = b"\xfa\xfa"


def _leaves(data):
    for pos in range(0, len(data) - PAGE + 1, PAGE):
        if data[pos : pos + 6] != b"\xfa\xfa\x00\x08\x00\x00":
            continue
        if uint(data, pos + 6) != PAGE - 18 or data[pos + 30 : pos + 36] != LEAF:
            continue
        table = uint(data, pos + 10)
        count, used = struct.unpack_from("<HH", data, pos + 26)
        if not count or used > PAGE - 36:
            continue
        if (
            table == 4
            and used == 12 * count
            and uint(data, pos + 14) == 0xFFFFFFFF
            and not uint(data, pos + 22)
        ):
            yield table, pos + 36, count
        if table == 5 and used == 8 * count:
            yield table, pos + 36, count


class RowSpace:
    """Validated index snapshot. A caller copies the free list for each new draft."""

    def __init__(self, data, rows):
        self.pointers = {}
        self.free = []
        self.start = None
        self.rows = rows
        size = 0
        for table, start, count in _leaves(data):
            if table == 4:
                if self.start is not None:
                    return
                self.start = start
                size = count * 12
                continue
            for i in range(start, start + count * 8, 8):
                key = struct.unpack_from(">I", data, i + 4)[0]
                if key in rows:
                    if key in self.pointers or rows[key].offset != uint(data, i):
                        return
                    self.pointers[key] = i
        if self.start is None or len(self.pointers) != len(rows):
            return
        entries = list(struct.iter_unpack(">III", data[self.start : self.start + size]))
        if entries != sorted(entries):
            return
        spans = [(r.offset, r.offset + r.capacity) for _, r in records(data)]
        for table, length, offset in entries:
            if (
                table != 4
                or length < 36
                or offset + length > len(data)
                or data[offset : offset + 14] != FREE + struct.pack("<III", length, 0, 4)
            ):
                return
            prev = uint(data, offset + 14)
            if prev and data[prev : prev + 2] not in (USED, FREE):
                return
            spans.append((offset, offset + length))
        # Index pages are not regular user records and must never serve as storage.
        spans.extend((s - 36, s - 36 + PAGE) for _, s, _ in _leaves(data))
        spans.sort()
        if any(v[1] > w[0] for v, w in pairwise(spans)):
            return
        self.free = entries

    def candidate(self, key, required, free):
        if not free or key not in self.pointers:
            return None
        old = self.rows[key]
        if (4, old.capacity, old.offset) >= free[-1]:
            return None
        # Keep the last entry intact. The parent page may use it as a separator.
        return next((slot for slot in free[:-1] if slot[1] >= required), None)

    def move(self, buffer, key, required, free):
        slot = self.candidate(key, required, free)
        if slot is None:
            return None
        _, capacity, offset = slot
        old = self.rows[key]
        pos = old.offset
        pointer = self.pointers[key]
        check(
            buffer[offset : offset + 14] == FREE + struct.pack("<III", capacity, 0, 4)
            and buffer[pos : pos + 14] == USED + struct.pack("<III", old.capacity, len(old.data), 4)
            and buffer[pos + 18 : pos + 18 + len(old.data)] == old.data
            and uint(buffer, pointer) == pos
            and struct.unpack_from(">I", buffer, pointer + 4)[0] == key,
            "系统记录或索引与原始快照不符",
        )
        free.remove(slot)
        free.append((4, old.capacity, pos))
        free.sort()
        for i, entry in enumerate(free):
            struct.pack_into(">III", buffer, self.start + 12 * i, *entry)
        struct.pack_into("<I", buffer, pointer, offset)
        buffer[pos : pos + 2] = FREE
        struct.pack_into("<I", buffer, pos + 6, 0)
        buffer[offset : offset + 2] = USED
        buffer[offset + 18 : offset + 36] = old.data[:18]
        return Record(offset, capacity, old.data)
