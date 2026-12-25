"""Reuse preallocated Pro7 space without growing files or splitting index pages.

Table 4 system rows reuse a free slot via table 5. Table 6 program bodies can
use the preallocated tail via table 7. Both paths keep the page counts and keys.
"""

from __future__ import annotations

import struct
from itertools import pairwise

from .project import Record, check, records, uint

PAGE = 2048
LEAF = b"\0\0\0\0\0\1"
FREE = b"\xfc\xfc"
USED = b"\xfa\xfa"


def grow_body(data, old, required):
    """Move a 7.7.5 content row into the existing FF tail, without creating free/index entries.

    Table 6 has a backward physical chain and a table 7 index of (offset, id, part).
    Absorb the old row as padding of the preceding contiguous live row. Refuse fragmented
    layouts, split bodies and unknown allocation metadata rather than guessing pointers.
    """
    end = uint(data, 8) + 1
    pos = old.offset
    header = 9 * PAGE + 18
    last_ptr = header + 255 + 16
    error = "正文原槽不足，未找到可安全复用的 Pro7 正文索引及预留空间"
    check(
        uint(data) == len(data) - 1
        and end <= len(data)
        and old.capacity >= 34
        and required > old.capacity
        and data[header : header + 14] == b"SCCONT_TAB.dat"
        and data[header + 255 : header + 267] == struct.pack("<III", 2029, 0, 2029)
        and data[pos : pos + 14] == USED + struct.pack("<III", old.capacity, len(old.data), 6)
        and data[pos + 18 : pos + 18 + len(old.data)] == old.data,
        error,
    )
    tail = uint(data, last_ptr)
    next_pos = None
    limit = end
    cursor = tail
    while cursor:
        check(
            0 < cursor <= limit - 18
            and data[cursor : cursor + 2] in (USED, FREE)
            and uint(data, cursor + 10) == 6
            and 18 <= uint(data, cursor + 2) <= limit - cursor,
            error,
        )
        if cursor == pos:
            break
        next_pos = limit = cursor
        cursor = uint(data, cursor + 14)
    check(cursor == pos and tail + uint(data, tail + 2) == end, error)
    target = pos if tail == pos else end
    check(
        target + required <= len(data)
        and data[end : target + required] == b"\xff" * (target + required - end),
        error,
    )
    pointers = []
    for page in range(0, len(data) - PAGE + 1, PAGE):
        if data[page : page + 18] != USED + struct.pack("<IIII", PAGE, PAGE - 18, 7, 0):
            continue
        count, size = struct.unpack_from("<HH", data, page + 26)
        if data[page + 30 : page + 36] != LEAF or size != count * 12 or size > PAGE - 36:
            continue
        for off in range(page + 36, page + 36 + size, 12):
            if uint(data, off + 4) == uint(old.data):
                check(uint(data, off) == pos and not uint(data, off + 8), error)
                pointers.append(off)
    check(len(pointers) == 1, error)
    if next_pos is not None:
        prev = uint(data, pos + 14)
        check(
            0 < prev < pos - 18
            and data[prev : prev + 2] == USED
            and uint(data, prev + 10) == 6
            and prev + uint(data, prev + 2) == pos
            and uint(data, prev + 6) <= pos - prev - 18,
            error,
        )
        data[target : target + 34] = data[pos : pos + 34]
        data[pos : pos + old.capacity] = bytes(old.capacity)
        struct.pack_into("<I", data, prev + 2, pos - prev + old.capacity)
        struct.pack_into("<I", data, next_pos + 14, prev)
        struct.pack_into("<I", data, target + 14, tail)
        struct.pack_into("<I", data, last_ptr, target)
        struct.pack_into("<I", data, pointers[0], target)
    struct.pack_into("<I", data, target + 2, required)
    struct.pack_into("<I", data, 8, target + required - 1)
    return target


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
