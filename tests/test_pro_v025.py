"""Round-trips for a branch exchange and four-input ST to LD lowering."""

import re
import unittest
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from fpwin_mcp import downgrade, new_project, sfc_edit
from fpwin_mcp.project import Project, networks
from fpwin_mcp.workspace import Workspace
from tests.test_dev3_projects import chart, extended

GUARDS = ["ReadyA", "PermitB", "LockedC", "RemoteD"]
CONDITION = (
    "IF (ReadyA OR PermitB) AND NOT LockedC THEN "
    "IF RemoteD THEN ResultWord := INT#1; ELSE ResultWord := INT#2; END_IF; "
    "ELSIF PermitB XOR RemoteD THEN ResultWord := INT#3; "
    "ELSE ResultWord := INT#4; END_IF;"
)


def mixed(code=CONDITION):
    path = Path(__file__).resolve().parents[1] / "demo" / "Mixed.pro"
    ld = Project(path.read_bytes()).sources[57]
    blank, inline = networks(ld)[:2]

    def replace(body):
        return re.sub(
            r"(?s)(NETWORK_BODY\r?\n).*?(?=\s*END_NETWORK_BODY)", lambda m: m[1] + body, inline[0]
        )

    ld = ld.replace(blank[0], downgrade._moves(replace("ResultWord := INT#7;"), 1), 1).replace(
        inline[0], replace(code)
    )
    variables = [dict(name=k, type="BOOL") for k in GUARDS + ["FifthE"]] + [
        dict(name="ResultWord", type="INT")
    ]
    prg = dict(kind="PRG", name="LocalGuard", language="LD", variables=variables, code=ld)
    return new_project.plan(dict(version="7.7.5.0", definitions=[prg]))[1].binary


def lower_copy(root):
    path = root / "src.pro"
    data = mixed()
    path.write_bytes(data)
    ws = Workspace([root], root / "out")
    ws.load(path)
    plan = ws.downgrade_plan()[0]
    if not plan["can_save"]:
        raise ValueError(plan.get("blockers"))
    result = ws.save_downgrade("Lowered", plan["plan_sha256"])
    if path.read_bytes() != data:
        raise ValueError("source was modified")
    return Path(result["path"])


class ProEdits(unittest.TestCase):
    def test_four_inputs_exhaustive(self):
        with TemporaryDirectory() as temp:
            older = Project(lower_copy(Path(temp)).read_bytes())
        self.assertEqual(older.version, "7.7.4.0")
        ld = older.sources[57]
        self.assertNotIn("NWTYPEST", ld)
        self.assertIn("B(B_F,E_MOVE!,,23,1,29,5,", ld)
        for state in product([False, True], repeat=4):
            a, b, c, d = state
            values = dict(zip(GUARDS, state, strict=True))
            writes = []
            for net in networks(ld):
                terms = re.findall(r"B\(B_CONTACT,,(\w+),\d+,2,\d+,4,(N?)\);", net[0])
                if "B(B_F,E_MOVE!" in net[0] and all(values[k] != bool(flag) for k, flag in terms):
                    writes.append(int(re.search(r"B\(B_VARIN,,(\d+),", net[0])[1]))
            self.assertEqual(writes, [7, (1 if d else 2) if (a or b) and not c else (3 if b ^ d else 4)])

    def test_reject_alias_and_excess_guards(self):
        names = {k.casefold() for k in GUARDS + ["FifthE", "ResultWord"]}
        for code in (
            "IF ReadyA OR PermitB OR LockedC OR RemoteD OR FifthE THEN ResultWord := INT#2; END_IF;",
            "IF ReadyA OR PermitB THEN ReadyA := PermitB; END_IF;",
        ):
            with self.assertRaises(ValueError):
                list(downgrade._statements(code, names, names))

    def test_exchange_asymmetric_choice_and_reopen(self):
        for version in ("7.7.4.0", "7.7.5.0"):
            p = extended(version)[1]
            _, p = sfc_edit.plan(
                p, {}, "Mux", [dict(op="insert_pair", id=13, name="Cstep", condition="X9")]
            )
            op = dict(op="exchange_segments", id=22, count=2, other=24, other_count=1)
            audit, q = sfc_edit.plan(p, {}, "Mux", [op])
            self.assertEqual(audit["edits"][0]["lanes"], [6, 11])
            other = sfc_edit.ChartProject(q.binary)
            self.assertEqual([chart(other)[j]["next"] for j in (8, 13, 25, 21)], [24, 22, 9, 14])
            _, restored = sfc_edit.plan(other, {}, "Mux", [op])
            self.assertEqual(chart(restored), chart(p))
            self.assertEqual(restored.tasks, p.tasks)
            for change in (
                dict(count=0),
                dict(count=True),
                dict(other=20),
                dict(other=18),
                dict(other_count=2),
                dict(other=13),
                dict(count=3),
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    sfc_edit.plan(p, {}, "Mux", [op | change])

    def test_exchange_parallel(self):
        lanes = [
            dict(
                steps=[
                    dict(name=k + "One", condition="X1"),
                    dict(name=k + "Two", condition="X2"),
                    dict(name=k + "End"),
                ]
            )
            for k in ("Alpha", "Beta")
        ]
        steps = [
            dict(name="Entry", condition="X0"),
            dict(parallel=lanes, condition="X3"),
            dict(name="EndMux", condition="X4"),
        ]
        p = new_project.plan(dict(charts=[dict(name="Mux", steps=steps)]))[1]
        op = dict(op="exchange_segments", id=9, count=1, other=16, other_count=1)
        _, q = sfc_edit.plan(p, {}, "Mux", [op])
        self.assertEqual([chart(q)[j]["next"] for j in (8, 15)], [16, 9])
        self.assertEqual(chart(sfc_edit.plan(q, {}, "Mux", [op])[1]), chart(p))
