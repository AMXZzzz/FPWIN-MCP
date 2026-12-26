"""Native refactoring against the synthetic demo; no IDE required."""

import unittest

from fpwin_mcp import additions, refactor
from fpwin_mcp.project import Project
from tests.test_native_edit import DEMO, sample


class RefactorTests(unittest.TestCase):
    def setUp(self):
        self.p = sample(Project((DEMO / "Mixed.pro").read_bytes()))

    def plan(self, *ops):
        return refactor.plan(self.p, {}, list(ops))

    def test_rename_and_delete_chain(self):
        names = ["SamplePair", "DemoPlus", "DemoWorker", "DemoMain"]
        ops = [dict(op="rename_object", name=n, new_name="New" + n) for n in names]
        r, q = self.plan(*ops)
        self.assertTrue(r["can_save"])
        self.assertEqual(self.plan(*ops)[0], r)
        self.assertIn("NewDemoPlus(", q.sources[q.find("NewDemoWorker")["id"]])
        self.assertIn("NewDemoPlus :=", q.sources[q.find("NewDemoPlus")["id"]])
        self.assertEqual(q.find("NewDemoMain")["variables"][0]["type"], "NewDemoWorker")
        self.assertEqual(q.find("NewDemoWorker")["variables"][0]["type"], "NewSamplePair")
        self.assertIn("NewDemoMain", q.tasks["Programs"])
        ops.extend(dict(op="delete_object", name="New" + n) for n in reversed(names))
        r, q = self.plan(*ops, dict(op="delete_variable", owner="GVL", name="G_Demo"))
        self.assertTrue(r["can_save"])
        self.assertEqual(q.tasks, {"Programs": ["Program_1", "AnotherLD"]})
        self.assertEqual(q.find("GVL")["variables"], [])
        self.assertFalse(set(self.p.find(n)["id"] for n in names) & q.objects.keys())
        q = additions.plan(q, {}, programs=[dict(name="Again", code="(* empty *)")])[1]
        self.assertIn("Again", [e["name"] for e in q.entries.values()])

    def test_references_block_batch(self):
        for op in [
            dict(op="delete_object", name=n) for n in ("DemoWorker", "DemoPlus", "SamplePair")
        ] + [
            dict(op="delete_variable", owner=o, name=n)
            for o, n in [
                ("DemoMain", "CounterInst"),
                ("SamplePair", "ValueB"),
                ("GVL", "G_Demo"),
                ("DemoPlus", "ArgX"),
            ]
        ]:
            r, q = self.plan(dict(op="unbind", name="AnotherLD"), op)
            self.assertFalse(r["can_save"])
            self.assertEqual(r["blocked_at"], 1)
            self.assertTrue(r["blockers"])
            self.assertIsNone(q)
        with self.assertRaises(ValueError):
            self.plan(dict(op="rename_object", name="DemoMain", new_name="demoplus"))

    def test_direct_address_impact_in_embedded_network(self):
        p = Project((DEMO / "Mixed.pro").read_bytes())
        _, self.p = additions.plan(
            p, {}, global_variables=[dict(name="NamedA", type="INT", address="%MW5.100")]
        )
        r, q = self.plan(dict(op="delete_variable", owner="GVL", name="NamedA"))
        self.assertIsNone(q)
        self.assertEqual(r["blockers"][0]["address"], "DT100")
        self.assertEqual(r["blockers"][0]["network"], 2)

    def test_comments_strings_and_local(self):
        self.p = additions.plan(
            self.p,
            {},
            definitions=[
                dict(
                    kind="FB",
                    name="Notes",
                    code="(* DemoPlus(TempVal); *)\n(* longer comment *)\nLocalX := DemoPlus(1);",
                    variables=[dict(name=n, type="INT") for n in ["TempVal", "LocalX"]],
                )
            ],
        )[1]
        _, q = self.plan(
            dict(op="delete_variable", owner="Notes", name="TempVal"),
            dict(op="rename_object", name="DemoPlus", new_name="PlusOne"),
        )
        text = q.sources[q.find("Notes")["id"]]
        self.assertIn("(* DemoPlus(TempVal); *)", text)
        self.assertIn("PlusOne(1)", text)
        self.assertEqual(len(q.find("Notes")["variables"]), 1)

    def test_missing_task_gets_real_object_and_binding(self):
        demo = self.p
        edit = refactor._Edit(demo, {})
        key = demo.task_details[-1]["id"]
        edit.drop_rows(8, 0, {key})
        edit.build.db.retire(2, edit.objects[key])
        edit.build.db.retire(6, demo.contents[key])
        self.p = Project(edit.build.db.finish())
        self.assertNotIn("Timer Interrupt", [t["name"] for t in self.p.task_details])
        r, q = self.plan(
            dict(op="create_task", name="AnotherLD", task="Timer Interrupt", interval_ms=20)
        )
        self.assertEqual(r["impacts"][0]["references"][0]["kind"], "create_task")
        self.assertNotEqual(q.task_details[-1]["id"], key)
        self.assertEqual(q.task_details[-1]["interval"], "T#20ms")
        self.assertEqual(q.tasks["Timer Interrupt"], ["AnotherLD"])
        self.assertEqual(q.sources, demo.sources)

    def test_program_and_body_index_split(self):
        from fpwin_mcp.catalog import Catalog

        _, q = additions.plan(
            self.p,
            {},
            programs=[
                dict(name=f"Block{i}", code=f"G_Demo := {i};", externals=["G_Demo"]) for i in range(90)
            ],
        )
        _, q = additions.plan(
            q, {}, bindings=[dict(program=f"Block{i}", task="Programs") for i in range(90)]
        )
        self.assertTrue(all(len(Catalog(q.binary).pages[i]) > 1 for i in (3, 5, 7)))
        self.assertEqual(q.tasks["Programs"][-1], "Block89")
        self.assertEqual(q.sources[q.find("Block89")["id"]].strip(), "G_Demo := 89;")
        self.assertEqual(q.find("Block89")["variables"][0]["name"], "G_Demo")

    def test_task_activation_order_and_timer(self):
        create = dict(op="create_task", name="AnotherLD", task="Timer Interrupt", interval_ms=20)
        r, q = self.plan(create)
        self.assertEqual(q.tasks["Timer Interrupt"], ["AnotherLD"])
        self.assertEqual(q.task_details[-1]["interval"], "T#20ms")
        self.assertEqual(q.task_details[-1]["priority"], "31")
        _, q = self.plan(
            create,
            dict(op="move_program", name="AnotherLD", task="Programs", index=0),
            dict(op="unbind", name="DemoMain"),
        )
        self.assertEqual(q.tasks, {"Programs": ["AnotherLD", "Program_1"]})
        for bad in (dict(task="MyTask"), dict(task="Programs"), dict(interval_ms=True), dict(index=-1)):
            with self.assertRaises(ValueError):
                self.plan(create | bad)
