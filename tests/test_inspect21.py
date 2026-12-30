import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp import components, structure
from fpwin_mcp.asc import AscProject
from fpwin_mcp.container_report import report
from fpwin_mcp.project import Project
from fpwin_mcp.workspace import Workspace
from tests.test_project_export import exported

DEMO = Path(__file__).resolve().parents[1] / "demo"
RAW = (DEMO / "Mixed.pro").read_bytes()
FULL = exported(Project(RAW))
HEAD = FULL.split("(*FPWIN")[0]


class ConfigurationTests(unittest.TestCase):
    def test_no_program_export_preserves_declared_tasks(self):
        prefix = FULL[: FULL.index("PROGRAM Program_1")]
        config = FULL[FULL.index("(*$GVL_NAME:") :].replace(
            "PROGRAM Program_1 WITH Programs: scProgramType", ""
        )
        p = AscProject((prefix + config).encode("utf-16"), ".asc")
        self.assertTrue(p.configuration_only)
        report = structure.inspect(p)
        self.assertEqual((report["tasks"], report["assigned_tasks"]), (1, 0))
        task = structure.inspect(p, "tasks", name="Programs")["items"][0]
        self.assertEqual((task["priority"], task["programs"]), ("31", []))
        self.assertTrue(AscProject(prefix.encode("utf-8"), ".asc").configuration_only)
        self.assertRaises(ValueError, AscProject, (prefix + "UNKNOWN").encode(), ".asc")
        full = AscProject(FULL.encode(), ".asc")
        self.assertFalse(full.configuration_only)
        self.assertEqual(structure.inspect(full, "tasks")["items"][0]["programs"], ["Program_1"])

    def test_header_read_only(self):
        for codec in ["utf-16", "utf-8-sig", "utf-8"]:
            a = AscProject(HEAD.encode(codec), ".asc")
            for p in (a, AscProject(FULL.encode(codec), ".asc")):
                meta = structure.inspect(p, "configuration", offset=1, limit=1)
                self.assertEqual(meta["items"][0]["attributes"]["PlcType"], "FP-XH_ET,32k")
                self.assertEqual(meta["items"][0]["parent_id"], 1)
            self.assertTrue(structure.inspect(a)["configuration_only"])
            self.assertEqual(structure.inspect(a, "tree")["total"], 2)
            with self.assertRaises(ValueError):
                a.render({})
            with self.assertRaises(ValueError):
                structure.inspect(a, "source", "Program_1")

    def test_structure_and_redaction(self):
        extra = "BEGIN_OBJECT PORT\nName=端口\nPassword=demo_secret\nEND_OBJECT PORT\n"
        text = HEAD.replace("END_OBJECT PROJECT", extra + "END_OBJECT PROJECT")
        p = AscProject(text.encode(), ".asc")
        self.assertNotIn("demo_secret", json.dumps(structure.inspect(p, "tree")))
        for bad in [
            text.replace("END_OBJECT PORT", "END_OBJECT PLC"),
            text + "PROGRAM X",
            text.replace("Name=端口", "Name=1\nName=2"),
            text.replace("Version=", "Version=x"),
        ]:
            with self.assertRaises(ValueError):
                AscProject(bad.encode(), ".asc")

    def test_saved_zip_and_workspace(self):
        f = io.BytesIO()
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("config.asc", HEAD.encode())
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / "config.zip").write_bytes(f.getvalue())
            w = Workspace([root], read_only=True)
            self.assertFalse(w.load("config.zip")["editable"])
            self.assertEqual(w.inspection().plc, "FP-XH_ET,32k")
            self.assertTrue(w.inspection("config.zip").inspection)
        with zipfile.ZipFile(f, "a") as z:
            z.writestr("code.asc", FULL.encode())
        with self.assertRaises(ValueError):
            AscProject(f.getvalue(), ".zip")

    def test_container(self):
        w = Workspace([DEMO], read_only=True)
        w.load("Sequence.pro")
        self.assertEqual(w.container_report("Mixed.pro")["total"], 10)
        self.assertEqual(w.container_report("")["verified_indexes"]["SCOBJ_TAB"]["active"], 70)
        self.assertEqual(report(RAW, 0, 2)["next_offset"], 2)
        self.assertIn("file_length", report(RAW[:-2])["issues"])
        self.assertFalse(report(RAW)["issues"])
        self.assertNotIn("Program_1", json.dumps(report(RAW)))
        with self.assertRaises(ValueError):
            w.container_report("Reference.asc")

    def test_unknown_pxmew_never_loaded(self):
        with (
            patch.object(components.native_bridge, "component", side_effect=ValueError("unknown")),
            patch.object(components, "_load") as call,
        ):
            self.assertEqual(components.diagnose_pxmewnet()["state"], "unavailable")
            call.assert_not_called()

    def test_container_string_paging_and_offsets(self):
        whole = report(RAW, strings=True, limit=500)
        self.assertEqual(whole["header_hex"], RAW[:16].hex())
        self.assertNotIn("header_hex", report(RAW))
        first = report(RAW, strings=True, limit=3)
        self.assertEqual(first["next_offset"], 3)
        self.assertEqual(report(RAW, 3, 3, strings=True)["items"], whole["items"][3:6])
        self.assertTrue({"ascii", "utf-16le"} == {i["encoding"] for i in whole["items"]})
        for row in whole["items"]:
            i = row["byte_offset"]
            self.assertEqual(RAW[i : i + row["byte_length"]].decode(row["encoding"]), row["value"])
        obj = report(RAW, strings=True, query="program_1")
        self.assertEqual(obj["total"], 1)
        self.assertEqual(obj["items"][0]["value"], "Program_1")
        self.assertEqual(obj["items"][0]["type_code"], 15)
        self.assertEqual(
            structure.inspect(Project(RAW), "container_strings", "program_1")["items"], obj["items"]
        )
        with self.assertRaises(ValueError):
            report(RAW[:-1], strings=True)

    def test_container_strings_only_live_names(self):
        unused = b"UnrelatedContent"
        self.assertFalse(
            any(
                i["value"] == "UnrelatedContent"
                for i in report(RAW[: -len(unused)] + unused, strings=True)["items"]
            )
        )
        replaced = RAW.replace("Program_1".encode("utf-16le"), "输送段_1_004".encode("utf-16le"))
        self.assertEqual(report(replaced, strings=True, query="输送段")["total"], 1)
        path = RAW.replace("Program_1".encode("utf-16le"), "C:/secret".encode("utf-16le"))
        self.assertEqual(report(path, strings=True, query="secret")["total"], 0)
