"""File-only SFC rewiring, 7.7.4 lowering and semantic round trips."""

import re
import unittest
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from fpwin_mcp import downgrade, new_project, sfc, sfc_edit
from fpwin_mcp.project import Project, networks
from fpwin_mcp.workspace import Workspace
from tests.test_pro_v025 import GUARDS, mixed
from tests.test_sfc18 import edges

COMPARE = (
    "IF (ReadyA = PermitB) AND LockedC <> BOOL#TRUE THEN ResultWord := INT#1; "
    "ELSIF RemoteD = FALSE THEN ResultWord := INT#2; ELSE ResultWord := INT#3; END_IF;"
)


class Guards(unittest.TestCase):
    def test_compare_after_save_and_reopen(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "input.pro"
            original = mixed(COMPARE)
            source.write_bytes(original)
            ws = Workspace([root], root / "copies")
            ws.load(source)
            report = ws.downgrade_plan()[0]
            self.assertTrue(report["can_save"], report["blockers"])
            path = Path(ws.save_downgrade("Output", report["plan_sha256"])["path"])
            saved = Project(path.read_bytes())
            self.assertEqual(saved.version, "7.7.4.0")
            self.assertEqual(original, source.read_bytes())
        ladder = saved.sources[57]
        self.assertNotIn("NWTYPEST", ladder)
        for state in product([False, True], repeat=4):
            a, b, c, d = state
            values = dict(zip(GUARDS, state, strict=True))
            writes = []
            for net in networks(ladder):
                terms = re.findall(r"B\(B_CONTACT,,(\w+),\d+,2,\d+,4,(N?)\);", net[0])
                if "B(B_F,E_MOVE!" in net[0] and all(values[k] != bool(flag) for k, flag in terms):
                    writes.append(int(re.search(r"B\(B_VARIN,,(\d+),", net[0])[1]))
            self.assertEqual(writes, [7, 1 if a == b and not c else 3 if d else 2], state)

    def test_precedence_and_chains(self):
        controls = {s.lower() for s in GUARDS}
        names = controls | {"resultword"}

        def guards(expr):
            return list(
                downgrade._statements(f"IF {expr} THEN ResultWord := INT#1; END_IF;", controls, names)
            )

        for expr in (
            "ReadyA = TRUE",
            "ReadyA <> BOOL#false",
            "NOT ReadyA = false",
            "ReadyA AND (PermitB OR NOT PermitB)",
        ):
            self.assertEqual(guards(expr), [([("ReadyA", "")], "ResultWord := INT#1")])
        cases = guards("ReadyA OR PermitB = LockedC AND RemoteD <> FALSE")
        for state in product([False, True], repeat=4):
            a, b, c, d = state
            values = dict(zip(GUARDS, state, strict=True))
            count = sum(all(values[k] != bool(flag) for k, flag in terms) for terms, _ in cases)
            self.assertEqual(count, int(a or (b == c and d)))
        for expr in (
            "ReadyA=PermitB=LockedC",
            "ReadyA=1",
            "ReadyA=X0",
            "ReadyA=BOOL#1",
            "ReadyA=ReadyA",
            "ReadyA<>ReadyA",
            "ReadyA=ResultWord",
            "ReadyA==TRUE",
            "ReadyA < > TRUE",
        ):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                guards(expr)


def linear(version="7.7.5.0"):
    chart = dict(
        name="SequenceA",
        steps=[
            dict(name="Idle", condition="X0"),
            dict(name="ProcA", condition="X1"),
            dict(name="Finish", condition="X2"),
        ],
    )
    return new_project.plan(dict(version=version, charts=[chart]))[1]


JUMP = dict(op="insert_jump", id=8, target=6, label="LoopA", condition="X3")


class JumpTests(unittest.TestCase):
    def test_round_trip_preserves_onward_transition(self):
        for version in ("7.7.4.0", "7.7.5.0"):
            p = linear(version)
            old = edges(p, "SequenceA")
            r, q = sfc_edit.plan(p, {}, "SequenceA", [JUMP])
            detail = r["edits"][0]
            self.assertEqual((detail["continuation"], r["linked_transitions"]), (9, 4))
            q = sfc_edit.ChartProject(q.binary)
            self.assertCountEqual(edges(q, "SequenceA"), old + [(("Finish",), "X3", ("ProcA",))])
            remove = dict(op="remove_jump", id=detail["jump"])
            with self.assertRaisesRegex(ValueError, "remove_label"):
                sfc_edit.plan(q, {}, "SequenceA", [remove])
            _, z = sfc_edit.plan(q, {}, "SequenceA", [remove | dict(remove_label=True)])
            self.assertEqual(edges(z, "SequenceA"), old)
            self.assertEqual(z.charts, p.charts)
            self.assertEqual(z.objects, p.objects)
            self.assertEqual(z.tasks, p.tasks)
            # The six released native rows can be reused without growing the chart.
            _, again = sfc_edit.plan(z, {}, "SequenceA", [JUMP])
            self.assertEqual(
                q.content(q.find("SequenceA")["body_id"]),
                again.content(again.find("SequenceA")["body_id"]),
            )

    def test_forward_requires_scope_and_label_reuse(self):
        p = linear()
        for mod in (
            dict(id=4, target=8),
            dict(target=4),
            dict(label="ProcA"),
            dict(condition="X2"),
            dict(condition="Unknown"),
            dict(jump_scope="invalid"),
            dict(target=True),
        ):
            with self.subTest(mod=mod), self.assertRaises(ValueError):
                sfc_edit.plan(p, {}, "SequenceA", [JUMP | mod])
        one = JUMP | dict(id=4, target=8, jump_scope="sequence")
        second = dict(op="insert_jump", id=6, target=8, jump_scope="sequence", condition="X5")
        r, q = sfc_edit.plan(p, {}, "SequenceA", [one, second])
        self.assertEqual(r["edits"][0]["label_id"], r["edits"][1]["label_id"])
        delete = dict(op="remove_jump", id=r["edits"][0]["jump"])
        with self.assertRaisesRegex(ValueError, "引用"):
            sfc_edit.plan(q, {}, "SequenceA", [delete | dict(remove_label=True)])
        _, z = sfc_edit.plan(q, {}, "SequenceA", [delete])
        self.assertCountEqual(
            edges(z, "SequenceA"), edges(p, "SequenceA") + [(("ProcA",), "X5", ("Finish",))]
        )

    def test_forbid_parallel_crossing(self):
        lanes = [
            dict(steps=[dict(name=k + "One", condition="X1"), dict(name=k + "End")])
            for k in ("Alpha", "Beta")
        ]
        steps = [
            dict(name="Entry", condition="X0"),
            dict(parallel=lanes, condition="X3"),
            dict(name="EndMux", condition="X4"),
        ]
        p = new_project.plan(dict(charts=[dict(name="Mux", steps=steps)]))[1]
        rows = sfc.read_chart(p, p.find("Mux"))["items"]
        ids = {i["name"]: i["id"] for i in rows}
        for src, dst in (("AlphaOne", "BetaEnd"), ("Entry", "AlphaEnd"), ("AlphaOne", "EndMux")):
            with self.subTest(src=src, dst=dst), self.assertRaisesRegex(ValueError, "并行支路"):
                sfc_edit.plan(
                    p,
                    {},
                    "Mux",
                    [JUMP | dict(id=ids[src], target=ids[dst], jump_scope="choice", condition="X7")],
                )
        _, q = sfc_edit.plan(
            p,
            {},
            "Mux",
            [
                JUMP
                | dict(id=ids["AlphaOne"], target=ids["AlphaEnd"], jump_scope="sequence", condition="X7")
            ],
        )
        self.assertIn((("AlphaOne",), "X7", ("AlphaEnd",)), edges(q, "Mux"))
