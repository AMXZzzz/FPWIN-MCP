"""Graph encoding on an isolated synthetic chart inside the public demo catalog."""

import struct
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp.additions import _Builder, _text
from fpwin_mcp.project import Project, records, uint
from fpwin_mcp.sfc import decode, read_chart
from fpwin_mcp.sfc_edit import FREE_ROW, ChartProject, plan
from fpwin_mcp.workspace import Workspace, snapshot
from tests.test_native_edit import DEMO
from tests.test_structure import chart


def project():
    p = Project((DEMO / "Mixed.pro").read_bytes())
    builder = _Builder(p)
    raw = bytearray(
        chart(
            {
                3: (1, "", (0, 6)),
                6: (2, "Initial", (3, 7)),
                7: (8, "Check", (6, 8), struct.pack("<II", 1, 63) + _text("ST\0") + bytes(4)),
                8: (11, "", (7, 0, 9)),
                9: (13, "", (0, 10, 11, 8)),
                10: (6, "Go", (9, 13)),
                11: (13, "", (0, 12, 0, 9)),
                12: (6, "WaitStep", (11, 14)),
                13: (14, "", (10, 0, 14)),
                14: (14, "", (12, 0, 15, 13)),
                15: (12, "", (0, 16, 0, 14)),
                16: (8, "TRUE", (15, 17)),
                17: (9, "Initial", (16, 0)),
            }
        )
    )
    raw[100:140] = FREE_ROW * 2
    obj = next(r for t, r in records(p.binary) if t == 2 and uint(r.data) == 59)
    struct.pack_into("<I", builder.db.buf, obj.offset + 26, 8)
    builder._content(59, bytes(raw))
    for i, parent, kind, label, body in (
        (60, 59, 9, "Actions", struct.pack("<2I", 1, 62)),
        (61, 59, 10, "Transitions", struct.pack("<2I", 1, 63)),
        (62, 60, 26, "Pulse", _text("count := 1;") + b"\x01"),
        (63, 61, 26, "Check", _text("Check := TRUE;") + b"\x01"),
    ):
        builder.db.write(2, struct.pack("<III", i, parent, kind) + bytes(11) + _text(label))
        builder._content(i, body)
    return ChartProject(builder.db.finish())


class SfcTests(unittest.TestCase):
    def test_links_and_actions(self):
        p = project()
        changes = [
            dict(op="rename_step", id=6, name="StartCycle"),
            dict(op="swap_branches", id=9, other=11),
            dict(op="set_actions", id=10, actions=["Pulse"]),
            dict(op="set_condition", id=16, condition="R1A"),
            dict(op="set_body", id=7, body_id=63, code="Check := FALSE;"),
            dict(op="set_body", id=10, body_id=62, code="count := 2;"),
        ]
        r, q = plan(p, {}, "Program_1", changes)
        self.assertEqual(r["linked_transitions"], 2)
        self.assertEqual(q.tasks, p.tasks)
        self.assertEqual(q.config.stamp, p.config.stamp)
        self.assertNotEqual(snapshot(q), snapshot(p))
        nodes, _ = decode(q.content(59))
        self.assertEqual((nodes[9]["next"], nodes[11]["next"]), (12, 10))
        self.assertEqual((nodes[17]["name"], nodes[17]["target"]), ("StartCycle", 6))
        self.assertEqual(nodes[10]["actions"][0]["name"], "Pulse")
        self.assertEqual(q.content(63), _text("Check := FALSE;") + b"\x01")
        self.assertEqual(q.content(62), _text("count := 2;") + b"\x01")
        self.assertEqual(read_chart(q, q.find("Program_1"))["resolved_conditions"], 2)
        _, jump = plan(q, {}, "Program_1", [dict(op="redirect_jump", id=17, target=10)])
        self.assertEqual(decode(jump.content(59))[0][17]["target"], 10)
        self.assertEqual(p.binary, project().binary)

    def test_insert_remove_roundtrip(self):
        p = project()
        change = [dict(op="insert_pair", id=6, name="Ready", condition="X1", actions=["Pulse"])]
        r, q = plan(p, {}, "Program_1", change)
        self.assertEqual(r["transitions"], 3)
        self.assertEqual(r["linked_transitions"], 3)
        self.assertEqual(r["edits"][0]["step"], 5)
        _, c = plan(q, {}, "Program_1", [dict(op="remove_pair", id=4)])
        self.assertEqual(c.content(59), p.content(59))
        self.assertEqual(c.charts, p.charts)
        self.assertEqual(q.binary, plan(p, {}, "Program_1", change)[1].binary)

    def test_expand_and_reopen_without_free_pairs(self):
        p = project()
        operations = [dict(op="insert_pair", id=6, name=f"Step{i}", condition="TRUE") for i in range(4)]
        report, q = plan(p, {}, "Program_1", operations)
        self.assertEqual(report["linked_transitions"], 6)
        self.assertEqual(uint(q.content(59), 16), uint(p.content(59), 16) + 6)
        self.assertEqual(q.charts, ChartProject(q.binary).charts)
        remove = [dict(op="remove_pair", id=x["transition"]) for x in reversed(report["edits"])]
        _, restored = plan(q, {}, "Program_1", remove)
        self.assertEqual(restored.charts, p.charts)
        self.assertEqual(restored.tasks, p.tasks)

    def test_reused_action_checks_updated_body_and_ignores_comments(self):
        p = project()
        actions = [dict(op="set_actions", id=i, actions=["Pulse"]) for i in (10, 12)]
        update = dict(op="set_body", id=10, body_id=62, code="TM_100ms_FB();")
        with self.assertRaisesRegex(ValueError, "Pulse.*定时器"):
            plan(p, {}, "Program_1", actions + [update])
        update["code"] = "(* TM_100ms_FB(); *) count := 3;"
        report, _ = plan(p, {}, "Program_1", actions + [update])
        self.assertEqual(report["linked_transitions"], 2)
        with self.assertRaisesRegex(ValueError, "先设置动作"):
            plan(p, {}, "Program_1", actions + [update, dict(op="set_actions", id=10, actions=[])])

    def test_protect_unresolved_and_unrelated_bodies(self):
        p = project()
        for op in [
            dict(op="set_actions", id=6, actions=["NotHere"]),
            dict(op="set_body", id=7, body_id=62, code="Other"),
            dict(op="set_condition", id=16, condition="MissingBoolean"),
            dict(op="set_condition", id=7, condition="FALSE"),
            dict(op="remove_pair", id=7),
            dict(op="swap_branches", id=9, other=13),
            dict(op="rename_step", id=6, name="Go"),
            dict(op="redirect_jump", id=17, target=7),
            dict(op="set_actions", id=6, actions=[], extra="bad"),
        ]:
            with self.subTest(op=op), self.assertRaises(ValueError):
                plan(p, {}, "Program_1", [op])

    def test_copy_and_recheck(self):
        data = project().binary
        with tempfile.TemporaryDirectory() as temp:
            src = Path(temp) / "chart.pro"
            src.write_bytes(data)
            w = Workspace([src.parent], src.parent / "out")
            w.load(src)
            args = ("Program_1", [dict(op="rename_step", id=10, name="Fast")])
            r, c = w.sfc_plan(*args)
            with self.assertRaisesRegex(ValueError, "计划"):
                w.save_sfc("new", "bad", *args)
            out = w.save_sfc("new", r["plan_sha256"], *args)
            self.assertTrue(w.verify_saved(out["path"])["same_objects"])
            self.assertEqual(src.read_bytes(), data)
            self.assertEqual(Path(out["path"]).read_bytes(), c.binary)
            Path(out["path"]).write_bytes(data)
            self.assertFalse(w.verify_saved(out["path"])["same_objects"])
