"""Synthetic compiler transcripts and GR ladders. These tests never start an IDE."""

import sys
import tempfile
import unittest
from concurrent.futures import Future
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from fpwin_mcp import gr7_ladder as gr
from fpwin_mcp import pro7
from fpwin_mcp.asc import AscProject
from fpwin_mcp.gr7 import Gr7File
from fpwin_mcp.pmx_usage import runtime_writes
from fpwin_mcp.project import Project, networks
from fpwin_mcp.workspace import Workspace, sha
from tests.samples import GR_BODY, LD_GR, asc, gr7, native

BASE = r"C:\Test\run-01"


class ConvertedLadderTests(unittest.TestCase):
    def setUp(self):
        self.p = Project(native(hardware={"gr_body": GR_BODY}))

    def test_program_and_immutable_body(self):
        p = self.p
        summary = gr.program(p)
        self.assertEqual(summary["instructions"], {"F385_POS_WRITE_DATA": 1})
        self.assertEqual(summary["address_comments"], 2)
        self.assertEqual(summary["total_networks"], 1)
        self.assertEqual(p.entries[3]["variables"], [])
        self.assertFalse(p.entries[3]["editable"])
        self.assertRaises(ValueError, p.render, {3: GR_BODY})
        self.assertEqual(runtime_writes(p)[0]["network"], 1)
        self.assertTrue(p.entries[7]["editable"])
        new = Project(p.render({7: "b := 3;\r\n"}))
        self.assertEqual(new.sources[3], p.sources[3])
        self.assertEqual(new.address_comments, p.address_comments)
        self.assertRaises(ValueError, gr.program, Project(native()))

    def test_unknown_and_mixed_markers(self):
        for body in (
            GR_BODY.replace("NWTYPELDGR", "NWTYPELD", 1),
            GR_BODY.replace("NETWORK_LIST_TYPE", "NETWORK_TYPE"),
            GR_BODY.replace("END_NET_WORK", ""),
        ):
            with self.assertRaises(ValueError):
                Project(native(hardware={"gr_body": body}))
        block = "NETWORK_BODY\nB(B_CONTACT,,X1,1,2,3,4,?);\nunknown\nEND_NETWORK_BODY"
        contact, unk = gr.scan(block)
        self.assertIsNone(contact["mode"])
        self.assertEqual(unk, {"kind": "unparsed", "raw": "unknown"})

    def test_gr_asc_and_conversion_notes(self):
        p = AscProject(asc(LD_GR.replace("Ladder", "GR_1_README")), ".asc")
        self.assertEqual(gr.program(p)["networks_by_role"], {"conversion_notes": 1})
        self.assertFalse(gr.program(p)["instructions"])
        self.assertFalse(gr.devices(p, "", ""))
        self.assertRaises(ValueError, p.render, {1: GR_BODY})

    def test_devices(self):
        for name in ("xc", "%IX0.12", "样本传感"):
            (row,) = gr.devices(self.p, name, "contact")
            self.assertEqual(row["operand"], "XC")
            self.assertEqual(row["reference"]["flags"], "N")
        self.assertEqual(gr.devices(self.p, "XC", "coil"), [])
        (unused,) = gr.devices(self.p, "", "unreferenced")
        self.assertEqual(unused["operand"], "DT9")
        self.assertIsNone(unused["reference"])
        self.assertEqual(gr.fp_address("%MX1.10"), "T10")
        self.assertEqual(gr.fp_address("%MX7.11.10"), "L11A")
        self.assertEqual(gr.fp_address("%MX0.0.16"), "")
        self.assertEqual(gr.fp_address("%QX3.10"), "Y3A")
        self.assertEqual(gr.fp_address("%MX0.3.12"), "R3C")

    def test_geometry(self):
        block = networks(GR_BODY)[0][0]
        meta, rows = gr.network(self.p, self.p.entries[3], 1, block, True)
        self.assertEqual(meta["counts"]["wire"], 1)
        self.assertEqual(rows[-1]["points"], [5, 2, 13, 2])
        self.assertEqual(rows[0]["text"], "合成,文本\n第二行")
        self.assertEqual(rows[1]["mode"], "normally_closed")
        self.assertEqual(rows[2]["rect"], [13, 0, 25, 7])
        self.assertEqual(rows[3]["usage"], "input")
        self.assertEqual(rows[4]["usage"], "output")
        self.assertEqual(rows[5]["mode"], "set")


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.script = pro7.commands("compile", BASE)
        self.source = Project(native(hardware={}))
        self.path = self.root / "test.pro"
        self.path.write_bytes(self.source.binary)
        self.ws = Workspace([self.root], self.root / "out")
        self.ws.load(self.path)
        self.jobs = pro7.Jobs(self.ws)

    def write(self, name, text):
        (self.root / name).write_bytes(text.replace("\n", "\r\n").encode("utf-16"))

    def prepare(self, errors=0, warnings=0, message="", body="Main"):
        result = f"ERRORS={errors}\nWARNINGS={warnings}"
        report = f"<项目>\n<{body}: 本体>\n{message}\n{errors} 错误\n{warnings} 警告"
        plan = (
            self.script.decode()
            .replace("@$errors@", str(errors))
            .replace("@$warnings@", str(warnings))
            .splitlines()[1:]
        )
        self.write(
            "run.log",
            "\n".join(
                [
                    *plan[:2],
                    "-------------- error list box content --------------",
                    report,
                    "----------------------------------------------------",
                    *plan[2:],
                ]
            ),
        )
        self.write("results.txt", result)
        self.write("_err_box.log", report)
        self.write("T_.out", "RebuildProject")

    def finish(self):
        return pro7.finish("compile", self.root, self.script, self.source)

    def test_script_scope(self):
        self.assertEqual(
            [s.split()[0] for s in self.script.decode().splitlines()],
            [
                "scb_log_file",
                "project_open",
                "online_rebuild",
                "scb_echo",
                "scb_echo",
                "project_save",
                "project_close",
                "project_quit",
            ],
        )
        self.assertNotIn(b"\n", self.script.replace(b"\r\n", b""))
        self.assertRaises(ValueError, pro7.commands, "unknown", BASE)
        for path in (
            r".\rel",
            r"\\host\x",
            r"C:\a b",
            r"C:\a\..\b",
            r"C:\中文",
            BASE + "@x",
            BASE + "%x",
            BASE + "\nexit",
            BASE + "a" * 200,
        ):
            self.assertRaises(ValueError, pro7.commands, "compile", path)

    def test_import_requires_matching_input_and_an_ld_gr_body(self):
        script = pro7.commands("import_gr7", BASE)
        self.write("run.log", "\n".join(script.decode().splitlines()[1:]))
        src = Gr7File(gr7())
        (self.root / "test.fpx").write_bytes(src.binary)
        target = self.root / "imported.pro"
        target.write_bytes(self.source.binary)
        args = ("import_gr7", self.root, script, src)
        self.assertRaises(ValueError, pro7.finish, *args)
        target.write_bytes(native(hardware={"gr_body": GR_BODY, "main_name": "GR_1_README"}))
        with self.assertRaisesRegex(ValueError, "没有 LD_GR 应用网络"):
            pro7.finish(*args)
        target.write_bytes(native(hardware={"gr_body": GR_BODY}))
        p, r = pro7.finish(*args)
        self.assertEqual(p.entries[3]["language"], "LD_GR")
        self.assertEqual(r["state"], "converted")
        self.assertTrue(r["requires_full_compile"])
        self.assertFalse(r["compiled_by_mcp"])
        (self.root / "test.fpx").write_bytes(b"new")
        self.assertRaises(ValueError, pro7.finish, *args)

    def test_compile_success_and_warning(self):
        self.prepare(warnings=1, message="警告 (行 1): C1234 示例")
        p, r = self.finish()
        self.assertEqual(p.sha256, self.source.sha256)
        self.assertEqual(r["state"], "compiled")
        self.assertTrue(r["compiled_by_mcp"])
        self.assertTrue(r["passed"])
        self.assertEqual(r["warnings"], 1)
        self.assertEqual(r["diagnostics"][0]["severity"], "warning")
        self.assertIsNone(r["steps"])

    def test_publish_checks_inputs_and_keeps_messages_private(self):
        self.prepare(warnings=1, message="警告 (行 1): C1234 synthetic-expression")
        with patch.object(pro7, "launch"):
            result = pro7.execute(
                self.ws,
                "compile",
                {"job_id": "ab12", "pro7_version": "7.7.4.0"},
                "fake",
                self.root,
                BASE,
                self.script,
            )
            path = Path(result["path"])
            self.assertNotEqual(path, self.path)
            self.assertTrue(self.ws.verify_saved(path)["same_binary"])
            self.assertTrue(self.ws.verify_saved(path)["same_address_comments"])
            self.assertIn("synthetic-expression", result["diagnostics"][0]["message"])
            self.assertNotIn("synthetic-expression", path.with_name("review.json").read_text("utf8"))
            self.assertEqual(self.ws.path, self.path)
            self.assertEqual(self.path.read_bytes(), self.source.binary)

    def test_no_publish_if_original_changes_during_a_job(self):
        self.prepare()
        original = self.root / "original.pro"
        original.write_bytes(self.source.binary)
        self.ws.load(original)
        with patch.object(pro7, "launch", side_effect=lambda *args: original.write_bytes(b"changed")):
            with self.assertRaisesRegex(ValueError, "源文件已变化"):
                pro7.execute(
                    self.ws,
                    "compile",
                    {"job_id": "a1", "pro7_version": "7.7.4.0"},
                    "fake",
                    self.root,
                    BASE,
                    self.script,
                )
        self.assertFalse(self.ws.output.exists())

    def test_errors_never_publish(self):
        self.prepare(errors=1, message="错误 (行 1): C8004 测试")
        (self.root / "T_.out").unlink()
        p, r = self.finish()
        self.assertIsNone(p)
        self.assertEqual(r["state"], "compile_errors")
        self.assertFalse(r["passed"])
        self.assertEqual(r["diagnostics"][0]["code"], "C8004")
        self.assertEqual(r["diagnostics"][0]["line"], 1)

    def test_diagnostic_reports_both_names(self):
        self.source = Project(native(hardware={"gr_body": GR_BODY}))
        self.prepare(errors=1, message="错误 (网格1): 操作数不允许 (F384_POS_READ_DATA K1 DT1 K2 K2)")
        _, r = self.finish()
        (row,) = r["diagnostics"]
        self.assertEqual(row["body"], "Main")
        self.assertEqual(row["network"], 1)
        self.assertEqual(row["reported_instruction"], "F384_POS_READ_DATA")
        self.assertEqual(row["network_instructions"], ["F385_POS_WRITE_DATA"])

    def test_prevent_false_positive(self):
        for name, content in (
            ("run.log", "project_close\nproject_quit"),
            ("run.log", "project_quit"),
            ("results.txt", "ERRORS=0\nWARNINGS=1"),
            ("results.txt", "ERRORS=0"),
            ("_err_box.log", "<项目>\n<Main: 本体>\nother\n0 错误\n0 警告"),
            ("T_.out", "partial build"),
        ):
            with self.subTest(name=name):
                self.prepare()
                self.write(name, content)
                self.assertRaises(ValueError, self.finish)
        self.prepare(body="other")
        self.assertRaises(ValueError, self.finish)
        self.prepare()
        for change in ({"source": "a := 4;"}, {"dt": 21000}, {"ethernet": True}):
            self.path.write_bytes(native(hardware=change))
            self.assertRaises(ValueError, self.finish)

    def test_session_checks_precede_ide(self):
        def start():
            return self.jobs.start("compile", self.source.sha256)

        with patch.object(pro7, "locate", side_effect=AssertionError("IDE lookup")):
            self.assertRaises(ValueError, self.jobs.start, "compile", "stale")
            self.assertRaises(ValueError, self.jobs.start, "import_gr7", self.source.sha256)
            self.ws.set_st("Main", "a := 4;", sha(self.source.sources[3]))
            self.assertRaises(ValueError, start)
            self.ws.discard()
            self.path.write_bytes(b"modified")
            self.assertRaises(ValueError, start)
            self.assertRaises(
                ValueError,
                pro7.Jobs(Workspace([self.root], read_only=True)).start,
                "compile",
                self.source.sha256,
            )
        self.assertFalse(self.ws.output.exists())

    def test_new_project_rejected_before_launching_older_ide(self):
        self.path.write_bytes(self.source.binary.replace(b"7.7.4.0", b"7.7.5.0"))
        opened = self.ws.load(self.path)
        with (
            patch.object(pro7, "locate", return_value=("fake", "7.7.4.0")),
            patch.object(pro7, "idle") as idle,
        ):
            with self.assertRaisesRegex(ValueError, "高于本机"):
                self.jobs.start("compile", opened["sha256"])
            idle.assert_not_called()
        self.assertFalse(self.ws.output.exists())

    def test_compile_keeps_distinct_ide_and_file_versions(self):
        self.prepare()
        upgraded = self.source.binary.replace(b"7.7.4.0", b"7.7.5.0")
        self.path.write_bytes(upgraded)
        with patch.object(Project, "cached_steps", return_value=56):
            output, report = pro7.finish("compile", self.root, self.script, self.source, "7.7.5.0")
        self.assertEqual(output.version, "7.7.5.0")
        self.assertEqual(report["source_version"], "7.7.4.0")
        self.assertFalse(report["same_ide_version"])
        self.assertEqual((report["steps"], report["steps_source"]), (56, "rebuilt_rom_download"))

    def test_no_interruption_of_an_open_session(self):
        with (
            patch.object(pro7, "locate", return_value=("fake", "7.7.4.0")),
            patch.object(pro7, "idle", return_value=False),
        ):
            self.assertFalse(self.jobs.status()["enabled"])
            self.assertRaises(ValueError, self.jobs.start, "compile", self.source.sha256)
        self.assertFalse(pro7.LOCK.locked())

    def test_job_isolation_and_cleanup(self):
        allow = Event()

        def fake(snap, operation, info, exe, stage, base, script):
            self.assertEqual((stage / "test.pro").read_bytes(), self.source.binary)
            self.assertTrue(allow.wait(6))
            self.assertEqual(snap.opened.sha256, self.source.sha256)
            raise ValueError("cancelled")

        with (
            patch.object(pro7, "locate", return_value=("fake", "7.7.4.0")),
            patch.object(pro7, "idle", return_value=True),
            patch.object(pro7, "staging", return_value=self.root),
            patch.object(pro7, "commands", return_value=self.script),
            patch.object(pro7, "execute", fake),
        ):
            job = self.jobs.start("compile", self.source.sha256)
            try:
                self.assertEqual(job["state"], "running")
                self.assertRaises(ValueError, self.jobs.start, "compile", self.source.sha256)
                self.ws.close()
                self.assertRaises(ValueError, pro7.Jobs(self.ws).status, job["job_id"])
                self.assertRaises(ValueError, self.jobs.status, job["job_id"], 31)
            finally:
                allow.set()
            info = self.jobs.status(job["job_id"], 5)
            self.assertEqual(info["state"], "failed")
            self.assertEqual(info["reason"], "cancelled")
        self.assertFalse(pro7.LOCK.locked())
        self.assertFalse(list(self.root.glob(".staging-*")))
        self.assertFalse(list(self.ws.output.iterdir()))

    @unittest.skipUnless(sys.platform == "win32", "Windows batch paths")
    def test_single_grant_through_job_and_publication_virtual_ide(self):
        """Stub only the OS, IDE and transcript. Run the actual job and source checks."""
        from fpwin_mcp import pro7_dialog

        self.prepare()
        event = Mock(WAIT_OBJECT_0=0)
        event.WaitForSingleObject.return_value = 0
        question = Mock()

        def launch(argv, *, cwd, **kwargs):
            self.assertEqual(argv[1], "/batch")
            question.return_value = f"Do you really want to execute batch file '{argv[2]}' ?"

            def finish():
                for name in ("run.log", "results.txt", "_err_box.log", "T_.out"):
                    (cwd / name).write_bytes((self.root / name).read_bytes())
                return 0

            proc = Mock(pid=91)
            proc.wait.side_effect = finish
            proc.poll.return_value = None
            return proc

        def observation(info):
            if not info.get("batch_locked"):
                return dict(phase="waiting_for_log"), None
            return dict(phase="dialog_before_log"), ("dialog_before_log", 1, (23,))

        tools = pro7.Jobs(self.ws, "compile:" + self.source.sha256)
        with (
            patch.dict(sys.modules, win32event=event, win32con=Mock(), win32file=Mock()),
            patch.object(pro7, "locate", return_value=("FakeIDE", "7.7.4.0")),
            patch.object(pro7, "idle", return_value=True),
            patch.object(pro7, "staging", return_value=self.root),
            patch.object(pro7, "commands", return_value=self.script),
            patch.object(pro7, "subprocess") as env,
            patch.object(pro7, "_sample_progress", side_effect=observation),
            patch.object(pro7_dialog, "_question", question),
            patch.object(pro7_dialog, "_answer", return_value=True) as confirm,
        ):
            env.Popen.side_effect = launch
            for authorized in (True, False):
                job = tools.start("compile", self.source.sha256)
                tools.jobs[job["job_id"]][1].result(timeout=5)
                final = tools.status(job["job_id"])
                self.assertEqual(final["state"], "compiled", final.get("reason"))
                self.assertEqual(final.get("startup_confirmation"), "sent" if authorized else None)
                self.assertFalse(final["batch_locked"])
                self.assertEqual(Path(final["path"]).read_bytes(), self.source.binary)
            self.assertEqual(confirm.call_count, 1)
            self.assertEqual(env.Popen.call_count, 2)
            self.assertEqual(self.path.read_bytes(), self.source.binary)
            self.assertFalse(list(self.root.glob(".staging-*")))

    def test_paged_diagnostics(self):
        future = Future()
        future.set_result({"state": "compile_errors", "diagnostics": list(range(55))})
        self.jobs.jobs["id"] = ({}, future)
        self.assertEqual(self.jobs.status("id")["next_diagnostic_offset"], 40)
        self.assertEqual(self.jobs.status("id", 0, 40)["diagnostics"], list(range(40, 55)))
        self.assertEqual(self.jobs.status("id")["diagnostic_total"], 55)
        self.assertRaises(ValueError, self.jobs.status, "id", 0, -1)
