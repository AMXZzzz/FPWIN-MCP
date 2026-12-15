"""Pro7 row replacement with artificial declaration and free-space index leaves."""

import unittest
from struct import pack, pack_into

from fpwin_mcp.project import Project, uint
from tests.samples import native


def indexed():
    b = bytearray(native(hardware={"full_serial": True, "tight": True}))
    rows = Project(bytes(b)).sysrows
    b.extend(bytes(-len(b) % 2048))
    free_page = len(b)
    primary_page = free_page + 2048
    b.extend(bytes(4096))
    free = []
    for n in (80, 81, 82, 120):
        free.append((4, n, len(b)))
        b.extend(pack("<HIIII", 0xFCFC, n, 0, 4, 0) + bytes(n - 18))

    def leaf(pos, table, count, items, prev):
        pack_into("<HIIII", b, pos, 0xFAFA, 2048, 2030, table, prev)
        pack_into("<HH", b, pos + 26, count, len(items))
        b[pos + 35] = 1
        b[pos + 36 : pos + 36 + len(items)] = items

    leaf(free_page, 4, len(free), b"".join(pack(">III", *x) for x in free), 0xFFFFFFFF)
    leaf(
        primary_page,
        5,
        len(rows),
        b"".join(pack("<I", r.offset) + pack(">I", k) for k, r in sorted(rows.items())),
        0,
    )
    return bytes(b), free_page, primary_page


class SlotTests(unittest.TestCase):
    def test_free_index_roundtrip(self):
        data, leaf, primary = indexed()
        p = Project(data)
        self.assertEqual(
            p.config.serial_ports()["ports"]["COM1"]["station"]["writable_ranges"], [[1, 99]]
        )
        edits = {"system:338": "#7", "system:359": "#0", "system:330": "12"}
        updated = p.render({}, settings=edits)
        p.verify(updated, {}, settings=edits)
        q = Project(updated)
        self.assertEqual(q.sources, p.sources)
        self.assertEqual(len(q.binary), len(data))
        self.assertEqual(q.config.space.free[-1], p.config.space.free[-1])
        self.assertEqual(len(q.config.space.free), 4)
        self.assertEqual(data[leaf : leaf + 36], updated[leaf : leaf + 36])
        self.assertEqual(data[primary : primary + 36], updated[primary : primary + 36])
        for k in (330, 338, 359):
            row = q.config.rows[k]
            old = p.sysrows[row.key]
            new = q.sysrows[row.key]
            self.assertNotEqual(old.offset, new.offset)
            self.assertEqual(row.value, edits[f"system:{k}"])
            self.assertEqual(row.flags, 0 if k == 330 else 8)
            self.assertEqual(uint(updated, q.config.space.pointers[row.key]), new.offset)
            self.assertEqual(updated[new.offset : new.offset + 2], b"\xfa\xfa")
            self.assertEqual(updated[old.offset : old.offset + 2], b"\xfc\xfc")
            self.assertEqual(uint(updated, old.offset + 6), 0)
            self.assertIn((4, old.capacity, old.offset), q.config.space.free)
        for key, row in p.config.rows.items():
            if f"system:{key}" not in edits:
                self.assertEqual(q.sysrows[row.key], p.sysrows[row.key])
        self.assertEqual(updated, p.render({}, settings=dict(reversed(list(edits.items())))))

    def test_invalid_free_or_primary_index_fails_without_partial_writes(self):
        data, leaf, primary = indexed()
        first = Project(data).config.space.free[0][2]
        for pos in (leaf + 26, leaf + 36, leaf + 44, primary + 36, first + 6, first + 10):
            b = bytearray(data)
            b[pos] ^= 1
            p = Project(bytes(b))
            with self.subTest(pos=pos):
                self.assertFalse(p.config.space.free)
                with self.assertRaisesRegex(ValueError, "压缩后"):
                    p.render({}, settings={"system:330": "12"})
                self.assertEqual(p.binary, b)

    def test_cancel_and_restage_reuses_original_index(self):
        data, _, _ = indexed()
        p = Project(data)
        edit = {"system:338": "#7"}
        out = p.render({}, settings=edit)
        self.assertEqual(data, p.render({}))
        self.assertEqual(out, p.render({}, settings=edit))
        q = Project(out)
        ptr = q.config.space.pointers[q.config.rows[338].key]
        bad = bytearray(out)
        bad[ptr] ^= 1
        with self.assertRaisesRegex(ValueError, "索引"):
            p.verify(bytes(bad), {}, settings=edit)
