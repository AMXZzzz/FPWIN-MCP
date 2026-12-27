"""Network count and address relocation without a Panasonic installation."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp.fpx_parallel import recover
from fpwin_mcp.fpx_profile import load_profile, prepare
from fpwin_mcp.fpx_program import inspect_body
from fpwin_mcp.gr7 import Gr7File
from tests.test_gr7_18 import MIXED, OUTPUTS
from tests.test_gr7_native import synthetic

MIX = dict(stages=MIXED, outputs=OUTPUTS)
CHAIN = dict(contacts=["R0", "/R1"], coil="R10")


class ProgramTests(unittest.TestCase):
    def setUp(self):
        path = self.enterContext(tempfile.TemporaryDirectory())
        self.src = Path(path) / "sample.fpx"
        self.codec = synthetic(self.src, Path(path) / "local.fpxparam")
        self.original = Gr7File(self.src.read_bytes(), self.codec).native()
        self.enterContext(patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError))

    def edit(self, source, pos, count, items):
        data, new, details = source.edit(
            "splice", name="#1", number=pos, remove_count=count, networks=items
        )
        self.assertEqual(new.data, Gr7File(data, self.codec).native().data)
        self.assertEqual(len(new.networks[0]), details["networks_after"])
        self.assertEqual(new.comment_digest(), source.comment_digest())
        return new

    def test_insert_delete_restore(self):
        a = self.edit(self.original, 2, 0, [CHAIN, MIX])
        nets = a.networks[0]
        self.assertEqual(nets[1].series(), CHAIN)
        self.assertEqual(recover(nets[2])["stages"], MIXED)
        self.assertEqual([n.start for n in nets], [0, 0, 3, 3 + nets[2].count])
        self.assertEqual(self.edit(a, 2, 2, []).snapshot(), self.original.snapshot())
        self.assertEqual(self.edit(a, 2, 2, [{}, {}]).programs[0]["steps"], 0)

    def test_standalone_body_matches_gr7_ide(self):
        spec = json.loads(
            (Path(__file__).resolve().parents[1] / "examples/process.json").read_text(encoding="utf-8")
        )
        with patch("fpwin_mcp.fpx_codec.status", side_effect=AssertionError):
            a = inspect_body(networks=spec, include_bytes=True)
            b = inspect_body(body=a["body"])
            c = inspect_body(networks=[net["definition"] for net in b["items"]])
        for result in (a, b, c):
            self.assertTrue(result["reassembled"])
            self.assertEqual(result["steps"], 47)
            self.assertEqual([n["start_step"] for n in result["items"]], [0, 44, 47])
            self.assertEqual(
                result["code_sha256"], "0a5e5dc5f6c02880389d45846100e9d32082304c0a7bee144e619dac8dd4682c"
            )
            self.assertEqual(
                result["drawing_sha256"],
                "b48df00f3ca9495ececf228406e7f1fe44538d6222cb2e6a545a27be909de21b",
            )
        docs = self.edit(self.original, 1, 2, spec)
        actual = inspect_body(native=docs, name="#1", include_bytes=True)
        self.assertEqual(actual["body"], a["body"])
        self.assertNotIn("body", b)

    def test_instruction_step_and_cell_views_without_backend(self):
        spec = json.loads(
            (Path(__file__).resolve().parents[1] / "examples/process.json").read_text(encoding="utf-8")
        )
        body = inspect_body(networks=spec, include_bytes=True)["body"]
        with patch("fpwin_mcp.fpx_codec.status", side_effect=AssertionError):
            ins = inspect_body(
                body=body, number=1, view="instructions", offset=14, limit=2, include_flow=True
            )
            self.assertEqual(ins["total"], 18)
            self.assertEqual(ins["next_offset"], 16)
            self.assertTrue(ins["instructions_reassembled"])
            self.assertEqual([op["mnemonic"] for op in ins["items"]], ["F0", "F22"])
            self.assertEqual([op["editable_operands"] for op in ins["items"]], [[], []])
            self.assertEqual([op["condition"] for op in ins["flow"]["outputs"]], [22, 27, 27, 18])
            steps = inspect_body(body=body, view="steps", number=2, offset=1, limit=1)
            self.assertEqual(steps["steps"], 47)
            self.assertEqual(steps["network"]["steps"], 3)
            self.assertEqual(steps["items"][0]["step"], 45)
            self.assertEqual(steps["items"][0]["cells"][0]["operand"], "R30")
            cells = inspect_body(body=body, number=2, view="cells")["items"]
            self.assertEqual([c["operand"] for c in cells], ["R31", "R30", "R32"])
            self.assertFalse(any(c["editable"] for c in cells))
            self.assertFalse(inspect_body(body=body, view="steps", number=3)["items"])
            for params in [
                dict(view="steps", number=0),
                dict(view="steps", number=True),
                dict(view="cells", number=4),
                dict(view="instructions"),
                dict(view="networks", number=1),
                dict(view="cells", number=2, include_flow=True),
                dict(view="unrecognized"),
            ]:
                with self.assertRaises(ValueError):
                    inspect_body(body=body, **params)

    def test_corrupt_body_and_unsupported_words(self):
        body = inspect_body(networks=[CHAIN, {}], include_bytes=True)["body"]
        for args in (
            {},
            {"body": body, "networks": [CHAIN]},
            {"networks": []},
            {"body": {}},
            {"body": body | {"code_hex": body["code_hex"][:-2]}},
            {"body": body | {"drawing_hex": body["drawing_hex"][:-2]}},
            {
                "body": body
                | {"drawing_hex": body["drawing_hex"][:68] + "00" * 8 + body["drawing_hex"][84:]}
            },
        ):
            with self.assertRaises(ValueError):
                inspect_body(**args)
        bad = body["code_hex"][:64] + "ffff" + body["code_hex"][68:]
        described = inspect_body(body=body | {"code_hex": bad})
        self.assertFalse(described["reassembled"])
        self.assertIsNone(described["items"][0]["definition"])
        ops = inspect_body(
            body=body | {"code_hex": bad}, number=1, view="instructions", include_flow=True
        )
        self.assertEqual(ops["items"][0]["source"], "raw")
        self.assertEqual(ops["items"][0]["words"], ["FFFF"])
        self.assertIsNone(ops["flow"])
        self.assertFalse(ops["instructions_reassembled"])

    def test_replace_append_and_reorder(self):
        a = self.edit(self.original, 1, 2, [MIX])
        b = self.edit(a, 2, 0, [CHAIN, {}])
        c = self.edit(b, 1, 2, [CHAIN, MIX])
        self.assertEqual(b.programs, c.programs)
        self.assertEqual(c.networks[0][1].start, 3)
        self.assertEqual(c.networks[0][1].words, a.networks[0][0].words)

    def test_unsupported_splices_do_not_change_input(self):
        before = self.original.data
        for args in [
            (0, 0, [CHAIN]),
            (4, 0, [CHAIN]),
            (1, 2, []),
            (2, 2, [{}]),
            (1, -1, []),
            (1, 0, []),
            (1, 1, [{}]),
            (1, 0, [{}] * 257),
            (1, 0, [{"coil": "Y0"}]),
            (1, 0, [dict(contacts=[None], coil="R1")]),
        ]:
            with self.assertRaises(ValueError):
                self.edit(self.original, *args)
        self.assertEqual(before, self.original.data)

    def test_portable_offline_plan(self):
        out = self.src.with_suffix(".fpxprofile")
        args = dict(name="#1", number=2, remove_count=1, networks=[MIX, CHAIN, {}])
        prepare(self.src, out, [[dict(operation="splice", args=args)]], provider=self.codec)
        source = Gr7File(self.src.read_bytes(), load_profile(out)).native()
        data, doc, _ = source.edit("splice", **args)
        self.assertEqual(Gr7File(data, self.codec).native().data, doc.data)
        self.assertEqual(len(doc.networks[0]), 4)
