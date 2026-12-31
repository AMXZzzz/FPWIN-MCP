"""Session-locked native CSV flows with no IDE or device access."""

import ctypes
import unittest
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp import ide_csv, pro7_ide
from fpwin_mcp.project import Project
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
        opened = self.session.open(self.project.sha256, prepare_csv_import=True)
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

    def test_checked_copy_uses_original_declaration_ids(self):
        staged = Project(self.session.path.read_bytes())
        self.assertEqual(staged.find("McpCsvInput")["id"], self.project.find("GVL")["id"])
        self.assertEqual(staged.sources, self.project.sources)
        self.assertEqual(staged.tasks, self.project.tasks)
        token = self.plan["plan_sha256"]
        self.launch()
        with self.assertRaises(ValueError):
            self.session.save_checked(self.key, token, "Early")
        checked = self.session.export(
            self.key, self.session.status()["window_token"], verify_import=True
        )
        self.assertTrue(checked["can_save_checked_copy"])
        self.session.path.write_bytes(b"Unusable IDE save")
        for key, plan in ((self.key, "wrong"), ("other", token)):
            with self.assertRaises(ValueError):
                self.session.save_checked(key, plan, "Rejected")
        saved = self.session.save_checked(self.key, token, "Validated")
        self.assertTrue(saved["verified_native_csv"])
        self.assertFalse(saved["uses_ide_saved_project"])
        candidate = Project(Path(saved["path"]).read_bytes())
        self.assertEqual(candidate.sha256, self.session.imported.sha256)
        self.assertEqual(candidate.objects, self.project.objects)
        self.assertEqual(candidate.sources, self.project.sources)
        self.assertEqual(
            candidate.find("GVL")["variables"][0]["id"], self.project.find("GVL")["variables"][0]["id"]
        )
        self.assertEqual(candidate.find("GVL")["variables"][0]["initial"], "3")
        self.assertEqual(self.ws.path.read_bytes(), self.project.binary)
        Path(checked["csv_path"]).write_bytes(self.session.baseline)
        with self.assertRaisesRegex(ValueError, "复核表已变化"):
            self.session.save_checked(self.key, token, "Forged")
        self.assertFalse((self.ws.output / "Forged").exists())

    def test_locked_copy_requires_matching_backup(self):
        source = self.session.path
        backup = source.with_suffix(".bak")
        original = pro7_ide.read_file

        def locked(p, *args):
            if p == source:
                raise PermissionError("held by IDE")
            return original(p, *args)

        with patch("fpwin_mcp.pro7_ide.read_file", side_effect=locked):
            backup.write_bytes(self.project.binary)
            with self.assertRaisesRegex(ValueError, "另行保存"):
                self.session.inspect_import(self.key, str(self.file))
            backup.write_bytes(source.read_bytes())
            plan = self.session.inspect_import(self.key, str(self.file))
            self.assertEqual(self.plan, plan)
            self.backend.dialog = "unknown"
            with self.assertRaises(ValueError):
                self.session.inspect_import(self.key, str(self.file))

    def test_rename_is_explicit_and_only_in_disposable_copy(self):
        normal = pro7_ide.Session(self.ws, Native())
        opened = normal.open(self.project.sha256)
        self.assertTrue(opened["requires_csv_preparation"])
        self.assertEqual(normal.path.read_bytes(), self.project.binary)
        normal.export(normal.key, opened["window_token"], allow_compile=True)
        with self.assertRaisesRegex(ValueError, "prepare_csv_import"):
            normal.inspect_import(normal.key, str(self.file))
        self.assertEqual(
            ide_csv.rehearsal(self.project).objects, Project(self.session.path.read_bytes()).objects
        )
        altered = Project(self.project.binary)
        altered.sources[57] = "Total := GVL.Total;"
        with self.assertRaises(ValueError):
            ide_csv.rehearsal(altered)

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

    def test_five_buttons_and_disabled_progress_owner(self):
        self.handles.append(10)
        self.children[:] = [3, 4, 5, 6, 7, 8, 11]
        self.text.update(
            {
                2: "Control FPWIN Pro7",
                10: "导入CSV文件",
                3: "变量 'A'已经存在于全局变量列表里。\r\n替换存在的变量吗?",
                4: "是(&Y)",
                5: "否",
                6: "取消",
                7: "全是",
                8: "全否",
                11: "",
            }
        )
        self.gui.GetClassName.side_effect = lambda h: (
            "Frame" if h == 1 else "#32770" if h in (2, 10) else "Static" if h in (3, 11) else "Button"
        )
        self.gui.GetDlgCtrlID.side_effect = {
            3: 5459,
            4: 1,
            5: 7,
            6: 2,
            7: 5457,
            8: 5458,
            11: 5430,
        }.__getitem__
        owners = {2: 1, 10: 2}
        self.gui.GetWindow.side_effect = lambda h, k: owners[h]
        self.gui.IsWindowEnabled.side_effect = lambda h: h not in (1, 2)

        def act():
            self.driver.respond(self.proc, self.path, (1, 2, 10), "replace", "A")

        act()
        self.gui.PostMessage.assert_called_once_with(4, 0xF5, 0, 0)
        owners[10] = 1
        with self.assertRaises(ValueError):
            act()
        owners[10] = 2
        self.text[4] = "全是"
        with self.assertRaises(ValueError):
            act()
        self.assertEqual(self.gui.PostMessage.call_count, 1)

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
