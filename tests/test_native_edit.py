"""End-to-end native copy, editing and transaction regressions on synthetic projects."""

import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import additions, copy_pou, variable_csv, variable_edits
from fpwin_mcp.project import Project
from fpwin_mcp.workspace import Workspace, parse

DEMO = Path(__file__).resolve().parents[1] / "demo"


def sample(p):
    items = dict(
        global_variables=[dict(name="G_Demo", type="INT", initial="0")],
        definitions=[
            dict(
                kind="DUT",
                name="SamplePair",
                variables=[
                    dict(name="ValueA", type="INT", initial="0"),
                    dict(name="ValueB", type="INT", initial="0"),
                ],
            ),
            dict(
                kind="FUN",
                name="DemoPlus",
                return_type="INT",
                variables=[dict(name="ArgX", type="INT", scope="VAR_INPUT")],
                code="DemoPlus := ArgX + 1;",
            ),
            dict(
                kind="FB",
                name="DemoWorker",
                variables=[
                    dict(name="StatePair", type="SamplePair"),
                    dict(name="ResultOut", type="INT", scope="VAR_OUTPUT"),
                ],
                code="StatePair.ValueA := DemoPlus(StatePair.ValueB);\nResultOut := StatePair.ValueA;",
            ),
            dict(
                kind="PRG",
                name="DemoMain",
                externals=["G_Demo"],
                variables=[dict(name="CounterInst", type="DemoWorker")],
                code="CounterInst();\nG_Demo := CounterInst.ResultOut;",
            ),
            dict(
                kind="PRG", name="AnotherLD", language="LD", code=p.sources[57].replace("DT10", "DT20")
            ),
        ],
        bindings=[dict(task="Programs", program="DemoMain"), dict(task="Programs", program="AnotherLD")],
    )
    return additions.plan(p, {}, **items)[1]


class NativeEditTests(unittest.TestCase):
    def setUp(self):
        self.p = Project((DEMO / "Mixed.pro").read_bytes())
        self.src = sample(self.p)

    def test_dependency_closure_and_order(self):
        for file in ["Legacy.pro", "Mixed.pro"]:
            p = Project((DEMO / file).read_bytes())
            r, q = copy_pou.plan(p, {}, self.src, ["DemoMain"], task="Programs")
            self.assertEqual(r["objects"], ["SamplePair", "DemoPlus", "DemoWorker", "DemoMain"])
            self.assertEqual(q.tasks["Programs"], ["Program_1", "DemoMain"])
            self.assertEqual(q.find("DemoPlus")["return_type"], "INT")
            self.assertEqual(q.find("DemoWorker")["variables"][0]["type"], "SamplePair")
            self.assertEqual(q.find("DemoMain")["variables"][-1]["scope"], "VAR_EXTERNAL")
            self.assertEqual(q.find("GVL")["variables"][0]["name"], "G_Demo")
            again, none = copy_pou.plan(q, {}, self.src, ["DemoMain"], task="Programs")
            self.assertFalse(again["can_save"])
            self.assertIsNone(none)
            self.assertEqual(len(again["reused"]), 5)
            clash = copy_pou.plan(q, {}, self.src, ["DemoMain"], task="Programs 2")[0]
            self.assertTrue(clash["conflicts"])
        q = copy_pou.plan(self.p, {}, self.src, ["AnotherLD", "DemoMain"], task="Programs")[1]
        self.assertEqual(q.tasks["Programs"], ["Program_1", "AnotherLD", "DemoMain"])
        self.assertEqual(q.find("AnotherLD")["networks"], self.p.find("Program_1")["networks"])
        with self.assertRaises(ValueError):
            copy_pou.plan(Project((DEMO / "Legacy.pro").read_bytes()), {}, self.src, ["AnotherLD"])

    def test_collision_and_missing_dependency(self):
        _, target = additions.plan(self.p, {}, global_variables=[dict(name="G_Demo", type="BOOL")])
        report, out = copy_pou.plan(target, {}, self.src, ["DemoMain"])
        self.assertEqual(report["conflicts"], ["G_Demo"])
        self.assertIsNone(out)
        edited = Project(self.src.render({self.src.find("DemoPlus")["id"]: "DemoPlus := 0;"}))
        report, _ = copy_pou.plan(edited, {}, self.src, ["DemoMain"])
        self.assertEqual(report["conflicts"], ["DemoPlus"])
        self.src.find("GVL")["variables"].clear()
        with self.assertRaisesRegex(ValueError, "外部变量"):
            copy_pou.plan(self.p, {}, self.src, ["DemoMain"])

    def test_asc_and_user_library(self):
        for file, name, objects in [
            ("Reference.asc", "Main", ["FB_Count", "Main"]),
            ("Demo.sul", "F_Add", ["F_Add"]),
        ]:
            source = parse((DEMO / file).read_bytes(), (DEMO / file).suffix)
            r, q = copy_pou.plan(self.p, {}, source, [name])
            self.assertEqual(r["objects"], objects)
            self.assertTrue(q.find(name)["editable"])

    def test_csv_diff_and_growing_declarations(self):
        initial = self.src
        csv = variable_csv.export(initial, "GVL")["csv_text"]
        self.assertFalse(variable_edits.plan(initial, {}, "GVL", variables_csv=csv)[0]["can_save"])
        changed = (
            csv.replace("G_Demo,INT,0,,,", "G_Demo,INT,42,%MW5.151,长注释与地址,")
            + "Extra,BOOL,FALSE,,,VAR_GLOBAL\n"
        )
        with self.assertRaisesRegex(ValueError, "add_missing"):
            variable_edits.plan(initial, {}, "GVL", variables_csv=changed)
        report, q = variable_edits.plan(initial, {}, "GVL", variables_csv=changed, add_missing=True)
        self.assertEqual(len(report["added"]), 1)
        self.assertEqual(q.find("DemoMain")["variables"][-1]["initial"], "42")
        self.assertEqual(q.find("GVL")["variables"][0]["fp"], "DT151")
        self.assertEqual(initial.find("GVL")["variables"][0]["initial"], "0")
        report, w = variable_edits.plan(
            q, {}, "GVL", [dict(name="G_Demo", new_name="新值", comment="中文")]
        )
        self.assertEqual(report["changed_sources"], ["DemoMain"])
        self.assertIn("新值 :=", w.sources[w.find("DemoMain")["id"]])
        self.assertEqual(w.tasks, initial.tasks)
        self.assertEqual(w.find("GVL")["variables"][1]["name"], "Extra")
        self.assertEqual(w.find("DemoMain")["variables"][-1]["name"], "新值")
        with self.assertRaisesRegex(ValueError, "重叠"):
            variable_edits.plan(q, {}, "GVL", [dict(name="Extra", type="DINT", address="%MD5.150")])

    def test_rename_lexical_and_shadowing(self):
        text = "(* Before *) Before := Old.Before + Before; // Before\nFn(Before := Before, Done => Before); s := 'Before';"
        self.assertEqual(
            variable_edits.rename(text, "ST", {"before": "After"}),
            "(* Before *) After := Old.Before + After; // Before\nFn(Before := After, Done => After); s := 'Before';",
        )
        quoted = 'msg := "Before // (* "; Before := Before; (* Before (* test *) *)'
        self.assertEqual(
            variable_edits.rename(quoted, "ST", {"before": "After"}),
            quoted.replace("Before := Before", "After := After"),
        )
        code = (
            self.p.sources[57]
            .replace("DT100", "Before")
            .replace("L(1,0,1,5);", "B(B_CONTACT,,Before,5,2,7,4,R);\r\nB(B_COMMENT,,Before,3,1,26,6,);")
        )
        new = variable_edits.rename(code, "LD", {"before": "After"})
        self.assertIn("B(B_CONTACT,,After,", new)
        self.assertIn("B(B_COMMENT,,Before,", new)
        self.assertIn("DT101 := After", new)
        with self.assertRaisesRegex(ValueError, "局部变量"):
            variable_edits.plan(self.src, {}, "GVL", [dict(name="G_Demo", new_name="CounterInst")])
        report, q = variable_edits.plan(
            self.src, {}, "DemoMain", [dict(name="CounterInst", new_name="MyBlock")]
        )
        self.assertIn("MyBlock.ResultOut", q.sources[q.find("DemoMain")["id"]])
        self.assertEqual(len(report["changes"]), 1)

    def test_confined_transaction_stale_and_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src.pro").write_bytes(self.src.binary)
            (root / "dst.pro").write_bytes(self.p.binary)
            ro = Workspace([root], read_only=True)
            ro.load("dst.pro")
            digest = ro.copy_plan("src.pro", names=["DemoMain"])["plan_sha256"]
            with self.assertRaises(ValueError):
                ro.save_copy("a", digest, "src.pro", names=["DemoMain"])
            ws = Workspace([root], root / "out")
            ws.load("dst.pro")
            (root / "src.pro").write_bytes(
                variable_edits.plan(self.src, {}, "GVL", [dict(name="G_Demo", initial="5")])[1].binary
            )
            with self.assertRaisesRegex(ValueError, "计划"):
                ws.save_copy("a", digest, "src.pro", names=["DemoMain"])
            self.assertFalse((root / "out").exists())
            (root / "src.pro").write_bytes(self.src.binary)
            saved = ws.save_copy("a", digest, "src.pro", names=["DemoMain"])
            self.assertEqual(ws.current.sha256, self.p.sha256)
            self.assertEqual((root / "dst.pro").read_bytes(), self.p.binary)
            self.assertEqual((root / "src.pro").read_bytes(), self.src.binary)
            ws.load(saved["path"])
            request = dict(owner="GVL", changes=[dict(name="G_Demo", type="DINT")])
            plan, _ = ws.variable_plan(**request)
            with self.assertRaisesRegex(ValueError, "计划"):
                ws.save_variables("b", "0" * 64, **request)
            saved = ws.save_variables("b", plan["plan_sha256"], **request)
            self.assertEqual(
                Project(Path(saved["path"]).read_bytes()).find("DemoMain")["variables"][-1]["type"],
                "DINT",
            )
