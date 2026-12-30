"""Exercise the single-use grant without invoking a real IDE or clicking a window."""

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fpwin_mcp import pro7
from fpwin_mcp import pro7_dialog as dialog
from fpwin_mcp.new_project import plan
from fpwin_mcp.project import Project


class Confirmation(unittest.TestCase):
    def test_grant_is_bound_to_first_job(self):
        sha = "2" * 64
        value = "compile:" + sha
        for op, token, libs in [
            ("export", sha, {}),
            ("compile", "3" * 64, {}),
            ("compile", sha, {"lib": "digest"}),
        ]:
            grant = dialog.Approval(value)
            self.assertFalse(grant.consume(op, token, libs))
            self.assertFalse(grant.consume("compile", sha, {}))
        grant = dialog.Approval(value)
        self.assertTrue(grant.consume("compile", sha, {}))
        self.assertFalse(grant.consume("compile", sha, {}))
        grant = dialog.Approval(value)
        grant.expires = 0
        self.assertFalse(grant.consume("compile", sha, {}))
        self.assertRaises(ValueError, dialog.Approval, "compile:*")
        self.assertRaises(ValueError, dialog.Approval, "open:" + sha)
        self.assertRaises(ValueError, pro7.Jobs, Mock(read_only=True), value)

    def test_confirm_once_or_manual(self):
        base = str(Path(".staging-pro7-fixture").absolute())
        before = ({"phase": "dialog_before_log"}, ("dialog_before_log", 1, (123,)))
        changed = (before[0], ("dialog_before_log", 1, (456,)))
        logged = ({"phase": "dialog_during_batch"}, ("dialog_during_batch", 1, (123,)))
        empty_log = (before[0] | {"log_idle_seconds": 0}, before[1])
        proc = Mock(pid=45)
        proc.poll.return_value = None
        for matched, second, mode in [
            (True, before, "sent"),
            (True, changed, "manual"),
            (True, logged, "manual"),
            (True, empty_log, "manual"),
            (False, before, "manual"),
        ]:
            job = dict(
                pid=45,
                batch_locked=True,
                operation="compile",
                batch_path=str(Path(base) / "test.scb"),
                startup_confirmation="armed",
            )
            with (
                patch.object(pro7, "_sample_progress", side_effect=[before, second]),
                patch.object(pro7, "commands", return_value=b"checked"),
                patch.object(dialog, "classify", return_value={"matched": matched}),
                patch.object(dialog, "_answer", return_value=True) as send,
            ):
                dialog.confirm_startup(job, proc, b"checked")
                dialog.confirm_startup(job, proc, b"checked")
                self.assertEqual(job["startup_confirmation"], mode)
                self.assertEqual(send.call_count, int(mode == "sent"))

    def test_disabled_and_failed_are_never_retried(self):
        with patch.object(dialog, "_answer") as send:
            for job in [{}, {"startup_confirmation": "sent"}, {"startup_confirmation": "attempted"}]:
                dialog.confirm_startup(job, None, b"")
            send.assert_not_called()

    def test_exact_owned_button_and_final_question(self):
        gui = Mock()
        gui.GetDlgItem.return_value = 23
        gui.GetParent.return_value = 12
        gui.GetClassName.return_value = "Button"
        gui.GetDlgCtrlID.return_value = 6
        process = Mock()
        process.GetWindowThreadProcessId.return_value = (1, 5)
        dll = Mock()
        send = dll.return_value.SendMessageTimeoutW
        send.return_value = 1
        info = dict(pid=5, ide_exe="test", batch_path=r"C:\check\test.scb")
        with (
            patch.dict("sys.modules", {"win32gui": gui, "win32process": process}),
            patch.object(
                dialog,
                "_question",
                return_value="Do you really want to execute batch file 'C:\\check\\test.scb' ?",
            ) as question,
            patch.object(dialog.ctypes, "WinDLL", dll, create=True),
        ):
            self.assertTrue(dialog._answer(info, 12))
            self.assertEqual(send.call_args.args[:2], (23, 0xF5))
            send.reset_mock()
            process.GetWindowThreadProcessId.return_value = (1, 6)
            self.assertRaises(ValueError, dialog._answer, info, 12)
            process.GetWindowThreadProcessId.return_value = (1, 5)
            question.return_value = "Do you really want to execute batch file 'C:\\other\\test.scb' ?"
            self.assertRaises(ValueError, dialog._answer, info, 12)
            send.assert_not_called()


class TCPSettings(unittest.TestCase):
    def test_both_et_profiles_and_unknown_values(self):
        edits = dict(
            tcp_packet_lifetime="7.0",
            tcp_retry_timer="2.5",
            ip_reassembly_timeout="0.4",
            tcp_receive_timeout="0.030",
        )
        for model in ("ET", "FP0H_ET"):
            _, p = plan(dict(model=model, ethernet={"network": edits}))
            q = Project(p.binary)
            items = q.config.ethernet()["settings"]
            self.assertEqual({k: items[k]["value"] for k in edits}, edits)
            full = q.config.ethernet("all")
            self.assertEqual(full["total"], full["editable"] + len(full["read_only_ids"]))
            self.assertEqual(q.config.ethernet("all", True)["editable"], 0)
            self.assertRaises(ValueError, q.config.ethernet_changes, {"all": {"562": "6.5"}})
            self.assertRaises(ValueError, q.config.validate, "system:567", "0.03")
            self.assertRaises(ValueError, q.config.validate, "system:564", "999.0")
