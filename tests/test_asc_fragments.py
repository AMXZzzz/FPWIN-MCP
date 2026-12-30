"""Versionless ASC inputs can be inspected and compared but never patched."""

import codecs
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import structure
from fpwin_mcp.asc import AscProject
from fpwin_mcp.workspace import Workspace, compare, sha
from tests.samples import GLOBALS, HEADER, LD, ST, archive, asc
from tests.test_structure import DUTS

DEMO = Path(__file__).resolve().parents[1] / "demo" / "Reference.asc"


class FragmentTests(unittest.TestCase):
    def test_reference_minus_header(self):
        original = DEMO.read_bytes()
        raw = codecs.BOM_UTF8 + original[original.index(b"FUNCTION_BLOCK") :]
        p = AscProject(raw, ".asc")
        self.assertIsNone(p.version)
        self.assertIsNone(p.plc)
        self.assertTrue(p.inspection)
        self.assertTrue(all(not i["editable"] for i in p.entries.values()))
        self.assertEqual(compare(p, AscProject(original, ".asc"))["differences"], [])
        self.assertEqual(structure.inspect(p)["languages"], {"LD": 1, "ST": 1})
        self.assertEqual(structure.inspect(p, "variables")["total"], 3)
        self.assertTrue(structure.inspect(p, "source", "FB_Count")["headerless"])
        self.assertRaises(ValueError, p.render, {})

    def test_st_and_structures(self):
        body = (
            "FUNCTION Triple : INT\nVAR_INPUT\n  In1 : INT;\nEND_VAR\nTriple := 3 * In1;\nEND_FUNCTION\n"
        )
        for codec in ("utf-8", "utf-16", "utf-8-sig"):
            raw = (DUTS + body + GLOBALS + LD).replace("\n", "\r\n").encode(codec)
            p = AscProject(raw, ".asc")
            self.assertEqual(p.find("Triple")["return_type"], "INT")
            self.assertEqual(p.sources[p.find("Triple")["id"]], "Triple := 3 * In1;\r\n")
            self.assertEqual(p.find("Globals")["variables"][1]["fp"], "XC")
            self.assertEqual(structure.inspect(p)["declarations"], 10)
            self.assertEqual(structure.dut(p, "Branch")["total"], 4)

    def test_archive_consistency(self):
        objects = [("a.asc", ST.encode()), ("b.asc", LD.encode("utf-16"))]
        p = AscProject(archive(objects), ".zip")
        self.assertTrue(p.headerless)
        self.assertEqual(len(p.entries), 3)
        mixed = [objects[0], ("typed.asc", asc(LD))]
        for items in (mixed, mixed[::-1]):
            self.assertRaisesRegex(ValueError, "不能混合", AscProject, archive(items), ".zip")

    def test_refuse_truncated_or_ambiguous_input(self):
        for bad in (
            "not a project",
            "PROGRAM X\ntext\nEND_PROGRAM",
            "TYPE Junk\nEND_TYPE\n",
            "(* FPWIN Pro: damaged *)\n" + ST,
            HEADER.replace("VERSION", "V") + ST,
            HEADER.replace("7.7.4.0", "8.8.0.0") + ST,
            "(*" + "a" * 550 + "*)\n" + HEADER + ST,
            "(*" + HEADER + "*)\n" + ST,
            ST.replace("END_BODY", ""),
            ST.replace("'ST'\nBODY", ""),
            ST.replace("END_VAR", ""),
            ST + ST,
            ST + "\x00",
            ST + "unparsed",
            ST.replace("'ST'", "'IL'"),
            ST.replace("VAR_INPUT", "INVALID"),
        ):
            with self.subTest(source=bad[:55]):
                self.assertRaises(ValueError, AscProject, bad.encode(), ".asc")

    def test_copy_mode_still_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            raw = (GLOBALS + ST).replace("\n", "\r\n").encode("utf-8")
            (root / "bare.asc").write_bytes(raw)
            (root / "known.asc").write_bytes(asc(GLOBALS + ST))
            w = Workspace([root], output=root / "copies")
            status = w.load("bare.asc")
            self.assertTrue(status["headerless"])
            self.assertFalse(status["editable"])
            self.assertFalse(w.inspection("known.asc").headerless)
            self.assertEqual(compare(w.current, w.read("known.asc"))["differences"], [])
            with self.assertRaisesRegex(ValueError, "只读"):
                w.set_st("Main", "instance();", sha(w.source("Main")[1]))
            with self.assertRaisesRegex(ValueError, "只读"):
                w.set_address("Globals", "sensor", "%IX0.2", "%IX0.12")
            self.assertFalse(w.dirty)
            self.assertEqual((root / "bare.asc").read_bytes(), raw)
            w.load("known.asc")
            w.set_st("Main", "instance();", sha(w.source("Main")[1]))
            self.assertTrue(w.dirty)
            self.assertTrue(w.inspection("bare.asc").headerless)
            self.assertTrue(w.dirty)
