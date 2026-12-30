"""Synthetic Pro7 status tests. All process launches and window observations are simulated."""

import tempfile
import unittest
from concurrent.futures import Future
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fpwin_mcp import pro7
from fpwin_mcp.project import digest
from fpwin_mcp.workspace import Workspace
from tests.samples import gr7, native


class ClockFuture(Future):
    """Advance a synthetic monotonic clock only while the caller blocks."""

    def __init__(self):
        super().__init__()
        self.now = 0
        self.waits = []
        self.finish_at = None

    def result(self, timeout=None):
        if not self.done():
            if not timeout or timeout < 0 or len(self.waits) >= 150:
                raise AssertionError("unbounded wait or busy polling")
            self.waits.append(timeout)
            self.now += timeout
            if self.finish_at is not None and self.now >= self.finish_at:
                self.set_result(dict(state="compiled", passed=True))
        return super().result(0)


class DialogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.info = dict(batch_path=str(self.root / "test.scb"), started_at=0, pid=22, batch_locked=True)
        self.future = ClockFuture()
        self.jobs = pro7.Jobs(None)
        self.jobs.jobs["job"] = (self.info, self.future)
        clock = SimpleNamespace(monotonic=lambda: self.future.now, time=lambda: self.future.now)
        self.enterContext(patch.object(pro7, "time", clock))
        self.real_window_counts = pro7._window_counts
        self.windows = self.enterContext(
            patch.object(pro7, "_window_counts", return_value={"dialogs": 0})
        )

    def status(self, seconds=30):
        return self.jobs.status("job", wait_seconds=seconds)

    def test_starting_first_dialog_and_unchanged_long_poll(self):
        self.info.pop("pid")
        self.assertEqual(self.status(0)["progress"]["phase"], "starting")
        self.windows.assert_not_called()
        self.info["pid"] = 22
        self.windows.side_effect = [{"dialogs": 0}, {"dialogs": 0}, {"dialogs": 1}]
        result = self.status()
        self.assertEqual(result["state"], "running")
        self.assertEqual(result["progress"]["phase"], "dialog_before_log")
        self.assertTrue(result["progress"]["new_dialog"])
        self.assertTrue(result["progress"]["waiting_for_operator"])
        self.assertEqual(self.future.now, 0.5)
        self.windows.side_effect = None
        self.windows.return_value = {"dialogs": 1}
        self.assertFalse(self.status(0)["progress"]["new_dialog"])
        self.assertEqual(self.future.now, 0.5)
        self.assertFalse(self.status()["progress"]["new_dialog"])
        self.assertEqual(self.future.now, 30.5)
        self.assertEqual(len(self.future.waits), 122)

    def test_replaced_dialog_and_reappearance_without_disclosing_ids(self):
        first = dict(dialogs=1, _dialog_ids=(43210,))
        second = dict(dialogs=1, _dialog_ids=(43211,))
        self.windows.side_effect = [first, first, second, {"dialogs": 0}, second]
        self.assertTrue(self.status()["progress"]["new_dialog"])
        state = self.status()
        self.assertEqual(self.future.now, 0.25)
        self.assertTrue(state["progress"]["new_dialog"])
        self.assertNotIn("_dialog_ids", str(state))
        self.assertNotIn("43211", str(state))
        self.assertTrue(self.status()["progress"]["new_dialog"])
        self.assertEqual(self.future.now, 0.5)

    def test_closing_a_child_or_reordering_windows_does_not_wake(self):
        self.windows.side_effect = [
            dict(dialogs=2, _dialog_ids=(7, 8)),
            dict(dialogs=2, _dialog_ids=(8, 7)),
            dict(dialogs=1, _dialog_ids=(8,)),
            dict(dialogs=2, _dialog_ids=(8, 9)),
        ]
        self.assertTrue(self.status()["progress"]["new_dialog"])
        self.assertTrue(self.status()["progress"]["new_dialog"])
        self.assertEqual(self.future.now, 0.5)

    def test_confirmation_hashes_checked_only_once_per_reply(self):
        self.info.update(ide_exe="fpwinpro.exe", operation="compile")
        self.windows.return_value = dict(dialogs=1, _dialog_ids=(12345,))
        with (
            patch("fpwin_mcp.pro7.commands", return_value=b"checked"),
            patch("fpwin_mcp.pro7_dialog.classify", return_value=dict(matched=True)) as classify,
        ):
            self.assertTrue(self.status()["progress"]["dialog"]["matched"])
            classify.reset_mock()
            self.assertFalse(self.status(3)["progress"]["new_dialog"])
            classify.assert_called_once()
            self.assertEqual(self.future.now, 3)

    def test_unreadable_log_does_not_suggest_start_confirmation(self):
        self.windows.return_value = {"dialogs": 1}
        (self.root / "run.log").mkdir()
        state = self.status()
        self.assertEqual(state["progress"]["phase"], "dialog_log_unavailable")
        self.assertTrue(state["progress"]["log_unavailable"])
        self.assertNotIn("执行确认", state["notice"])

    def test_new_phase_and_log_read_only_on_return(self):
        self.windows.return_value = {"dialogs": 1}
        self.assertEqual(self.status()["progress"]["phase"], "dialog_before_log")
        self.info["staged_input_path"] = str(self.root / "test.pro")
        self.info["batch_path"] = str(self.root / "ALIAS~1" / "test.scb")
        (self.root / "run.log").write_text("online_rebuild\nprivate diagnosis", encoding="utf-16")
        state = self.status()
        self.assertEqual(state["progress"]["phase"], "dialog_during_batch")
        self.assertTrue(state["progress"]["new_dialog"])
        self.assertEqual(self.future.now, 0)
        with patch.object(pro7, "_log_stage", wraps=pro7._log_stage) as read:
            repeated = self.status(2)
            read.assert_called_once_with(self.root / "run.log")
        self.assertEqual(self.future.now, 2)
        self.assertFalse(repeated["progress"]["new_dialog"])
        self.assertEqual(repeated["progress"]["last_command"], "online_rebuild")
        self.assertNotIn("private diagnosis", str(repeated))

    def test_unavailable_window_sample_does_not_rearm_same_dialog(self):
        self.windows.side_effect = [{"dialogs": 1}, OSError(), {"dialogs": 1}]
        self.assertTrue(self.status()["progress"]["new_dialog"])
        self.assertTrue(self.status(0)["progress"]["window_state_unavailable"])
        self.assertFalse(self.status(0)["progress"]["new_dialog"])

    def test_terminal_wakes_waiter_and_wins_over_racing_dialog(self):
        self.future.finish_at = 0.75
        self.assertEqual(self.status()["state"], "compiled")
        self.assertEqual(self.future.now, 0.75)
        self.windows.reset_mock()
        self.assertNotIn("progress", self.status())
        self.windows.assert_not_called()

        def finish_during_probe(pid):
            self.future.set_result(dict(state="failed", reason="cancelled"))
            return {"dialogs": 1}

        self.future = ClockFuture()
        self.jobs.jobs["job"] = (self.info, self.future)
        self.windows.side_effect = finish_during_probe
        self.assertEqual(self.status()["state"], "failed")
        self.assertEqual(self.future.waits, [])

    def test_no_windows_after_process_exit(self):
        self.info["batch_locked"] = False
        result = self.status(0)
        self.assertEqual(result["progress"]["phase"], "verifying")
        self.assertFalse(result["progress"]["waiting_for_operator"])
        self.windows.assert_not_called()

    def test_only_visible_dialogs_of_this_process_and_no_window_text(self):
        gui = SimpleNamespace(
            EnumWindows=lambda visit, arg: [visit(h, arg) for h in (11, 12, 13, 14)],
            IsWindowVisible=lambda h: h != 13,
            GetClassName=lambda h: "#32770" if h != 12 else "Main",
            IsWindowEnabled=lambda h: h != 12,
            GetWindow=lambda h, flag: 12 if h == 11 and flag == 4 else 0,
            IsIconic=lambda h: h == 12,
        )
        process = SimpleNamespace(GetWindowThreadProcessId=lambda h: (0, 22 if h != 14 else 23))
        with patch.dict("sys.modules", {"win32gui": gui, "win32process": process}):
            self.windows.side_effect = self.real_window_counts
            state = self.status()
        counts = state["progress"]["windows"]
        self.assertEqual(counts["visible"], 2)
        self.assertEqual(counts["dialogs"], 1)
        self.assertEqual(counts["disabled"], 1)
        self.assertTrue(counts["windows"][0]["modal"])
        self.assertTrue(counts["windows"][1]["minimized"])
        self.assertNotIn("_dialog_ids", counts)


class BatchPlanTests(unittest.TestCase):
    def test_fixed_script_and_verified_input_are_visible_while_locked(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            ws = Workspace([root], root / "out")
            jobs = pro7.Jobs(ws)
            for operation in ("compile", "snapshot", "export", "import_gr7"):
                with self.subTest(operation=operation):
                    self.check_plan(root, ws, jobs, operation)

    def check_plan(self, root, ws, jobs, operation):
        is_gr7 = operation == "import_gr7"
        source = root / ("private.fpx" if is_gr7 else "private.pro")
        source.write_bytes(gr7() if is_gr7 else native(hardware={}))
        original = ws.load(source)["sha256"]
        script = pro7.commands(operation, r"C:\Synthetic\stage")
        release = Event()
        process = SimpleNamespace(pid=123, wait=lambda: 1 if release.wait(5) else 2)
        event = Mock()
        event.WaitForSingleObject.return_value = event.WAIT_OBJECT_0
        file = Mock()
        modules = {"win32event": event, "win32file": file, "win32con": Mock()}
        with (
            patch.dict("sys.modules", modules),
            patch.object(pro7, "locate", return_value=("fake", "7.7.5.0")),
            patch.object(pro7, "idle", return_value=True),
            patch.object(pro7, "staging", return_value=root),
            patch.object(pro7, "commands", return_value=script),
            patch.object(pro7.subprocess, "Popen", return_value=process),
            patch.object(pro7, "_window_counts", return_value={"dialogs": 1}),
        ):
            job = jobs.start(operation, original)
            try:
                self.assertEqual(job["state"], "running")
                self.assertTrue(job["batch_locked"])
                self.assertTrue(job["progress"]["new_dialog"])
                file.CreateFile.return_value.Close.assert_not_called()
                staged = Path(job["staged_input_path"])
                self.assertEqual(staged.name, "test" + source.suffix)
                self.assertEqual(digest(staged.read_bytes()), original)
                self.assertEqual(staged.with_name("test.scb").read_bytes(), script)
                self.assertEqual(job["batch_sha256"], digest(script))
                self.assertEqual(job["batch_plan"], script.decode("ascii").splitlines())
                self.assertNotIn(source.name, str(job))
                self.assertFalse(jobs.status(job["job_id"])["progress"]["new_dialog"])
            finally:
                release.set()
                result = jobs.status(job["job_id"], 5)
            self.assertEqual(result["state"], "failed")
            self.assertIn("退出码 1", result["reason"])
            self.assertFalse(result["batch_locked"])
            file.CreateFile.return_value.Close.assert_called_once()
            self.assertFalse(staged.exists())
            self.assertEqual(digest(source.read_bytes()), original)
