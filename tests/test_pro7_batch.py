"""Drive real per-job scheduling with a synthetic IDE executor."""

import unittest
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fpwin_mcp import pro7
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace
from tests.samples import native


class BatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.a, self.b = (root / "A.pro", root / "B.pro")
        self.raw = native(hardware={})
        self.a.write_bytes(self.raw)
        self.b.write_bytes(self.raw)
        self.steps = [dict(operation="compile", path="A.pro"), dict(operation="export", path="B.pro")]
        self.ws = Workspace([root], root / "out")
        self.jobs = pro7.Jobs(self.ws)
        self.batches = self.jobs.batches
        self.plan = self.batches.preview(self.steps)["plan_sha256"]

    def test_native_job_order_and_history(self):
        executed = []

        def run(snap, op, info, exe, stage, base, script):
            executed.append((snap.path, op))
            self.assertEqual((stage / "test.pro").read_bytes(), self.raw)
            return dict(state=("compiled" if op == "compile" else "exported"), diagnostics=[{"line": 1}])

        self.ws.load(self.b)
        with (
            patch.object(pro7, "locate", return_value=("fake", "7.7.4.0")),
            patch.object(pro7, "idle", return_value=True),
            patch.object(pro7, "staging", return_value=self.root),
            patch.object(pro7, "commands", return_value=b"offline"),
            patch.object(pro7, "execute", run),
        ):
            first = self.batches.advance(self.plan, 1)
            self.assertEqual(self.ws.path, self.b)
            self.assertEqual(first["step"], 1)
            result = self.batches.advance(self.plan, 2, first["job_id"])
            self.assertEqual(result["state"], "exported")
            with self.assertRaises(ValueError):
                self.batches.advance(self.plan, 2, first["job_id"])
        self.assertEqual(executed, [(self.a, "compile"), (self.b, "export")])
        page = self.batches.history(limit=1, plan_sha256=self.plan)
        self.assertEqual((page["total"], page["next_offset"]), (2, 1))
        self.assertEqual(page["items"][0]["step"], 2)
        self.assertEqual(self.batches.history(offset=1)["items"][0]["diagnostic_total"], 1)

    def test_wait_failure_and_unrelated_predecessor(self):
        future = Future()
        info = dict(operation="compile", step=1, plan_sha256=self.plan)
        self.jobs.jobs["first"] = (info, future)
        self.assertEqual(self.batches.history()["items"][0]["state"], "running")
        for previous in ("", "first", "wrong"):
            with self.assertRaises(ValueError):
                self.batches.advance(self.plan, 2, previous)
        future.set_result(dict(state="compile_errors", passed=False))
        with self.assertRaises(ValueError):
            self.batches.advance(self.plan, 2, "first")

    def test_changes_and_arbitrary_options_rejected(self):
        for steps in (
            [],
            self.steps * 9,
            [dict(operation="compile", path="../A.pro")],
            [dict(operation="import_gr7", path="B.pro")],
            [dict(operation="online", path="A.pro")],
            [dict(self.steps[0], command="quit")],
        ):
            with self.assertRaises(ValueError):
                self.batches.preview(steps)
        with patch.object(pro7, "locate", side_effect=AssertionError):
            self.a.write_bytes(native())
            self.assertNotEqual(self.a.read_bytes(), self.raw)
            with self.assertRaises(ValueError):
                self.batches.advance(self.plan, 1)

    async def test_readonly_server(self):
        app = create_server(Workspace([self.root], read_only=True))
        tools = {t.name for t in await app.list_tools()}
        self.assertNotIn("advance_pro7_batch", tools)
        result = (await app.call_tool("inspect_pro7_batch", dict(steps=self.steps)))[1]
        self.assertTrue(result["read_only"])
        self.assertFalse(result["ide_started"])
        self.assertEqual(result["plan_sha256"], self.plan)
        self.assertEqual((await app.call_tool("list_pro7_jobs", {}))[1]["total"], 0)
