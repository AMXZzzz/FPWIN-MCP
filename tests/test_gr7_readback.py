"""Read-only GR7 comparisons using synthetic PBs and a test-only local provider."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from examples.verify_gr7_readback import run as verify_readback
from examples.verify_v021 import server
from fpwin_mcp.fpx import CELL, Native
from fpwin_mcp.fpx_project import _encode, _labels, _local_start, _prepare
from fpwin_mcp.gr7_readback import compare
from fpwin_mcp.workspace import Workspace

RUNG = dict(contacts=["R2"], coil="R3")


def body(*rungs, model="FP0R16", comments=None, programs=None):
    specs = programs or [dict(name="Lab", networks=list(rungs) or [RUNG])]
    data = bytearray(_prepare(dict(model=model, programs=specs, io_comments=comments or {}))[2])
    data[362:416] = b"2026/01/0111:22:33" * 3
    return data


class TestGR7Readback(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = folder / "files"
        self.root.mkdir()
        self.params = folder / "test.fpxparam"
        self.params.write_bytes(os.urandom(32))
        self.ws = Workspace([self.root], read_only=True, fpx_profile=self.params)
        self.enterContext(
            patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError("unexpected DLL"))
        )

    def save(self, left, right):
        self.paths = []
        for name, data in zip(("ref.fpx", "copy.fpx"), (left, right), strict=True):
            path = self.root / name
            path.write_bytes(_encode(bytes(data), self.ws.fpx_provider))
            self.paths.append(str(path))

    def test_resave_requires_stable_independent_file_and_pinned_source(self):
        a = body()
        self.save(a, a)
        key = self.ws.read(self.paths[0], gr7=True).sha256

        def review():
            return compare(self.ws, *self.paths, resave_sha256=key)["resave"]

        self.assertEqual(review()["status"], "unchanged_copy")
        with self.assertRaises(ValueError):
            compare(self.ws, self.paths[0], self.paths[0], resave_sha256=key)
        with self.assertRaises(ValueError):
            compare(self.ws, *self.paths, resave_sha256="wrong")
        with self.assertRaises(ValueError):
            compare(self.ws, *self.paths, wait_ms=1)
        b = a.copy()
        b[398:416] = b"2026/01/0112:00:00"
        self.save(a, b)
        self.assertEqual(review()["status"], "timestamps_only")
        self.save(a, body(dict(contacts=["R1"], coil="R3")))
        report = review()
        self.assertFalse(report["ide_execution_verified"])
        self.assertEqual(report["status"], "content_changed")
        Path(self.paths[1]).unlink()
        with self.assertRaisesRegex(ValueError, "稳定"):
            review()

    def test_identical_and_timestamp_only(self):
        a = body()
        self.save(a, a)
        self.ws.load(self.paths[0])
        old = self.ws.opened
        result = compare(self.ws, *self.paths)
        self.assertTrue(result["same_binary"])
        self.assertEqual(result["total"], 0)
        self.assertIsNone(result["first_difference"])
        b = a.copy()
        b[398:416] = b"2026/01/0112:00:00"
        self.save(a, b)
        result = compare(self.ws, *self.paths)
        self.assertFalse(result["same_binary"])
        self.assertTrue(result["same_except_timestamps"])
        self.assertFalse(result["same_timestamp_bytes"])
        self.assertEqual(result["changed_sections"], [])
        self.assertTrue(result["same_program_words"])
        self.assertTrue(result["same_grids"])
        self.assertEqual(result["first_difference"]["kind"], "timestamps")
        self.assertIsNone(result["first_program_difference"])
        self.assertIs(self.ws.opened, old)
        self.assertFalse(
            any(
                result[k]
                for k in ("hardware_access", "live_verified", "restore_verified", "provenance_verified")
            )
        )

    def test_distinct_empty_timestamp_encodings_are_timestamp_only(self):
        a = body()
        b = a.copy()
        a[398:416] = b"-" * 18
        b[398:416] = bytes(18)
        self.save(a, b)
        diff = compare(self.ws, *self.paths)
        self.assertTrue(diff["same_timestamps"])
        self.assertFalse(diff["same_timestamp_bytes"])
        self.assertTrue(diff["same_except_timestamps"])
        self.assertEqual([row["kind"] for row in diff["items"]], ["timestamps"])
        report = asyncio.run(verify_readback(*self.paths, fpx_profile=self.params))
        self.assertEqual(report["status"], "match")
        self.assertFalse(report["timestamps"]["same_bytes"])

    def test_timestamp_cannot_hide_local_pb_boundaries(self):
        a = body(programs=[dict(name=k, networks=[RUNG]) for k in ("A", "B")])
        native = Native(bytes(a))
        for section in (60, 61, 62, 63):
            ptr = _local_start(native, section) + 8
            b = a.copy()
            b[ptr : ptr + 8] = (native.refs[ptr] + 1).to_bytes(8, "big")
            for with_time in (False, True):
                with self.subTest(section=section, with_time=with_time):
                    if with_time:
                        b[379] = ord("4")
                    self.save(a, b)
                    diff = compare(self.ws, *self.paths, alignment_offset=0, limit=1)
                    self.assertFalse(diff["same_except_timestamps"])
                    self.assertEqual(diff["same_timestamp_bytes"], not with_time)
                    self.assertEqual(diff["changed_sections"], [section])
                    self.assertTrue(diff["same_program_words"])
                    self.assertEqual(diff["counts"]["section"], 1)
                    if section == 62:
                        self.assertIsNone(diff["same_network_comments"])
        # The last case has a changed timestamp *and* a changed opaque section.
        report = asyncio.run(verify_readback(*self.paths, fpx_profile=self.params))
        self.assertEqual(report["status"], "different")
        self.assertEqual(report["other_changed_sections"], [63])
        self.assertTrue(report["same_pb_bytes"])

    def test_earlier_section_growth_only_relocates_later_pointers(self):
        programs = [dict(name=k, networks=[RUNG]) for k in ("A", "B")]
        a = body(programs=programs)
        renamed = body(programs=[dict(programs[0], name="LongerName"), programs[1]])
        commented = body(programs=programs, comments={"R4": "new"})
        for changed, expected in ((renamed, 2), (commented, 61)):
            self.assertNotEqual(Native(bytes(a)).sections[60], Native(bytes(changed)).sections[60])
            self.save(a, changed)
            diff = compare(self.ws, *self.paths)
            self.assertEqual(diff["changed_sections"], [expected])
            self.assertTrue(diff["same_program_words"])
            self.assertTrue(diff["same_grids"])

    def test_grid_only_and_shifted_start(self):
        a = body(RUNG, RUNG)
        b = a.copy()
        grid = Native(bytes(a)).networks[0][0].grid + 12
        size = CELL.size
        b[grid : grid + 2 * size] = a[grid + size : grid + 2 * size] + a[grid : grid + size]
        self.save(a, b)
        diff = compare(self.ws, *self.paths)
        self.assertEqual(diff["changed_sections"], [40])
        self.assertFalse(diff["same_grids"])
        self.assertFalse(diff["same_program_sections"])
        self.assertTrue(diff["same_program_words"])
        self.assertIsNone(diff["first_program_difference"])
        self.assertEqual(diff["items"][0]["first_cell"], dict(row=1, column=1))
        self.save(a, body(dict(contacts=["R2", "R4"], coil="R3"), RUNG))
        delta = compare(self.ws, *self.paths)
        # The second network's absolute program start has changed but its grid has not.
        self.assertEqual(delta["counts"]["network"], 1)
        self.assertEqual(delta["counts"]["grid_changed"], 1)

    def test_boundaries_are_separate_from_flat_stream(self):
        self.save(body(RUNG, {}), body({}, RUNG))
        diff = compare(self.ws, *self.paths)
        self.assertTrue(diff["same_word_stream"])
        self.assertFalse(diff["same_program_words"])
        self.assertFalse(diff["same_network_boundaries"])
        self.assertEqual(diff["counts"]["boundaries_changed"], 2)
        self.assertEqual(diff["first_program_difference"]["word_offset"], 0)
        self.save(body(), body(RUNG, {}))
        diff = compare(self.ws, *self.paths)
        self.assertTrue(diff["same_word_stream"])
        self.assertFalse(diff["same_program_words"])
        self.assertFalse(diff["first_program_difference"]["words_changed"])
        self.assertEqual(diff["first_program_difference"]["network"], 2)

    def test_enable_bytes_order_and_profile(self):
        a = body()
        b = a.copy()
        end = Native(bytes(a)).sections[2][1]
        b[end - 19] = 0
        self.save(a, b)
        result = compare(self.ws, *self.paths)
        self.assertFalse(result["same_enable_flags"])
        self.assertEqual(result["readback"]["unknown_enable_flags"], 1)
        self.assertEqual(result["readback"]["first_unknown_enable"], dict(pb=1, enable_flags=[1, 0]))
        self.assertTrue(result["same_program_words"])
        row = result["items"][0]
        self.assertEqual(row["reference"]["enable_flags"], [1, 1])
        self.assertEqual(row["readback"]["enable_flags"], [1, 0])
        self.assertIsNone(row["readback"]["enabled"])
        blocks = [dict(name="One", networks=[RUNG]), dict(name="Two", enabled=False, networks=[RUNG])]
        self.save(body(programs=blocks), body(programs=blocks[::-1], model="FP_XH_T"))
        result = compare(self.ws, *self.paths)
        self.assertFalse(result["same_profile"])
        self.assertFalse(result["same_pb_order"])
        self.assertFalse(result["same_enable_flags"])
        self.assertEqual(result["first_difference"]["kind"], "profile")
        self.assertTrue(result["same_program_words"])
        self.assertIn(501, result["changed_sections"])

    def test_comments_and_opaque_table(self):
        a = body(dict(comment="原注释"), RUNG, comments={"R2": "甲", "R3": "乙"})
        b = body(dict(comment="新注释"), RUNG, comments={"R3": "丙", "R2": "甲"})
        self.save(a, b)
        result = compare(self.ws, *self.paths)
        self.assertEqual(result["changed_sections"], [61, 62])
        self.assertTrue(result["same_program_words"])
        self.assertFalse(result["same_network_comments"])
        self.assertFalse(result["same_address_comments"])
        self.assertEqual(result["items"][0]["reference"], ["原注释", "", ""])
        self.assertEqual(result["items"][1]["address"], "R3")
        self.assertEqual(result["items"][1]["readback"], ["丙", "", ""])
        # New projects sort addresses. Swap the two stored records as a resave could.
        native = Native(bytes(a))
        start, middle = (pos - 8 for pos, _ in native.comments.values())
        b = a.copy()
        b[start : native.comment_end] = a[middle : native.comment_end] + a[start:middle]
        self.save(a, b)
        reordered = compare(self.ws, *self.paths)
        self.assertTrue(reordered["same_address_comments"])
        self.assertEqual(reordered["changed_sections"], [61])
        b = a.copy()
        b[Native(bytes(a)).sections[62][0] + 8 + 4] = 1
        self.save(a, b)
        opaque = compare(self.ws, *self.paths)
        self.assertIsNone(opaque["same_network_comments"])
        self.assertEqual(opaque["items"][0]["kind"], "opaque_network_comments")

    def test_tagged_address_and_translated_text(self):
        a = body(comments={"R2": "Test"})
        native = Native(bytes(a))
        pos = native.comments[(2, 2)][0]
        a[pos - 8 : pos - 4] = bytes.fromhex("0216 FFFF")
        a[pos : native.comment_end] = _labels(["", "Test", ""])
        b = a.copy()
        b[pos : native.comment_end] = _labels(["", "Te", "st"])
        self.save(a, b)
        diff = compare(self.ws, "ref.fpx", "copy.fpx")
        self.assertFalse(diff["same_address_comments"])
        self.assertTrue(diff["same_program_words"])
        row = diff["first_difference"]
        self.assertEqual(row["tag"], 0x216)
        self.assertEqual(row["reference"], ["", "Test", ""])
        self.assertEqual(row["readback"], ["", "Te", "st"])
        self.assertNotIn("address", row)

    def test_paging_and_first_step(self):
        self.save(body(RUNG, RUNG), body(dict(RUNG, coil="R4"), dict(RUNG, coil="R5")))
        full = compare(self.ws, *self.paths)
        first = full["first_program_difference"]
        self.assertEqual((first["pb"], first["network"], first["word_offset"]), (1, 1, 1))
        self.assertEqual((first["reference"]["word"], first["readback"]["word"]), ("C903", "C904"))
        self.assertFalse(full["same_word_stream"])
        self.assertTrue(full["same_network_boundaries"])
        self.assertEqual(full["changed_sections"], [3, 40])
        for offset in range(full["total"] + 1):
            partial = compare(self.ws, *self.paths, offset, 1)
            self.assertEqual(partial["items"], full["items"][offset : offset + 1])
            self.assertEqual(partial["first_program_difference"], first)
            self.assertEqual(partial["counts"], full["counts"])
            self.assertEqual(partial["next_offset"], offset + 1 if offset + 1 < full["total"] else None)
        for offset, limit in [(-1, 1), (0, 0), (0, 501), (True, 1), (0, True)]:
            self.assertRaises(ValueError, compare, self.ws, *self.paths, offset, limit)

    def test_workspace_and_extension_guards(self):
        self.save(body(), body())
        other = self.params.parent / "outside.fpx"
        bad = self.root / "copy.pro"
        for path in (other, bad):
            path.write_bytes(Path(self.paths[0]).read_bytes())
            self.assertRaises(ValueError, compare, self.ws, self.paths[0], str(path))

    def test_read_only_stdio(self):
        self.save(body(), body(dict(RUNG, coil="R4")))
        expected = compare(self.ws, *self.paths)

        async def exercise():
            async with server(
                "fpwin_mcp", "--root", str(self.root), "--read-only", "--fpx-profile", str(self.params)
            ) as (_, call):
                result = await call(
                    "compare_gr7_readback", reference_path=self.paths[0], readback_path=self.paths[1]
                )
                self.assertEqual(result, expected)

        asyncio.run(exercise())
