"""An independent full-project ASC wrapper around the public demo's ladder."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp import pro7
from fpwin_mcp.asc import AscProject
from fpwin_mcp.project import Project
from fpwin_mcp.workspace import Workspace
from tests.test_native_edit import DEMO


def exported(p):
    code = p.sources[57].replace("        ACTIVE_NETWORK := 1 ;\r\n", "").rstrip()
    return f"""BEGIN_OBJECT PROJECT
Name=Control FPWIN Pro7
Release=
Version={p.version}
BEGIN_OBJECT EM_PLCTYPE
PlcType=FP-XH_ET,32k
END_OBJECT EM_PLCTYPE
END_OBJECT PROJECT
(*FPWIN Pro:0011223344556677
  VERSION:{p.version}*)
PLC_CONFIG
END_PLC_CONFIG

PROGRAM Program_1
'LD'
{code}
END_PROGRAM
(*$GVL_NAME:GVL*)
CONFIGURATION scConfiguration
    RESOURCE scResource ON scResourceType
        VAR_GLOBAL
        END_VAR
        TASK
            Programs(SINGLE:=TRUE, INTERVAL:=0, PRIORITY:=31)
        PROGRAM Program_1 WITH Programs: scProgramType
    END_RESOURCE
END_CONFIGURATION
""".replace("\r\n", "\n").replace("\n", "\r\n")


class ProjectExportTests(unittest.TestCase):
    def setUp(self):
        self.p = Project((DEMO / "Mixed.pro").read_bytes())
        self.text = exported(self.p)

    def test_asc_header_and_task_offsets(self):
        raw = self.text.encode("utf-16")
        asc = AscProject(raw, ".asc")
        self.assertEqual(asc.tasks, self.p.tasks)
        self.assertEqual(asc.plc, "FP-XH_ET,32k")
        pro7.check_export(self.p, asc)
        change = {1: asc.sources[1].replace("1234", "2345")}
        after = asc.render(change)
        self.assertEqual(asc.verify(after, change), AscProject(after, ".asc").sha256)
        self.assertEqual(after.decode("utf-16"), self.text.replace("1234", "2345"))
        for old, new in (
            ("END_OBJECT EM_PLCTYPE", "END_OBJECT OTHER"),
            ("Version=7.7.5.0", "Version=7.7.4.0"),
            ("WITH Programs", "WITH @'Interrupt 1'"),
            ("PRIORITY:=31", "PRIORITY:=30"),
            ("INTERVAL:=0", "INTERVAL:=T#10ms"),
            ("1234", "2345"),
        ):
            with self.subTest(old=old), self.assertRaises(ValueError):
                pro7.check_export(
                    self.p, AscProject(self.text.replace(old, new).encode("utf-16"), ".asc")
                )

    def test_job_progress_without_window_access(self):
        with tempfile.TemporaryDirectory() as d:
            info = dict(batch_path=str(Path(d) / "test.scb"), started_at=0)
            self.assertEqual(pro7.progress(info)["phase"], "starting")
            info["pid"] = 22
            with patch.object(pro7, "_window_counts", return_value=dict(dialogs=1)) as spy:
                self.assertEqual(pro7.progress(info)["phase"], "dialog_before_log")
                spy.assert_called_once_with(22)
                (Path(d) / "run.log").write_bytes(b"123")
                self.assertEqual(pro7.progress(info)["phase"], "dialog_during_batch")
            with patch.object(pro7, "_window_counts", side_effect=OSError):
                stat = pro7.progress(info)
                self.assertTrue(stat["window_state_unavailable"])
                self.assertEqual(stat["log_bytes"], 3)

    def test_complete_sfc_export(self):
        from fpwin_mcp.sfc import read_chart
        from fpwin_mcp.structure import inspect
        from tests.test_sfc_edit import project

        p = project()
        chart = """'SFC'
SFC *
INITIAL_STEP #21#Initial :
END_STEP
TRANSITION #22#Check FROM #21#Initial TO (#23#Go,#24#WaitStep)
%%BODY ST 0
BODY
Check := TRUE;
END_BODY
END_TRANSITION
STEP #23#Go :
END_STEP
STEP #24#WaitStep :
END_STEP
TRANSITION #25#TRUE FROM (#23#Go,#24#WaitStep) TO #21#Initial
END_TRANSITION
END_SFC
ACTION Pulse :
%%BODY ST 0
BODY
count := 1;
END_BODY
END_ACTION
END_BODY
"""
        text = self.text[: self.text.index("'LD'")] + chart + self.text[self.text.index("END_PROGRAM") :]
        q = AscProject(text.encode("utf-16"), ".asc")
        pro7.check_export(p, q)
        result = read_chart(q, q.find("Program_1"), transitions_only=True)
        self.assertEqual(result["linked_transitions"], 2)
        self.assertEqual(result["items"][0]["to_steps"], [23, 24])
        self.assertIn(
            "Check := TRUE;", inspect(q, "source", "#" + str(result["items"][0]["body_id"]))["items"][0]
        )
        for a, b in [
            ("count := 1", "count := 2"),
            ("Check := TRUE", "Check := FALSE"),
            ("TO #21#Initial", "TO #23#Go"),
            ("END_STEP", "% Pulse\nEND_STEP"),
            ("TO #21#Initial", "TO #25#TRUE"),
            ("END_TRANSITION", ""),
        ]:
            with self.assertRaises(ValueError):
                pro7.check_export(p, AscProject(text.replace(a, b, 1).encode("utf-16"), ".asc"))

    def test_snapshot_of_sfc_checks_chart_without_asc(self):
        from fpwin_mcp.sfc_edit import plan
        from tests.test_sfc_edit import project

        p = project()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            src = root / "src.pro"
            src.write_bytes(p.binary)
            ws = Workspace([root], root / "out")
            ws.load(src)
            script = pro7.commands("snapshot", r"C:\offline\stage")
            self.assertNotIn(b"online_", script)
            self.assertNotIn(b"project_export", script)
            job = dict(job_id="snapshot1", pro7_version=p.version)
            (root / "run.log").write_text(
                "\n".join(script.decode("ascii").splitlines()[1:]), encoding="utf-16"
            )
            (root / "test.pro").write_bytes(p.binary)
            snapshot = root / "snapshot.pro"
            _, other = plan(p, {}, "Program_1", [dict(op="rename_step", id=10, name="Modified")])
            with patch.object(pro7, "launch"):
                snapshot.write_bytes(other.binary)
                with self.assertRaisesRegex(ValueError, "保存后"):
                    pro7.execute(ws, "snapshot", job, None, root, "", script)
                self.assertFalse(ws.output.exists())
                snapshot.write_bytes(p.binary)
                result = pro7.execute(ws, "snapshot", job, None, root, "", script)
            self.assertEqual(result["state"], "saved_snapshot")
            self.assertFalse(result["compiled_by_mcp"])
            self.assertNotIn("export_path", result)
            self.assertTrue(ws.verify_saved(result["path"])["same_objects"])
            self.assertEqual(src.read_bytes(), p.binary)

    def test_export_only_after_full_validation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            src = root / "src.pro"
            src.write_bytes(self.p.binary)
            (root / "snapshot.pro").write_bytes(self.p.binary)
            (root / "test.pro").write_bytes(self.p.binary)
            ws = Workspace([root], root / "out")
            ws.load(src)
            job = dict(job_id="export1", pro7_version=self.p.version)
            script = pro7.commands("export", r"C:\offline\stage")
            self.assertNotIn(b"online_", script)
            history = script.decode("ascii").splitlines()[1:]
            (root / "run.log").write_text("\n".join(history), encoding="utf-16")
            asc = root / "program.asc"
            with patch.object(pro7, "launch"):
                asc.write_bytes(self.text.replace("1234", "2345").encode("utf-16"))
                with self.assertRaisesRegex(ValueError, "ASC"):
                    pro7.execute(ws, "export", job, None, root, "", script)
                self.assertFalse(ws.output.exists())
                asc.write_bytes(self.text.encode("utf-16"))
                result = pro7.execute(ws, "export", job, None, root, "", script)
            self.assertEqual(result["state"], "exported")
            self.assertFalse(result["compiled_by_mcp"])
            self.assertEqual(result["verified_objects"], 2)
            self.assertTrue(ws.verify_saved(result["path"])["same_export"])
            Path(result["export_path"]).write_bytes(b"changed")
            self.assertFalse(ws.verify_saved(result["path"])["same_export"])
            self.assertEqual(src.read_bytes(), self.p.binary)
