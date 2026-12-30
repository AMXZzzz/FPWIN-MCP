"""Synthetic PB fixtures for zero-start records in a GR7 upload."""

import struct
import unittest
from unittest.mock import patch

from fpwin_mcp.fpx import Native, ZeroStartRecord, integer
from fpwin_mcp.fpx_layout import compile_layout, describe_layout
from fpwin_mcp.fpx_network_edit import redraw_retained, splice
from fpwin_mcp.fpx_program import _build, _compile, _read_body, _record, inspect_body
from fpwin_mcp.fpx_project import _blocks, _prepare, edit_block, rebuild

RUNG = {"contacts": ["R0"], "coil": "R1"}


class UploadedDrawings(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch("fpwin_mcp.fpx_codec.transform", side_effect=lambda data, encode=False: data)
        )
        _, doc, raw = _prepare(
            dict(
                model="FP_XH_T",
                programs=[dict(name="ReadA", networks=[RUNG, {"comment": "test"}, RUNG, {}])],
            )
        )
        data = bytearray(raw)
        for index in (1, 3):
            struct.pack_into(">I", data, doc.networks[0][index].grid + 2, 0)
        self.data = bytes(data)
        self.doc = Native.open(self.data)

    def test_cursor_and_stored_position(self):
        self.assertEqual(self.doc.summary()["zero_start_networks"], 2)
        nets = self.doc.networks[0]
        self.assertEqual([net.start for net in nets], [0, 2, 2, 4])
        self.assertEqual([integer(net.image, 2, 4) for net in nets], [0, 0, 2, 0])
        self.assertTrue(nets[1].meta(2)["zero_start"])
        self.assertEqual(nets[3].meta(4)["stored_start_step"], 0)
        self.assertEqual(self.doc.padded_data(), self.data)
        self.assertEqual(self.doc.network("#1", 2, False)[0]["network_comments"][0], "test")

    def test_layout_export_and_body_round_trip(self):
        report = inspect_body(name="#1", native=self.doc, view="layouts", include_bytes=True)
        layouts = [i["layout"] for i in report["items"]]
        self.assertTrue(report["reassembled"])
        self.assertTrue(layouts[1]["zero_start"])
        self.assertTrue(layouts[3]["zero_start"])
        self.assertNotIn("zero_start", layouts[2])
        rebuilt = inspect_body(layouts=layouts, include_bytes=True)
        self.assertEqual(rebuilt["body"], report["body"])
        self.assertTrue(rebuilt["reassembled"])
        reread = inspect_body(body=report["body"], view="layouts")
        self.assertEqual(reread["items"], report["items"])

    def test_edit_before_placeholders_and_roundtrip(self):
        raw, edited, _ = self.doc.set_rung("#1", 1, ["R0", "R2"], "R1")
        nets = Native.open(raw).networks[0]
        self.assertEqual([net.start for net in nets], [0, 3, 3, 5])
        self.assertEqual([integer(net.image, 2, 4) for net in nets], [0, 0, 3, 0])
        for i in (1, 3):
            self.assertEqual(nets[i].image, self.doc.networks[0][i].image)
        _, restored, _ = edited.set_rung("#1", 1, ["R0"], "R1")
        self.assertEqual(self.doc.snapshot(), restored.snapshot())

    def test_activating_an_empty_tail_materializes_real_cursor(self):
        raw, fresh, _ = self.doc.set_rung("#1", 4, ["R3"], "R4")
        self.assertEqual(fresh.summary()["zero_start_networks"], 1)
        final = Native.open(raw).networks[0][-1]
        self.assertEqual(integer(final.image, 2, 4), 4)
        self.assertEqual(final.count, 2)
        self.assertIsNone(final.logical_start)

    def test_rename_keeps_zero_offsets(self):
        raw, _, _ = edit_block(self.doc, "rename", "#1", new_name="NewName")
        renamed = Native.open(raw)
        self.assertEqual([x.image for x in renamed.networks[0]], [x.image for x in self.doc.networks[0]])

    def test_note_change_preserves_original_drawing(self):
        raw, _, _ = splice(self.doc, "#1", 2, 1, [{"comment": "demo"}])
        fresh = Native.open(raw)
        self.assertEqual(fresh.network("#1", 2, False)[0]["network_comments"][0], "demo")
        self.assertEqual(self.doc.snapshot()["40"], fresh.snapshot()["40"])
        self.assertEqual(fresh.networks[0][1].logical_start, 2)

    def test_preserved_non_executable_graph(self):
        active = _compile(RUNG)
        retained = ZeroStartRecord(b"", active[1], 0x0001)
        data = _build([active, retained, active], 0)
        nets = _read_body(*data)
        self.assertEqual(nets[1].count, 0)
        self.assertEqual(nets[2].start, 2)
        self.assertEqual(_build([_record(net) for net in nets], 0), data)
        layout = describe_layout(nets[1])
        self.assertTrue(layout["zero_start"])
        self.assertFalse(layout["instructions"])
        self.assertEqual(_build([active, compile_layout(layout), active], 0), data)
        self.assertTrue(
            inspect_body(body=dict(code_hex=data[0].hex(), drawing_hex=data[1].hex()))["reassembled"]
        )

    def test_zero_start_is_explicit_only_in_layouts_after_program_words(self):
        blank = describe_layout(self.doc.networks[0][-1])
        with self.assertRaises(ValueError):
            inspect_body(networks=[RUNG, {"layout": blank}])
        with self.assertRaises(ValueError):
            inspect_body(layouts=[blank])
        ordinary = {k: v for k, v in blank.items() if k != "zero_start"}
        with self.assertRaises(ValueError):
            inspect_body(layouts=[ordinary, blank])

    def test_bad_retained_graph_cannot_claim_zero_start(self):
        active = _compile(RUNG)
        for index in (8, 11, 16):
            damaged = bytearray(active[1])
            damaged[index : index + 2] = b"\xff\xff"
            with self.subTest(index=index), self.assertRaises(ValueError):
                _read_body(*_build([active, ZeroStartRecord(b"", bytes(damaged), 1)], 0))

    def test_redraw_retained_preserves_zero_marker_and_code(self):
        blocks = _blocks(self.doc)
        blocks[0].records[-1] = ZeroStartRecord(b"", _compile(RUNG)[1], 1)
        _, src = rebuild(self.doc, blocks)
        self.assertTrue(src.network("#1", 4, False)[0]["retained_drawing"])
        args = (["X0", [["R1"], ["R2"]]], [{"coil": "Y1"}])
        raw, _, report = redraw_retained(src, "#1", 4, *args)
        fresh = Native.open(raw)
        self.assertFalse(report["executable_changed"])
        self.assertEqual(fresh.snapshot()["3"], src.snapshot()["3"])
        self.assertEqual(fresh.networks[0][-1].image[:10], src.networks[0][-1].image[:10])
        self.assertEqual(fresh.networks[0][-1].logical_start, 4)
        self.assertEqual(fresh.networks[0][-1].count, 0)
        _, moved, _ = fresh.set_drawing_device("#1", 4, 1, 1, "X4")
        self.assertEqual(moved.network("#1", 4, False)[1][0]["operand"], "X4")
        self.assertEqual(moved.snapshot()["3"], src.snapshot()["3"])
        for j in (1, 2, 4):
            with self.subTest(j=j), self.assertRaises(ValueError):
                redraw_retained(self.doc, "#1", j, *args)

    def test_malformed_offsets_and_sized_programs_still_fail(self):
        for index, field, width, value in [
            (1, 2, 4, 1),
            (1, 6, 4, 1),
            (2, 2, 4, 0),
            (2, 2, 4, 1),
            (3, 0, 2, 0x0201),
            (3, 10, 2, 0),
            (3, 12, 2, 1),
        ]:
            changed = bytearray(self.data)
            start = self.doc.networks[0][index].grid + field
            changed[start : start + width] = value.to_bytes(width, "big")
            with self.subTest(index=index, field=field, value=value), self.assertRaises(ValueError):
                Native.open(bytes(changed))
        with self.assertRaises(ValueError):
            compile_layout(describe_layout(self.doc.networks[0][0]) | dict(zero_start=True))
        with self.assertRaises(ValueError):
            _build([ZeroStartRecord(*_compile(RUNG))], 0)
