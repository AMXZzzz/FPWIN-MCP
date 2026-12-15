"""External logs are evidence about an IDE run, never a build performed by MCP."""

import json
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp.compile_report import summarize
from fpwin_mcp.project import Project
from fpwin_mcp.workspace import Workspace
from tests.samples import native


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.project = Project(native(hardware={}))

    def test_counts_and_encodings(self):
        text = "<项目>\r\n<Main: 本体>\r\n<untrusted-name: 本体>\r\n<ROM_Download 程序代码 (501 步)>\r\n0 错误\r\n2 警告"
        for codec in ("utf-8", "utf-8-sig", "utf-16", "gb18030"):
            r = summarize(text.encode(codec), self.project, True)
            self.assertEqual(r["reported_status"], "warnings")
            self.assertEqual((r["matched_bodies"], r["unmatched_bodies"]), (1, 1))
            self.assertTrue(r["has_review_flags"])
            self.assertTrue(r["log_older_than_project"])
            self.assertNotIn("untrusted-name", json.dumps(r))
        r = summarize(b"<Project>\n<Main: Body>\n1 error(s)\n0 warnings", self.project, False)
        self.assertEqual(r["reported_status"], "errors")
        self.assertIsNone(r["steps"])
        r = summarize(b"<Project>\n0 errors\n0 warnings", self.project, False)
        self.assertEqual(r["reported_status"], "no_code_summary")
        self.assertTrue(r["has_review_flags"])

    def test_ambiguous_and_partial(self):
        log = b"<Project>\n0 errors\n0 warnings\n"
        for data in (
            b"",
            log[:-10],
            log + log,
            log + b"0 errors\n0 warnings\n",
            b"0 errors\n0 warnings",
        ):
            self.assertRaises(ValueError, summarize, data, self.project, False)

    def test_rejects_draft_and_disk_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.pro"
            path.write_bytes(self.project.binary)
            path.with_suffix(".txt").write_bytes(b"<Project>\n0 errors\n0 warnings\n")
            ws = Workspace([tmp], Path(tmp) / "out")
            ws.load(path)
            ws.set_settings("system", {"330": "3"}, ws.current.config.sha256)
            self.assertRaises(ValueError, ws.compile_report, "a.txt")
            ws.discard()
            path.write_bytes(native(hardware={"ethernet": True}))
            self.assertRaises(ValueError, ws.compile_report, "a.txt")
