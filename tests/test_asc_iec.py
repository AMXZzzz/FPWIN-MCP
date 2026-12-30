"""IEC snippets supplied to the inspection surface have no assumed Pro7 target or write path."""

import codecs
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import structure
from fpwin_mcp.analysis import fingerprint
from fpwin_mcp.asc import AscProject
from fpwin_mcp.workspace import Workspace, compare
from tests.samples import HEADER, ST, archive

GLOBALS = """VAR_GLOBAL
  Flag : BOOL := TRUE;
  Speed : INT := 42;
END_VAR
"""
PROGRAM = """PROGRAM Main
VAR
  count : INT;
END_VAR
count := count + 1;
END_PROGRAM
"""
TYPES = """TYPE
  Mode : (Idle := -1, 跑步, DONE := 7) := Idle;
END_TYPE
type Speed : INT;
end_type
TYPE axis : struct
  modeCmd : Mode;
  target : Speed;
END_STRUCT;
END_TYPE
type Axes : array [-1..1] of axis;
end_type
TYPE RunState : Mode;
END_TYPE
"""


def parse(code, encoding="utf-8"):
    return AscProject(code.encode(encoding), ".asc")


class IecFragmentTests(unittest.TestCase):
    def test_all_eleven_comparison_cases(self):
        samples = [
            (GLOBALS, "GVL", 2),
            (GLOBALS + PROGRAM, "GVL", 3),
            (PROGRAM.lower(), "PRG", 1),
            (PROGRAM, "PRG", 1),
            (PROGRAM.replace("Main", "进板主程序").replace("count", "计数"), "PRG", 1),
            ("TYPE\nTemperature : INT;\nEND_TYPE\n", "DUT", 0),
            ("TYPE Settings :\nSTRUCT\n  Ready : BOOL;\nEND_STRUCT;\nEND_TYPE\n", "DUT", 1),
            ("TYPE\nColor : (Red, Green, Blue);\nEND_TYPE\n", "DUT", 0),
            ("GLOBAL_VARIABLE_LIST Table\n" + GLOBALS + "END_GLOBAL_VARIABLE_LIST\n", "GVL", 2),
        ]
        files = [(code.encode("utf-8-sig"), kind, count) for code, kind, count in samples]
        files.extend(
            [
                (codecs.BOM_UTF16_BE + PROGRAM.encode("utf-16-be"), "PRG", 1),
                (PROGRAM.replace("Main", "Main (* Température *)").encode("latin-1"), "PRG", 1),
            ]
        )
        for data, kind, count in files:
            with self.subTest(data=data[:45]):
                p = AscProject(data, ".asc")
                info = structure.inspect(p)
                self.assertTrue(info["headerless"] and info["inspection_only"])
                self.assertIsNone(info["version"])
                self.assertIsNone(info["plc"])
                self.assertIn(kind, info["counts"])
                self.assertEqual(info["declarations"], count)
                self.assertTrue(all(not x["editable"] for x in p.entries.values()))
                self.assertRaises(ValueError, p.render, {})

    def test_preserve_names_literals_and_scope(self):
        text = """var_global retain
  var_Axis at %IX0.12 : bool; (* 保持输入 *)
end_var
var_global constant
  Label : STRING := 'end_var program Type';
end_var
program Check
var_input
  iRun : BOOL;
end_var
  var_Axis := iRun; (* end_program *)
end_program
""".replace("\n", "\r\n")
        p = parse(text)
        x = p.find("GVL")
        self.assertTrue(x["inferred_name"])
        row = x["variables"][0]
        self.assertEqual(
            (row["name"], row["comment"], row["fp"], row["scope"]),
            ("var_Axis", "保持输入", "XC", "VAR_GLOBAL_RETAIN"),
        )
        self.assertEqual(p.find("GVL_2")["variables"][0]["initial"], "'end_var program Type'")
        self.assertEqual(p.find("Check")["variables"][0]["name"], "iRun")
        self.assertEqual(p.sources[p.find("Check")["id"]], "  var_Axis := iRun; (* end_program *)\r\n")
        self.assertEqual(parse(ST.lower()).find("fb_count")["language"], "ST")

    def test_legacy_encoding_is_labeled_and_never_used_on_known_exports(self):
        text = GLOBALS.replace("42;", "42; (* Témoin *)")
        p = parse(text, "latin-1")
        self.assertEqual(structure.inspect(p)["latin1_fallback"], ["source.asc"])
        self.assertEqual(p.find("GVL")["variables"][1]["comment"], "Témoin")
        self.assertFalse(parse(text).legacy_encodings)
        zip_data = archive([("a.asc", text.encode("latin-1")), ("b.asc", PROGRAM.encode("utf-16"))])
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "mix.zip").write_bytes(zip_data)
            w = Workspace([root], output=root / "out")
            info = w.load("mix.zip")
            self.assertEqual(info["latin1_fallback"], ["a.asc"])
            self.assertFalse(info["editable"])
            self.assertEqual(w.current.find("Main")["language"], "ST")
        for raw in [
            codecs.BOM_UTF8 + text.encode("latin-1"),
            (HEADER + text).encode("latin-1"),
            b"(*\x81*)\n" + text.encode("latin-1"),
            codecs.BOM_UTF16_LE + b"x",
        ]:
            with self.assertRaises(ValueError):
                AscProject(raw, ".asc")

    def test_enum_alias_array_and_structure_queries(self):
        p = parse(TYPES)
        report = structure.dut(p, "Mode", limit=2)
        self.assertEqual(report["definition"], {"kind": "enum", "initial": "Idle"})
        self.assertEqual([r["value"] for r in report["items"]], [-1, None])
        self.assertEqual(report["next_offset"], 2)
        self.assertEqual(structure.dut(p, "RunState", offset=2)["items"][0]["value"], 7)
        axes = structure.dut(p, "Axes")
        self.assertEqual(axes["target"]["dimensions"], [{"lower": "-1", "upper": "1"}])
        self.assertEqual(axes["items"][0]["resolution"], "enum")
        self.assertEqual(axes["items"][1]["aliases"], ["Speed"])
        self.assertEqual(axes["items"][1]["base_type"], "INT")
        self.assertEqual(structure.inspect(p, "objects")["items"][0]["dut_kind"], "enum")
        self.assertEqual(structure.inspect(p)["declarations"], 2)

    def test_comparison_and_fingerprints_include_types(self):
        p = parse(TYPES)
        q = parse(TYPES.replace("-1,", "-2,").replace("Speed : INT", "Speed : DINT"))
        changes = compare(p, q)["differences"]
        self.assertEqual({x["name"] for x in changes}, {"Mode", "Speed"})
        for entry in changes:
            self.assertEqual(entry["different"], ["type_definition"])
            self.assertNotEqual(
                fingerprint(p.find(entry["name"]), None), fingerprint(q.find(entry["name"]), None)
            )

    def test_alias_loops_and_depth(self):
        p = parse("TYPE A : B;\nEND_TYPE\nTYPE B : A;\nEND_TYPE\n")
        self.assertEqual(structure.dut(p, "A")["target"]["resolution"], "cycle")
        self.assertTrue(structure.dut(p, "A")["incomplete"])
        self.assertEqual(structure.dut(p, "A", depth=1)["target"]["resolution"], "depth_limit")

    def test_invalid_fragments_do_not_silently_discard_text(self):
        for text in [
            "VAR_GLOBAL\n x : INT;\n",
            "VAR_GLOBAL !\nEND_VAR\n",
            "var_global\nx : INT\nend_var\n",
            GLOBALS + "unknown\n",
            "TYPE A : (x, X);\nEND_TYPE",
            "TYPE A : (x, y) := z;\nEND_TYPE",
            "TYPE A : (x,);\nEND_TYPE",
            "TYPE A: INT; B: WORD;\nEND_TYPE",
            "TYPE A: STRUCT\nx : INT;\nEND_TYPE",
            "TYPE A: STRUCT;\nEND_TYPE",
            "TYPE A : ARRAY [foo] of BYTE;\nEND_TYPE",
            "TYPE A : (x:=1.5);\nEND_TYPE",
        ]:
            with self.subTest(text=text):
                self.assertRaises(ValueError, parse, text)
