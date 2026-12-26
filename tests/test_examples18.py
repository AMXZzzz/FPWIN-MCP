"""Run the FP0R stdio example outside the checkout. No PLC or IDE required."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from examples import verify_v018
from fpwin_mcp import __version__, sfc, sfc_asc
from fpwin_mcp.new_project import plan
from fpwin_mcp.sfc_edit import read_project


class Example18Tests(unittest.TestCase):
    def test_real_stdio_reopens_both_copies_and_reports_json(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        output = root / "离线 复核"
        command = [sys.executable, "-B", "-X", "utf8", verify_v018.__file__, "--output", output.name]
        result = json.loads(subprocess.check_output(command, cwd=root, timeout=90))
        self.assertEqual(result["version"], __version__)
        self.assertTrue(result["verified"])
        self.assertFalse(result["compiled"])
        self.assertEqual(result["chart"]["max_branch_depth"], 2)
        self.assertEqual(len(result["edges"]), 7)
        self.assertEqual(result["edges"][-2], ["ReviewPart", "Retry", "InspectPart"])
        self.assertEqual(set(result["projects"]), {"FP0R775", "FP0R774"})

        signatures = []
        for name, version in (("FP0R775", "7.7.5.0"), ("FP0R774", "7.7.4.0")):
            info = result["projects"][name]
            path = output / name / f"{name}.pro"
            self.assertEqual(Path(info["path"]), path)
            data = path.read_bytes()
            project = read_project(data)
            review = json.loads(path.with_name("review.json").read_text(encoding="utf-8"))
            self.assertEqual(info["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(review["sha256"], info["sha256"])
            self.assertFalse(review["compiled_by_mcp"])
            self.assertEqual(info["issue_count"], 0)
            self.assertEqual(info["version"], version)
            self.assertEqual(project.version, version)
            self.assertEqual(project.plc, "FP0R 16k C10,C14,C16")
            self.assertEqual(project.config.rows[330].value, "12")
            self.assertEqual(info["com1_station"], 12)
            self.assertEqual(project.tasks, {"Programs": ["InspectCycle"]})
            self.assertEqual(project.tasks, info["tasks"])
            signatures.append(sfc_asc.signature(project, project.find("InspectCycle")))
            if name == "FP0R774":
                self.assertEqual(review["source_sha256"], result["projects"]["FP0R775"]["sha256"])
                self.assertFalse(review["verified_in_target_ide"])
        self.assertEqual(signatures[0], signatures[1])
        self.assertEqual(signatures[0]["labels"], {"Again": "InspectPart"})
        self.assertEqual(signatures[0]["jumps"], [("Again", "Again", "Retry", ("ReviewPart",))])
        self.assertIn(
            (
                ("TestLeft", "TraceLeft"),
                ("ReviewPart",),
                "IsReady",
                ("ST", "IsReady := Done AND TraceDone;"),
            ),
            signatures[0]["transitions"],
        )

    def test_same_totals_do_not_hide_wrong_targets_or_conditions(self):
        _, p = plan(verify_v018.SPEC)
        entry = p.find("InspectCycle")
        chart = sfc.read_chart(p, entry)
        verify_v018.verify_chart(chart)
        ids = {n["name"]: n["id"] for n in chart["items"]}
        for kind, name, change in (
            ("transition", "Retry", dict(to_steps=[ids["Idle"]])),
            ("transition", "Done", dict(name="Ready")),
            ("transition", "IsReady", dict(from_steps=[ids["TestLeft"]])),
            ("transition", "IsReady", dict(condition={"kind": "variable"})),
            ("jump", "Again", dict(label_id=None)),
        ):
            with self.subTest(kind=kind, name=name):
                chart = sfc.read_chart(p, entry)
                row = next(n for n in chart["items"] if n["kind"] == kind and n["name"] == name)
                row.update(change)
                with self.assertRaisesRegex(RuntimeError, "SFC"):
                    verify_v018.verify_chart(chart)
