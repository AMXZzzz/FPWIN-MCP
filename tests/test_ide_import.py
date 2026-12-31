"""Session-locked native CSV flows with no IDE or device access."""

import ctypes
import unittest
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp import ide_csv, pro7_ide
from tests import test_project_csv as fixtures


class Native(fixtures.Fake):
    replacement = "Total"

    def observe(self, proc, path):
        state, handles = super().observe(proc, path)
        if self.dialog == "replace":
            state["variable"] = self.replacement
        return state, handles

    def act(self, proc, path, ids, action):
        super().act(proc, path, ids, action)
        if action == "import":
            self.dialog = "import"

    def respond(self, proc, path, handles, kind, target):
        if kind == "import":
            self.staged = target.read_bytes()
            self.dialog = "replace"
            self.actions.append("choose")
        elif kind == "replace":
            self.actions.append("replace_" + target)
            self.dialog = None
        elif kind == "export" and "replace_Total" in self.actions:
            target.write_bytes(self.staged)
            self.dialog = None
        else:
            super().respond(proc, path, handles, kind, target)


class Imports(unittest.TestCase):
    def setUp(self):
        fixtures.Variables.setUp(self)
        self.backend = Native()
        self.backend.prompt = "export"
        self.session = pro7_ide.Session(self.ws, self.backend)
        self.enterContext(
            patch("fpwin_mcp.pro7.locate", return_value=(self.root / "mock.exe", "7.7.5.0"))
        )
        self.enterContext(patch("fpwin_mcp.pro7.idle", return_value=True))
        self.enterContext(patch("fpwin_mcp.pro7_ide._menu_supported", return_value=True))
        self.enterContext(patch("fpwin_mcp.pro7_ide.time.sleep", return_value=None))
        opened = self.session.open(self.project.sha256)
        self.key = opened["session_id"]
        self.assertTrue(self.session.export(self.key, opened["window_token"])["verified"])
        self.file.write_text(
            fixtures.EDITED.replace("Demo.pro", str(self.session.path)), encoding="utf-16"
        )
        self.plan = self.session.inspect_import(self.key, str(self.file))

    def launch(self, confirm=True):
        return self.session.import_csv(
            self.key,
            self.session.status()["window_token"],
            str(self.file),
            self.plan["plan_sha256"],
            confirm,
        )

    def test_approved_once_and_reexport(self):
        self.assertEqual(self.plan["cleared_auto_addresses"], 3)
        self.assertEqual(self.plan["replace_globals"], ["Total"])
        submitted = self.launch()
        self.assertEqual(submitted["replace_requested"], ["Total"])
        self.assertFalse(submitted["verified"])
        self.assertFalse(submitted["requires_attention"])
        self.assertNotIn("DT324", self.backend.staged.decode("utf-16"))
        self.assertIn("MainDemo.State;;;INT;4;", self.backend.staged.decode("utf-16"))
        self.assertEqual(self.backend.staged, Path(submitted["import_path"]).read_bytes())
        with self.assertRaises(ValueError):
            self.launch()
        result = self.session.export(self.key, self.session.status()["window_token"], verify_import=True)
        self.assertEqual(result["against"], "import_plan")
        self.assertTrue(result["verified"])
        self.assertEqual(self.ws.path.read_bytes(), self.project.binary)
        Path(result["csv_path"]).write_bytes(self.session.baseline)
        self.assertFalse(self.session.verify(self.key, True)["verified"])

    def test_saved_copy_requires_actual_project_change(self):
        self.launch()
        self.session.export(self.key, self.session.status()["window_token"], verify_import=True)
        with self.assertRaises(ValueError):
            self.session.verify(self.key, True, verify_saved_copy=True)
        self.session.path.write_bytes(self.session.imported.binary)
        result = self.session.verify(self.key, True, verify_saved_copy=True)
        self.assertTrue(result["saved_copy_verified"])
        self.assertEqual(result["saved_sha256"], self.session.imported.sha256)
        self.assertIn('COMMENT;""', self.backend.staged.decode("utf-16"))
        self.assertEqual(self.ws.path.read_bytes(), self.project.binary)

    def test_no_grant(self):
        result = self.launch(False)
        self.assertTrue(result["requires_attention"])
        self.assertFalse(result["verified"])
        self.assertEqual(self.backend.actions[-1], "choose")

    def test_wrong_prompt(self):
        self.backend.replacement = "LocalB"
        result = self.launch()
        self.assertTrue(result["requires_attention"])
        self.assertEqual(result["replace_requested"], [])

    def test_changed_after_preview(self):
        self.file.write_text(self.file.read_text("utf-16").replace("本地", "另一个"), encoding="utf-16")
        with self.assertRaisesRegex(ValueError, "计划"):
            self.launch()
        self.assertNotIn("import", self.backend.actions)

    def test_owner_and_extra_metadata_never_passed(self):
        before = self.file.read_text("utf-16")
        for edit in [
            before.replace("DT3245", "DT3247"),
            before.replace("SECTION;TYPE", "EXTRA;VALUE\nSECTION;TYPE"),
            before.replace("MainDemo.State", "Other.State"),
        ]:
            self.file.write_text(edit, encoding="utf-16")
            with self.assertRaises(ValueError):
                self.session.inspect_import(self.key, str(self.file))
        self.session.path.write_bytes(b"unexpected")
        with self.assertRaisesRegex(ValueError, "另行保存"):
            self.launch()
        self.assertNotIn("import", self.backend.actions)

    def test_reject_other_session_and_overwrite(self):
        with self.assertRaises(ValueError):
            self.session.inspect_import("another", str(self.file))
        with self.assertRaises(FileExistsError), ide_csv.pinned(self.file, b"changed"):
            self.fail()
        self.assertNotEqual(self.file.read_bytes(), b"changed")

    def test_maximize_wait_and_bound(self):
        with self.assertRaises(ValueError):
            self.session.status(31)
        result = self.session.manage(self.key, self.session.status(1)["window_token"], "maximize")
        self.assertEqual(result["requested"], "maximize")


class DialogTests(unittest.TestCase):
    def setUp(self):
        fixtures.WindowsMessageTests.setUp(self)
        self.handles.append(2)

    def test_verified_import_path_and_command(self):
        self.handles.pop()
        self.driver.act(self.proc, self.path, (1,), "import")
        self.gui.PostMessage.assert_called_once_with(1, 0x111, pro7_ide.IMPORT_ALL, 0)
        self.handles.append(2)
        self.text[2] = "从文件导入"
        self.text[4] = "打开(&O)"
        self.target.write_bytes(b"test")

        def fill(h, msg, w, ptr, flags, timeout):
            self.text[h] = ctypes.wstring_at(ptr)

        self.gui.SendMessageTimeout.side_effect = fill
        self.driver.respond(self.proc, self.path, (1, 2), "import", self.target)
        self.assertEqual(self.text[3], str(self.target))
        self.gui.PostMessage.assert_called_with(4, 0xF5, 0, 0)

    def test_exact_name_only(self):
        self.text.update(
            {
                2: "警告",
                3: "变量 'A'已经存在于全局变量列表里。\r\n替换存在的变量吗?",
                4: "是(&Y)",
                5: "否(&N)",
            }
        )
        self.children.append(5)
        self.gui.GetClassName.side_effect = {
            1: "Frame",
            2: "#32770",
            3: "Static",
            4: "Button",
            5: "Button",
        }.__getitem__
        self.gui.GetDlgCtrlID.side_effect = {3: -1, 4: 6, 5: 7}.__getitem__

        def confirm(name):
            self.driver.respond(self.proc, self.path, (1, 2), "replace", name)

        with self.assertRaises(ValueError):
            confirm("B")
        self.gui.PostMessage.assert_not_called()
        confirm("A")
        self.gui.PostMessage.assert_called_once_with(4, 0xF5, 0, 0)
        self.text[3] = "确实想导入变量的地址信息?"
        with self.assertRaises(ValueError):
            confirm("A")
        self.assertEqual(self.gui.PostMessage.call_count, 1)
