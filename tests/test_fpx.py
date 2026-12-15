"""Synthetic program and round-trip tests. No customer project or vendor binary is bundled."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp import fpx_codec
from fpwin_mcp.fpx import CELL, Native, Network, bit_address, rung
from fpwin_mcp.gr7 import Gr7File, native_comparison
from fpwin_mcp.workspace import Workspace
from tests.samples import plain_fpx


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.codec = self.enterContext(
            patch("fpwin_mcp.fpx_codec.transform", side_effect=lambda data, encode=False: data)
        )
        self.raw = plain_fpx()
        self.original = Native.open(self.raw)

    def test_header_only_and_refusal_before_codec(self):
        self.codec.reset_mock()
        doc = Gr7File(self.raw)
        self.assertFalse(doc.public()["program_decoded"])
        for pos in [0, 9, 12, 21, 40, 417, 422, 447]:
            bad = bytearray(self.raw)
            bad[pos] ^= 1
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                Native.open(bytes(bad))
        self.codec.assert_not_called()
        self.assertEqual(doc.native().summary()["total_networks"], 2)
        self.assertTrue(doc.public()["program_decoded"])
        self.assertIs(doc.native(), doc.decoded)

    def test_malformed_records_and_bad_reencoding(self):
        blank = self.original.select("#1", 1)
        for pos in [
            450,
            458,
            blank.code + 3,
            blank.grid + 5,
            blank.grid + 9,
            blank.grid + 11,
            self.original.comment_start + 3,
            -1,
        ]:
            bad = bytearray(self.raw)
            bad[pos] ^= 1
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                Native.open(bytes(bad))
        self.codec.side_effect = lambda data, encode=False: b"wrong" if encode else data
        with self.assertRaisesRegex(ValueError, "回编码"):
            Native.open(self.raw)

    def test_grow_shrink_and_rebase(self):
        first = self.original
        raw, second, result = first.set_rung("fixture", 1, ["R1", "/R2"], "R3")
        self.assertEqual(result["before"], dict(contacts=[], coil=""))
        self.assertEqual(second.select("#1", 1).words.hex(), "a9014902c903")
        self.assertEqual(second.summary()["step_coverage"], {"grid": 3, "inferred_stack": 0, "raw": 0})
        self.assertEqual(second.summary()["mnemonics"], {"ST": 1, "AN/": 1, "OT": 1})
        self.assertEqual(second.select("#1", 2).start, 3)
        self.assertEqual(Native.open(raw).data, second.data)
        self.assertEqual(
            native_comparison(first.snapshot(), second.snapshot())["changed_sections"], [3, 40]
        )
        _, third, _ = second.set_rung("#1", 2, ["/R99F"] + ["R1A"] * 8, "R9")
        raw, final, _ = third.set_rung("#1", 1, ["R0"], "R1")
        self.assertEqual(final.select("Fixture", 2).start, 2)
        self.assertEqual(final.select("Fixture", 2).words, third.select("#1", 2).words)
        self.assertEqual(final.summary()["steps"], 12)
        self.assertEqual(Native.open(raw).snapshot(), final.snapshot())

    def test_device_replacement_and_three_label_sets(self):
        _, second, _ = self.original.set_rung("#1", 1, ["R1", "/R2"], "R3")
        meta, parts = second.network("#1", 1, False)
        self.assertTrue(meta["enabled"])
        self.assertEqual([r["column"] for r in parts], [1, 2, 10])
        self.assertTrue(all(r["editable"] for r in parts))
        self.assertEqual(parts[1]["mode"], "normally_closed")
        self.assertEqual(parts[0]["comments"], ["样本", "beta", "gamma"])
        _, third, _ = second.set_device("#1", 1, 1, 10, "R4")
        self.assertEqual(third.select("#1", 1).words.hex(), "a9014902c904")
        self.assertFalse(third.devices("R3", "coil"))
        self.assertEqual(third.devices("R4", "coil")[0]["reference"]["column"], 10)
        _, next_doc, _ = third.set_comment("R1", "更长的文字")
        raw, last, _ = next_doc.set_comment("X0", "外部")
        self.assertEqual(last.comments[(2, 1)][1], ["更长的文字", "beta", "gamma"])
        self.assertEqual(last.devices("外部", "unreferenced")[0]["operand"], "X0")
        self.assertEqual(last.devices("beta", "contact")[0]["reference"]["network"], 1)
        self.assertEqual(native_comparison(third.snapshot(), last.snapshot())["changed_sections"], [61])
        self.assertEqual(Native.open(raw).snapshot(), last.snapshot())

    def test_comment_order_on_gr7_resave(self):
        raw, doc, _ = self.original.set_comment("R2", "新增")
        start = doc.comment_start + 32
        middle = doc.comments[(2, 1)][0] - 8
        end = doc.comment_end
        resaved = raw[:start] + raw[middle:end] + raw[start:middle] + raw[end:]
        before = Gr7File(raw)
        before.native()
        result = before.compare(Gr7File(resaved))
        self.assertEqual(result["changed_sections"], [61])
        self.assertTrue(result["same_address_comments"])
        self.assertFalse(before.compare(Gr7File(self.raw))["same_address_comments"])

    def test_disabled_pb_and_unsupported_codes(self):
        raw, doc, _ = self.original.set_rung("#1", 1, ["R1"], "R3")
        with self.assertRaisesRegex(ValueError, "没有变化"):
            doc.set_rung("#1", 1, ["R1"], "R3")
        b = bytearray(raw)
        pb_end = doc.sections[2][1]
        b[pb_end - 23] = b[pb_end - 19] = 0
        disabled = Native.open(bytes(b))
        self.assertFalse(disabled.network("#1", 1, False)[1][0]["editable"])
        with self.assertRaisesRegex(ValueError, "启用"):
            disabled.set_device("#1", 1, 1, 1, "R4")
        with self.assertRaisesRegex(ValueError, "启用"):
            disabled.set_rung("#1", 2, ["R1"], "R3")
        b = bytearray(raw)
        net = doc.select("#1", 1)
        b[net.code + 16] ^= 1
        bad = Native.open(bytes(b))
        self.assertFalse(bad.network("#1", 1, False)[1][0]["editable"])
        with self.assertRaisesRegex(ValueError, "单步"):
            bad.set_device("#1", 1, 1, 1, "R2")

    def test_word_ownership_precedes_stack_hints(self):
        # The same bytes inside an F instruction are data, even on a page starting mid-instruction.
        fields = CELL.pack(385, 9, 32, 31, 1, 0, 0x1111, 2, 0)
        fields += (bytes(16) + bytes([255]) * 4) * 9
        net = Network(
            0,
            0,
            bytes.fromhex("abcd ff90 ff90 ff98 ffa0 ff80 ff88 dead"),
            struct.pack(">HIIH", 512, 5, 8, 1) + fields,
        )
        rows = net.steps(range(1, 8))
        self.assertEqual(rows[0]["source"], "grid")
        self.assertEqual(rows[0]["cells"][0]["word_in_cell"], 1)
        self.assertEqual(rows[0]["cells"][0]["instruction"], "F385")
        self.assertNotIn("inferred_mnemonic", rows[0])
        self.assertEqual(
            [x["inferred_mnemonic"] for x in rows[1:6]], ["PSHS", "RDS", "POPS", "ORS", "ANS"]
        )
        self.assertEqual(rows[6]["source"], "raw")
        self.assertEqual(rows[6]["step"], 12)

    def test_address_types_and_word_mapping(self):
        raw, doc, _ = self.original.set_rung("#1", 1, ["R1"], "R3")
        b = bytearray(raw)
        net = doc.select("#1", 1)
        # Synthetic X1 contact and Y3 coil with their own single-word codes.
        b[net.grid + 12 + 10] = 0
        b[net.grid + 12 + 9 * 20 + 10] = 1
        struct.pack_into(">HH", b, net.code + 16, 0xB801, 0xD003)
        xy = Native.open(bytes(b))
        _, changed, _ = xy.set_device("#1", 1, 1, 1, "X1B")
        _, final, _ = changed.set_device("#1", 1, 1, 10, "Y2A")
        net = final.select("#1", 1)
        self.assertEqual(net.words.hex(), "b81bd02a")
        self.assertEqual([x["cells"][0]["operand"] for x in net.steps(range(2))], ["X1B", "Y2A"])
        self.assertEqual(net.steps(range(0)), [])
        self.assertEqual([x["mnemonic"] for x in net.rows(False)], ["ST", "OT"])

    def test_invalid_operands_and_ambiguous_steps(self):
        self.assertEqual(bit_address("r1a"), (2, 26))
        for contacts in [[], ["X0"], ["R0"] * 10, ["R100A"], ["//R1"], ["R01"]]:
            with self.subTest(contacts=contacts), self.assertRaises(ValueError):
                rung(contacts, "R1")
        for s in ["", "   ", "a\nb", "x" * 33, "🙃" * 17, "样本"]:
            with self.assertRaises(ValueError):
                self.original.set_comment("R1", s)
        a, doc, _ = self.original.set_rung("#1", 1, ["R1"], "R3")
        for row, col, addr in [(0, 1, "R3"), (1, 2, "R4"), (1, 1, "R1"), (1, 10, "Y1")]:
            with self.assertRaises(ValueError):
                doc.set_device("#1", 1, row, col, addr)
        # A drawing cell also refers to step 0. Replacing that step would affect two cells.
        data = bytearray(a)
        struct.pack_into(">HH", data, doc.select("#1", 1).grid + 12 + 20 + 16, 1, 0)
        other = Native.open(bytes(data))
        self.assertFalse(other.network("#1", 1, False)[1][0]["editable"])
        with self.assertRaisesRegex(ValueError, "共享"):
            other.set_device("#1", 1, 1, 1, "R2")
        with self.assertRaisesRegex(ValueError, "串联"):
            other.set_rung("#1", 1, ["R1"], "R4")

    def test_workspace_edit_review_and_discard(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        f = root / "blank.fpx"
        f.write_bytes(self.raw)
        args = dict(name="#1", number=1, contacts=["R1"], coil="R3")
        ro = Workspace([root], read_only=True)
        sha = ro.load(f.name)["sha256"]
        with self.assertRaisesRegex(ValueError, "只读"):
            ro.stage_fpx(sha, "rung", **args)
        ws = Workspace([root], root / "out")
        ws.load(f.name)
        staged = ws.stage_fpx(sha, "rung", **args)
        with self.assertRaisesRegex(ValueError, "摘要"):
            ws.stage_fpx(sha, "comment", address="R1", comment="private")
        with self.assertRaisesRegex(ValueError, "未保存"):
            ws.load(f.name)
        before = ws.preview()
        ws.stage_fpx(staged["sha256"], "comment", address="R1", comment="private")
        with self.assertRaises(ValueError):
            ws.save("wrong", before["diff_sha256"])
        preview = ws.preview()
        self.assertEqual(preview["changed_sections"], [3, 40, 61])
        out = Path(ws.save("copy", preview["diff_sha256"])["path"])
        self.assertEqual(f.read_bytes(), self.raw)
        manifest = out.with_name("review.json").read_text(encoding="utf8")
        self.assertEqual(json.loads(manifest)["manifest_version"], 4)
        self.assertNotIn("private", manifest)
        self.assertTrue(ws.verify_saved(str(out))["same_program"])
        self.assertFalse(ws.dirty)
        ws.stage_fpx(ws.opened.sha256, "comment", address="R1", comment="update")
        self.assertEqual(ws.discard()["sha256"], preview["staged_sha256"])
        out.write_bytes(self.raw)
        self.assertFalse(ws.verify_saved(str(out))["same_program"])
        with self.assertRaises(ValueError):
            ws.stage_fpx(ws.opened.sha256, "comment", address="R1", comment="update")


@unittest.skipUnless(fpx_codec.status()["available"], "未安装已验证的松下文件组件")
class LocalCodecTests(unittest.TestCase):
    def test_local_container_on_synthetic_records(self):
        b = plain_fpx()
        payload = fpx_codec.transform(b[448:], encode=True)
        self.assertNotEqual(payload, b[448:])
        native = Gr7File(b[:448] + payload).native()
        raw, updated, _ = native.set_rung("#1", 1, ["R1", "/R2"], "R3")
        self.assertEqual(Gr7File(raw).native().data, updated.data)
        self.assertEqual(updated.select("#1", 1).words.hex(), "a9014902c903")
