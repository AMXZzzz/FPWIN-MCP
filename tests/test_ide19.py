"""Isolated loader errors, prompt evidence, and synthetic 7.5 record layouts."""

import codecs
import io
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from fpwin_mcp import components, pro7_dialog, structure
from fpwin_mcp.asc import AscProject
from fpwin_mcp.project import Project, digest
from fpwin_mcp.workspace import Workspace
from tests.samples import GLOBALS, HEADER, ST


class LocalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp).resolve()

    def test_load_classification(self):
        program = self.root / "test.exe"
        program.write_bytes(b"simulator")
        backend = (Mock(name=self.tmp), program, digest(program.read_bytes()))
        backend[0].name = self.tmp
        for result, output, expected in [
            (0, b"x86\r\n", "loaded"),
            (0, b"", "probe_failed"),
            (3, b"", "file_changed"),
            (4, b"126", "dependency_missing"),
            (4, b"193", "bad_image"),
            (4, b"1114", "initialization_failed"),
            (6, b"", "path_mismatch"),
            (99, b"", "probe_failed"),
        ]:
            answer = subprocess.CompletedProcess([], result, stdout=output)
            with patch.object(subprocess, "run", return_value=answer):
                self.assertEqual(components._load(backend, "sc_base.dll", "id")["state"], expected)
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("probe", 8)):
            self.assertEqual(components._load(backend, "sc_base.dll", "id")["state"], "timeout")
        program.write_bytes(b"edited")
        with self.assertRaises(ValueError):
            components._load(backend, "sc_base.dll", "id")

    def test_unrelated_or_unverified_module_not_started(self):
        rows = [
            dict(file=k, state="match" if k == "mew_lib.dll" else "missing") for k in components.MODULES
        ]
        sha = next(iter(components.MODULES["mew_lib.dll"]))
        with (
            patch.object(
                components.native_bridge,
                "component",
                return_value=(self.root / "else" / "mew_lib.dll", None, sha),
            ) as checked,
            patch.object(components.native_bridge, "build") as build,
        ):
            status = components.diagnose(self.root / "fpwinpro.exe", "7.7.4.0", rows)
        build.assert_not_called()
        checked.assert_called_once()
        self.assertFalse(status["all_loaded"])
        self.assertEqual(status["components"][2]["state"], "unavailable")

    def test_prompt_bound_to_one_locked_script_and_source(self):
        script = b"verified"
        path = self.root / "test.scb"
        source = self.root / "test.pro"
        path.write_bytes(script)
        source.write_bytes(b"copy")
        job = dict(
            pid=17,
            ide_exe="fpwinpro.exe",
            batch_locked=True,
            batch_path=str(path),
            staged_input_path=str(source),
            batch_sha256=digest(script),
            source_sha256=digest(b"copy"),
        )
        title = f"Do you really want to execute batch file '{path}' ?"
        with patch.object(pro7_dialog, "_question", return_value=title) as question:
            self.assertTrue(pro7_dialog.classify(job, (35,), script)["matched"])
            self.assertFalse(pro7_dialog.classify(job, (35, 39), script)["matched"])
            self.assertFalse(
                pro7_dialog.classify(job | dict(batch_locked=False), (35,), script)["matched"]
            )
            self.assertFalse(pro7_dialog.classify(job, (35,), b"altered")["matched"])
            question.assert_called_once_with(17, 35, "fpwinpro.exe")
            for text in [title + " extra", title.replace("test.scb", "test.scb.fake"), "other"]:
                question.return_value = text
                result = pro7_dialog.classify(job, (35,), script)
                self.assertFalse(result["matched"])
                self.assertNotIn(text, str(result))
            question.return_value = title
            source.write_bytes(b"changed")
            self.assertFalse(pro7_dialog.classify(job, (35,), script)["matched"])

    def test_synthetic_75_never_opens_in_writer(self):
        demo = (Path(__file__).resolve().parents[1] / "demo/Legacy.pro").read_bytes()
        workspace = Workspace([self.root], self.root / "out")
        for version in structure.LISTED_75:
            raw = demo.replace(b"7.7.4.0", version.encode())
            asc = (HEADER.replace("7.7.4.0", version) + ST).encode("utf-8-sig")
            zipped = io.BytesIO()
            with zipfile.ZipFile(zipped, "w") as archive:
                archive.writestr("Demo.asc", asc)
            for suffix, data in [(".pro", raw), (".asc", asc), (".zip", zipped.getvalue())]:
                path = self.root / ("old" + suffix)
                path.write_bytes(data)
                p = workspace.inspection(path)
                info = structure.inspect(p)
                self.assertEqual(info["version"], version)
                self.assertTrue(info["inspection_only"])
                self.assertTrue(info["listed_release"])
                self.assertTrue(structure.inspect(p, "objects")["items"])
                with self.assertRaises(ValueError):
                    workspace.load(path)
                if suffix == ".pro":
                    with self.assertRaises(ValueError):
                        Project(data)
                else:
                    with self.assertRaises(ValueError):
                        p.render({})
                self.assertEqual(path.read_bytes(), data)
        with self.assertRaises(ValueError):
            AscProject(asc.replace(version.encode(), b"7.6.3.0"), ".asc", inspection=True)
        with self.assertRaises(ValueError):
            structure.StructureProject(raw.replace(version.encode(), b"7.5.XXX"))
        other = structure.StructureProject(raw.replace(version.encode(), b"7.5.9.0"))
        self.assertFalse(structure.inspect(other)["listed_release"])

    def test_75_unicode_exports_and_inconsistent_archive(self):
        self.assertEqual(len(set(structure.LISTED_75)), 9)
        for ver in structure.LISTED_75:
            header = HEADER.replace("7.7.4.0", ver)
            for bom, charset in [(codecs.BOM_UTF16_LE, "utf-16le"), (codecs.BOM_UTF16_BE, "utf-16be")]:
                with self.subTest(version=ver, encoding=charset):
                    content = io.BytesIO()
                    with zipfile.ZipFile(content, "w", compression=zipfile.ZIP_DEFLATED) as z:
                        z.writestr("导出/变量.asc", bom + (header + GLOBALS).encode(charset))
                        z.writestr("导出/程序.asc", (header + ST).encode("utf-8-sig"))
                    obj = AscProject(content.getvalue(), ".zip", inspection=True)
                    self.assertEqual(structure.inspect(obj, "variables", "Globals")["total"], 5)
                    self.assertIn(
                        "value + 1", "".join(structure.inspect(obj, "source", "FB_Count")["items"])
                    )
                    self.assertEqual(structure.inspect(obj)["version"], ver)
                    with self.assertRaises(ValueError):
                        obj.render({})
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            for version in ("7.5.2.0", "7.5.2.1"):
                z.writestr(f"{version}.asc", HEADER.replace("7.7.4.0", version) + ST)
        with self.assertRaisesRegex(ValueError, "版本不一致"):
            AscProject(data.getvalue(), ".zip", inspection=True)

    def test_synthetic_75_sfc_and_task_inspection(self):
        from fpwin_mcp.pro7 import read_project
        from fpwin_mcp.sfc import read_chart

        p = self.root / "old.pro"
        data = (Path(__file__).resolve().parents[1] / "demo/Sequence.pro").read_bytes()
        p.write_bytes(data.replace(b"7.7.4.0", b"7.5.1.0"))
        ws = Workspace([self.root], self.root / "copies")
        old = ws.inspection(p)
        self.assertEqual(
            structure.inspect(old, "tasks", "Programs")["items"][0]["programs"],
            ["TraceCycle", "InspectCycle"],
        )
        self.assertEqual(read_chart(old, old.find("InspectCycle"))["resolved_conditions"], 7)
        self.assertTrue(structure.inspect(old, "source", "TraceCycle")["inspection_only"])
        with self.assertRaises(ValueError):
            read_project(p.read_bytes())
        self.assertFalse(ws.output.exists())
