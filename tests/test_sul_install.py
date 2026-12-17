"""User-library registration is the navigator name plus path, independent of SUL bytes."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fpwin_mcp.sul_install import install_sul_if_needed, plan_install
from fpwin_mcp.workspace import Workspace
from tests.samples import native


class InstallTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "设备项目"
        self.project = self.root / "下板机" / "单轨单段.pro"
        self.lib = self.project.parent / "lib" / "标准库.sul"
        self.lib.parent.mkdir(parents=True)
        self.lib.write_bytes(b"opaque")
        self.path = r".\lib\标准库.sul"
        self.project.write_bytes(native(self.path))
        self.ws = Workspace([self.root], read_only=True)
        self.hook = Mock()

    def check(self, name="external", path=None):
        return self.ws.check_sul_install(name, path or self.path, str(self.project))

    def test_name_is_from_registration_not_filename(self):
        info = self.ws.load(self.project)
        self.assertEqual(info["user_libraries"], [dict(id=6, name="external", path=self.path)])
        self.assertEqual(info["libraries"].keys(), {self.path})
        with patch("fpwin_mcp.sul_codec.decode", side_effect=AssertionError):
            for path in [
                self.path,
                "lib/标准库.sul",
                r".\LIB\标准库.SUL",
                "lib/../lib/标准库.sul",
                str(self.lib),
            ]:
                with self.subTest(path=path):
                    result = self.ws.check_sul_install("EXTERNAL", path)
                    self.assertEqual(result["action"], "skip")
                    self.assertFalse(result["should_install"])
                    self.assertEqual(result["matches"], info["user_libraries"])
                    self.assertEqual(result["project_sha256"], info["sha256"])
        self.assertEqual(self.check("标准库")["reason"], "path_conflict")

    def test_skip_never_calls_installer_or_saves(self):
        before = self.project.read_bytes()
        for _ in range(2):
            done = install_sul_if_needed(self.project, "external", self.path, self.hook)
            self.assertFalse(done["installer_called"])
            self.assertEqual(done["reason"], "already_installed")
        self.hook.assert_not_called()
        self.assertEqual(self.project.read_bytes(), before)
        self.assertEqual(self.lib.read_bytes(), b"opaque")

    def test_same_name_different_file_even_if_same_bytes(self):
        other = self.lib.with_name("other.sul")
        other.write_bytes(self.lib.read_bytes())
        conflict = self.check(path=str(other))
        self.assertEqual((conflict["action"], conflict["reason"]), ("conflict", "name_conflict"))
        self.assertFalse(conflict["should_install"])
        with self.assertRaisesRegex(ValueError, "C5042"):
            install_sul_if_needed(self.project, "external", str(other), self.hook)
        with self.assertRaisesRegex(ValueError, "其他库名"):
            install_sul_if_needed(self.project, "renamed", self.path, self.hook)
        self.hook.assert_not_called()

    def test_already_registered_missing_file_and_unregistered_missing_file(self):
        self.lib.unlink()
        result = self.check()
        self.assertFalse(result["file_exists"])
        self.assertEqual(result["action"], "skip")
        self.assertIn("缺失", result["message"])
        self.project.write_bytes(native())
        result = self.check()
        self.assertEqual(result["action"], "blocked")
        self.assertFalse(result["should_install"])
        with self.assertRaisesRegex(ValueError, "不存在"):
            install_sul_if_needed(self.project, "external", self.path, self.hook)
        self.hook.assert_not_called()

    def test_one_install_then_skip_after_save(self):
        self.project.write_bytes(native())
        self.hook.side_effect = lambda name, path: self.project.write_bytes(native(path))
        first = install_sul_if_needed(self.project, "external", self.path, self.hook)
        self.assertTrue(first["installer_called"])
        self.assertEqual(first["action"], "install")
        again = install_sul_if_needed(self.project, "external", self.path, self.hook)
        self.assertEqual(again["action"], "skip")
        self.hook.assert_called_once_with("external", self.path)

    def test_unknown_snapshot_and_failed_installer(self):
        self.project.write_bytes(native())
        self.hook.side_effect = RuntimeError("cancelled")
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            install_sul_if_needed(self.project, "external", self.path, self.hook)
        self.assertTrue(self.check()["should_install"])
        with patch("fpwin_mcp.workspace.read_file", side_effect=PermissionError):
            with self.assertRaisesRegex(ValueError, "被占用"):
                install_sul_if_needed(self.project, "external", self.path, self.hook)
        self.hook.assert_called_once()

    def test_explicit_project_never_changes_session_and_rechecks_saved_file(self):
        self.project.write_bytes(native())
        self.ws.load(self.project)
        before = self.ws.status()
        self.project.write_bytes(native(self.path))
        self.assertRaisesRegex(ValueError, "已变化", self.ws.check_sul_install, "external", self.path)
        self.assertEqual(self.check()["action"], "skip")
        self.assertEqual(self.ws.status(), before)

    def test_fresh_project_before_object_import(self):
        # A new project with a root directory but no program objects.
        data = native()
        self.project.write_bytes(data[: data.index(b"\xfa\xfa", data.index(b"\xfa\xfa") + 2)])
        result = self.check("ABC标准库")
        self.assertEqual(result["action"], "install")
        self.assertTrue(result["file_exists"])
        self.assertIsNone(self.ws.status()["project"])

    def test_ambiguous_registrations_stop(self):
        registrations = [
            dict(id=5, name="ABC标准库", path=self.path),
            dict(id=6, name="abc标准库", path="lib/other.sul"),
        ]
        result = plan_install(self.project, "ABC标准库", self.path, registrations)
        self.assertEqual(result["action"], "conflict")
        self.assertEqual(len(result["matches"]), 2)

    def test_scope_and_project_type(self):
        for path in (
            "lib/bad.txt",
            r"\\remote\share\unknown.sul",
            "C:relative.sul",
            "../../outside.sul",
            "lib/NUL.sul",
            "lib/alias:stream.sul",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.check(path=path)
        self.assertRaises(ValueError, self.check, "  ")
        self.assertRaises(ValueError, self.ws.check_sul_install, "external", self.path, str(self.lib))
        self.assertRaises(ValueError, self.ws.check_sul_install, "external", self.path)
        self.project.write_bytes(b"damaged")
        self.assertRaises(ValueError, self.check)
