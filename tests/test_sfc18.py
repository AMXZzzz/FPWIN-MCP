"""Exercise the documented SFC inputs offline. No installed IDE or sample projects required."""

import json
import re
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp import downgrade, pro7, refactor, sfc, sfc_asc, sfc_create, sfc_edit
from fpwin_mcp.asc import AscProject
from fpwin_mcp.new_project import plan
from fpwin_mcp.project import VERSION, Project
from tests.test_native_edit import DEMO
from tests.test_project_export import exported


def example(index=0):
    doc = (Path(__file__).parents[1] / "docs/sfc-creation.md").read_text(encoding="utf-8")
    return json.loads(re.findall(r"```json\n(.*?)\n```", doc, re.S)[index])


def edges(project, chart="NestedCycle"):
    view = sfc.read_chart(project, project.find(chart), limit=500)
    names = {row["id"]: row["name"] for row in view["items"]}
    return [
        (
            tuple(names[key] for key in row["from_steps"]),
            row["name"],
            tuple(names[key] for key in row["to_steps"]),
        )
        for row in view["items"]
        if row["kind"] == "transition"
    ]


class NestedCharts(unittest.TestCase):
    def test_direct_parallel_and_nested_choices_share_a_merge(self):
        spec = dict(
            charts=[
                dict(
                    name="Mux",
                    steps=[
                        dict(
                            name="SelectTask",
                            choices=[
                                dict(
                                    when="X0",
                                    steps=[
                                        dict(
                                            parallel=[dict(name="FeedA"), dict(name="FeedB")],
                                            condition="X1",
                                        )
                                    ],
                                ),
                                dict(
                                    when="X2",
                                    steps=[
                                        dict(
                                            name="RoutePart",
                                            choices=[
                                                dict(when="X3", name="SortA", condition="X4"),
                                                dict(when="X5", name="SortB", condition="X6"),
                                            ],
                                        )
                                    ],
                                ),
                            ],
                        ),
                        dict(name="AfterSelection", condition="X7"),
                    ],
                )
            ]
        )
        _, p = plan(spec)
        rows = edges(p, "Mux")
        self.assertIn((("SelectTask",), "X0", ("FeedA", "FeedB")), rows)
        self.assertIn((("FeedA", "FeedB"), "X1", ("AfterSelection",)), rows)
        self.assertIn((("SortA",), "X4", ("AfterSelection",)), rows)
        self.assertIn((("SortB",), "X6", ("AfterSelection",)), rows)

    def test_nested_reference_graph(self):
        spec = example()
        original = deepcopy(spec)
        report, p = plan(spec)
        self.assertEqual(spec, original)
        self.assertEqual(report, plan(spec)[0])
        self.assertEqual(
            report["charts"],
            [
                dict(
                    name="NestedCycle",
                    elements=58,
                    stages=18,
                    steps=16,
                    choice_groups=2,
                    parallel_groups=2,
                    max_branch_depth=2,
                    transitions=16,
                    linked_transitions=16,
                    resolved_conditions=16,
                    labels=0,
                    jumps=0,
                )
            ],
        )
        self.assertEqual(
            edges(sfc_edit.ChartProject(p.binary)),
            [
                (("Idle",), "LeftBranch", ("LoadLeft",)),
                (("LoadLeft",), "Done", ("PickLeft", "TraceLeft")),
                (("PickLeft",), "Done", ("PlaceLeft",)),
                (("PlaceLeft", "TraceLeft"), "IsReady", ("FinishLeft",)),
                (("FinishLeft",), "Done", ("WaitReady",)),
                (("Idle",), "RightBranch", ("LoadRight",)),
                (("LoadRight",), "Done", ("FinishRight",)),
                (("FinishRight",), "AllReady", ("WaitReady",)),
                (("WaitReady",), "AllReady", ("InspectPart", "PickPart")),
                (("InspectPart",), "LeftBranch", ("TestLeft",)),
                (("TestLeft",), "Done", ("RecordPart",)),
                (("InspectPart",), "RightBranch", ("TestRight",)),
                (("TestRight",), "AllReady", ("RecordPart",)),
                (("PickPart",), "Done", ("DropPart",)),
                (("RecordPart", "DropPart"), "Done", ("FinishStep",)),
                (("FinishStep",), "AllReady", ("",)),
            ],
        )
        sig = sfc_asc.signature(p, p.find("NestedCycle"))
        self.assertEqual(sig["actions"], {"SetDone": ("ST", "Done := TRUE;")})
        self.assertEqual(sig["steps"]["PickPart"][1], [("SetDone", ())])
        self.assertIn(
            (("PlaceLeft", "TraceLeft"), ("FinishLeft",), "IsReady", ("ST", "IsReady := AllReady;")),
            sig["transitions"],
        )
        for k in ("Idle", "InspectPart"):
            self.assertEqual([edge[2] for edge in sig["choices"][k]], ["LeftBranch", "RightBranch"])

    def test_three_levels_edit_and_downgrade(self):
        spec = example()
        branch = spec["charts"][0]["steps"][0]["choices"][0]["steps"][1]["parallel"][0]
        branch["steps"][0] = dict(
            name="PickLeft",
            choices=[
                dict(when="LeftBranch", name="TurnLeft", condition="AllReady"),
                dict(when="RightBranch", name="TurnRight", condition="Done"),
            ],
        )
        report, p = plan(spec)
        chart = report["charts"][0]
        self.assertEqual((chart["max_branch_depth"], chart["linked_transitions"]), (3, 19))
        self.assertEqual(chart["resolved_conditions"], 19)
        self.assertIn((("TurnRight",), "Done", ("PlaceLeft",)), edges(p))
        view = sfc.read_chart(p, p.find("NestedCycle"))
        step = next(n for n in view["items"] if n["name"] == "TurnLeft")
        _, q = sfc_edit.plan(
            p, {}, "NestedCycle", [dict(op="rename_step", id=step["id"], name="Rotate")]
        )
        self.assertIn((("Rotate",), "AllReady", ("PlaceLeft",)), edges(q))
        self.assertNotEqual(q.charts, p.charts)
        report, older, _ = downgrade.plan(q, {}, None)
        self.assertTrue(report["can_save"])
        self.assertFalse(report["verified_in_target_ide"])
        self.assertEqual(older.version, VERSION)
        self.assertEqual(older.charts, q.charts)
        self.assertEqual(edges(older), edges(q))

    def test_short_form_preserves_native_bytes(self):
        from examples.new_project import SEQUENCE

        spec = deepcopy(SEQUENCE)
        for branch in spec["charts"][0]["steps"][0]["choices"]:
            row = branch.copy()
            branch.clear()
            branch.update(when=row.pop("when"), steps=[row])
        group = spec["charts"][0]["steps"][2]
        group["parallel"] = [dict(steps=[row]) for row in group["parallel"]]
        self.assertEqual(plan(spec)[1].binary, plan(SEQUENCE)[1].binary)

    def test_reject_incomplete_paths_and_conflicts(self):
        for change in (
            dict(steps=[]),
            dict(steps="Idle"),
            dict(name="AlsoAStep"),
            dict(when=None),
            dict(when="NoSuchCondition"),
            dict(steps=[dict(name="missingCondition")]),
            dict(steps=[dict(name="iDle", condition="Done")]),
            dict(steps=[dict(name="Done", condition="Done")]),
            dict(steps=[dict(name="setdone", condition="Done")]),
            dict(steps=[dict(name="SomeStep", actions=["Missing"], condition="Done")]),
            dict(steps=[dict(name="SomeStep", choices=[], condition="Done")]),
        ):
            spec = example()
            spec["charts"][0]["steps"][0]["choices"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan(spec)
        for branch in (
            dict(name="Other", when="Done"),
            dict(steps=[dict(name="Other", condition="Done")]),
            dict(steps=[dict(name="Other", choices=[])]),
            dict(steps=[dict(name="Other"), dict(name="Missing")]),
            dict(steps=[dict(name="Other")], condition="Done"),
        ):
            spec = example()
            spec["charts"][0]["steps"][2]["parallel"][1] = branch
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                plan(spec)

    def test_global_budgets_apply_to_nested_paths(self):
        row = dict(name="StartCycle", condition="TRUE")
        group = dict(parallel=[dict(name="One"), dict(name="Two")], condition="TRUE")
        spec = dict(charts=[dict(name="Cycle", steps=[row, group])])
        group["parallel"][0] = dict(
            steps=[dict(name=f"Item{i}", condition="TRUE") for i in range(124)] + [dict(name="LastItem")]
        )
        r, _ = plan(spec)
        self.assertEqual(r["charts"][0]["stages"], 128)
        group["parallel"][0]["steps"].insert(0, dict(name="Overflow", condition="TRUE"))
        with self.assertRaisesRegex(ValueError, "128"):
            plan(spec)
        for count in (1, 13):
            group["parallel"] = [dict(name=f"Item{i}") for i in range(count)]
            with self.assertRaisesRegex(ValueError, "2..12"):
                plan(spec)
        spec["charts"][0]["steps"] = [
            dict(
                name=f"Check{i}",
                choices=[
                    dict(when="TRUE", name=f"Left{i}", condition="TRUE"),
                    dict(when="FALSE", name=f"Right{i}", condition="TRUE"),
                ],
            )
            for i in range(39)
        ]
        with self.assertRaisesRegex(ValueError, "500"):
            plan(spec)

    def test_semantic_and_binary_readback_reject_tampering(self):
        def wrong_record(prefix, n):
            if n["name"] == "TraceLeft":
                n = n | dict(name="OtherStep")
            return sfc_edit._record(prefix, n)

        with (
            patch.object(sfc_create, "_record", wrong_record),
            self.assertRaisesRegex(ValueError, "图元"),
        ):
            plan(example())
        decode = sfc.decode

        def partial_links(raw):
            nodes, folder = decode(raw)
            for n in nodes.values():
                if len(n.get("to_steps", [])) > 1:
                    n["to_steps"].pop()
            return nodes, folder

        with patch.object(sfc, "decode", partial_links), self.assertRaisesRegex(ValueError, "后步"):
            plan(example())
        write = sfc_create._content

        def changed_body(db, key, raw, old):
            raw = raw.replace("TRUE;".encode("utf-16le"), "TRUe;".encode("utf-16le"))
            return write(db, key, raw, old)

        with (
            patch.object(sfc_create, "_content", changed_body),
            self.assertRaisesRegex(ValueError, "正文"),
        ):
            plan(example())


class LabelledJumps(unittest.TestCase):
    def test_connect_records_in_full_asc(self):
        _, p = plan(example(1))
        fixture = exported(Project((DEMO / "Mixed.pro").read_bytes())).replace(
            "Program_1", "ReturnCycle"
        )
        chart = """VAR
Ready: BOOL;
Done: BOOL;
Retry: BOOL;
END_VAR
'SFC'
SFC *
INITIAL_STEP #111#Idle :
END_STEP
TRANSITION #112#Ready FROM #111#Idle TO #114#Working
END_TRANSITION
CONNECT #113#Again TO #114#Working
END_CONNECT
STEP #114#Working :
END_STEP
CONNECT #119#Again FROM #114#Working
    #118#Retry
END_CONNECT
TRANSITION #118#Retry
END_TRANSITION
TRANSITION #121#Done FROM #114#Working TO #122#
END_TRANSITION
FINAL_STEP #122# :
END_STEP
END_SFC
END_BODY
"""

        def read(text):
            asc = fixture[: fixture.index("'LD'")] + text + fixture[fixture.index("END_PROGRAM") :]
            return AscProject(asc.encode("utf-16"), ".asc")

        q = read(chart)
        pro7.check_export(p, q)
        self.assertEqual(edges(p, "ReturnCycle"), edges(q, "ReturnCycle"))
        items = sfc.read_chart(q, q.find("ReturnCycle"))["items"]
        jump = next(n for n in items if n["kind"] == "jump")
        self.assertEqual((jump["previous"], jump["label_id"], jump["target"]), (118, 113, 114))
        for old, new in (
            ("#119#Again", "#119#Elsewhere"),
            ("#113#Again TO #114#Working", "#113#Again TO #111#Idle"),
            ("#118#Retry", "#118#Other"),
            ("#118#Retry", "#121#Done"),
            ("END_CONNECT", "END_TRANSITION"),
            ("END_CONNECT", "END_CONNECT\nCONNECT #333#Again TO #114#Working\nEND_CONNECT"),
            ("TRANSITION #118#Retry", "TRANSITION #118#Retry FROM #114#Working TO #114#Working"),
            ("FINAL_STEP #122# :", "STEP #122# :"),
        ):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                read(chart.replace(old, new, 1))
        # These still describe valid ASC graphs, but not the requested one.
        for changed in (
            chart.replace("Again", "Elsewhere"),
            chart.replace("#118#Retry", "#118#Done"),
            chart.replace("Again FROM #114#Working", "Again FROM #111#Idle"),
        ):
            with self.assertRaisesRegex(ValueError, "ASC"):
                pro7.check_export(p, read(changed))

    def test_label_jump_and_final_step(self):
        report, p = plan(example(1))
        chart = report["charts"][0]
        self.assertEqual((chart["labels"], chart["jumps"], chart["linked_transitions"]), (1, 1, 3))
        self.assertEqual(
            edges(p, "ReturnCycle"),
            [
                (("Idle",), "Ready", ("Working",)),
                (("Working",), "Retry", ("Working",)),
                (("Working",), "Done", ("",)),
            ],
        )
        e = p.find("ReturnCycle")
        nodes, _ = sfc.decode(p.content(e["body_id"]))
        self.assertEqual(
            (nodes[6]["kind"], nodes[6]["target"], nodes[6]["jump_ids"]), ("label", 7, [11])
        )
        self.assertEqual((nodes[11]["kind"], nodes[11]["label_id"], nodes[11]["target"]), ("jump", 6, 7))
        self.assertEqual(nodes[14]["kind"], "end")
        _, q = sfc_edit.plan(p, {}, "ReturnCycle", [dict(op="rename_step", id=7, name="RepeatWork")])
        self.assertIn((("RepeatWork",), "Retry", ("RepeatWork",)), edges(q, "ReturnCycle"))
        after, _ = sfc.decode(q.content(e["body_id"]))
        self.assertEqual([after[k]["name"] for k in (6, 11)], ["Again", "Again"])
        report, older, _ = downgrade.plan(q, {}, None)
        self.assertTrue(report["can_save"])
        self.assertEqual(q.charts, older.charts)
        with self.assertRaisesRegex(ValueError, "重定向标签"):
            sfc_edit.plan(p, {}, "ReturnCycle", [dict(op="redirect_jump", id=6, target=4)])

    def test_rename_label_updates_only_its_jump_references(self):
        _, p = plan(example(1))
        report, q = sfc_edit.plan(p, {}, **example(2))
        self.assertEqual(report["edits"][1]["jump_ids"], [11])
        nodes, _ = sfc.decode(q.content(q.find("ReturnCycle")["body_id"]))
        self.assertEqual((nodes[6]["name"], nodes[11]["name"]), ("TryAgain", "TryAgain"))
        self.assertEqual((nodes[7]["name"], nodes[11]["target"]), ("RepeatWork", 7))
        self.assertIn((("RepeatWork",), "Retry", ("RepeatWork",)), edges(q, "ReturnCycle"))
        for name in ("Idle", "Working", "ready", "TRUE"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                sfc_edit.plan(p, {}, "ReturnCycle", [dict(op="rename_label", id=6, name=name)])
        with self.assertRaisesRegex(ValueError, "可编辑"):
            refactor.plan(p, {}, [dict(op="rename_object", name="ReturnCycle", new_name="OtherCycle")])

    def test_dangling_label_in_native_rows_is_not_a_step_reference(self):
        _, p = plan(example(1))
        nodes, _ = sfc.decode(p.content(p.find("ReturnCycle")["body_id"]))
        nodes[11].update(type_code=9, kind="label", name="Idle")
        del nodes[11]["target"], nodes[11]["label_id"]
        sfc._wiring(nodes)
        self.assertIsNone(nodes[11]["target"])
        self.assertFalse(nodes[10]["linked"])
        with self.assertRaises(ValueError):
            sfc_edit._check_graph(nodes)

    def test_cannot_redirect_into_or_out_of_parallel_paths(self):
        def loop(name):
            return dict(
                name=name,
                label=f"Label{name}",
                choices=[
                    dict(when="Retry", jump=f"Label{name}"),
                    dict(when="Ready", jump=f"Label{name}"),
                    {"when": "Done", "continue": True},
                ],
            )

        spec = example(1)
        steps = spec["charts"][0]["steps"]
        steps[1] = loop("Outer")
        steps.append(
            dict(
                parallel=[
                    dict(
                        steps=[
                            dict(name="EnterBranch", condition="Ready"),
                            loop("Inner"),
                            dict(name="LeaveBranch"),
                        ]
                    ),
                    dict(name="OtherBranch"),
                ],
                condition="Done",
            )
        )
        steps.append(loop("AfterGroup"))
        _, p = plan(spec)
        items = sfc.read_chart(p, p.find("ReturnCycle"))["items"]
        labels = {n["name"]: n for n in items if n["kind"] == "label"}

        def redirect(src, dest):
            return sfc_edit.plan(
                p,
                {},
                "ReturnCycle",
                [dict(op="redirect_jump", id=labels[src]["jump_ids"][0], target=labels[dest]["target"])],
            )

        for a, b in (
            ("LabelInner", "LabelOuter"),
            ("LabelAfterGroup", "LabelInner"),
            ("LabelOuter", "LabelAfterGroup"),
        ):
            with self.subTest(a=a, b=b), self.assertRaisesRegex(ValueError, "同一序列"):
                redirect(a, b)
        _, q = redirect("LabelAfterGroup", "LabelOuter")
        self.assertIn((("AfterGroup",), "Retry", ("Outer",)), edges(q, "ReturnCycle"))

    def test_redirect_one_of_several_jumps(self):
        spec = example(1)
        steps = spec["charts"][0]["steps"]
        steps.insert(1, dict(name="PickPart", label="Restart", condition="Ready"))
        steps[2]["choices"].insert(1, dict(when="Ready", jump="Restart"))
        steps.append(
            dict(
                name="CheckPart",
                choices=[
                    dict(when="Retry", jump="Again"),
                    {"when": "Done", "continue": True},
                ],
            )
        )
        report, p = plan(spec)
        self.assertEqual((report["charts"][0]["jumps"], report["charts"][0]["labels"]), (3, 2))
        view = sfc.read_chart(p, p.find("ReturnCycle"))
        again, restart = [
            next(n for n in view["items"] if n["name"] == name and n["kind"] == "label")
            for name in ("Again", "Restart")
        ]
        self.assertEqual(len(again["jump_ids"]), 2)
        label_edit = dict(op="rename_label", id=again["id"], name="Redo")
        report, renamed = sfc_edit.plan(p, {}, "ReturnCycle", [label_edit])
        self.assertEqual(report["edits"][0]["jump_ids"], again["jump_ids"])
        self.assertEqual(edges(p, "ReturnCycle"), edges(renamed, "ReturnCycle"))
        _, q = sfc_edit.plan(
            p,
            {},
            "ReturnCycle",
            [dict(op="redirect_jump", id=again["jump_ids"][1], target=restart["target"])],
        )
        self.assertIn((("CheckPart",), "Retry", ("PickPart",)), edges(q, "ReturnCycle"))
        self.assertIn((("Working",), "Retry", ("Working",)), edges(q, "ReturnCycle"))
        self.assertIn((("CheckPart",), "Retry", ("Working",)), edges(p, "ReturnCycle"))
        with self.assertRaisesRegex(ValueError, "未被跳转使用"):
            sfc_edit.plan(
                p,
                {},
                "ReturnCycle",
                [dict(op="redirect_jump", id=restart["jump_ids"][0], target=again["target"])],
            )

    def test_invalid_jumps_and_scope_crossings(self):
        for change in (
            dict(jump="Working"),
            dict(jump=None),
            dict(jump=""),
            dict(jump="Unknown"),
            dict(jump="Again", name="Other"),
            dict(jump="Again", condition="Done"),
            dict(jump="Again", steps=[]),
            dict(jump="Again", when="NoSuchCondition"),
        ):
            spec = example(1)
            spec["charts"][0]["steps"][1]["choices"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan(spec)
        for outlet in ({"continue": False}, {"continue": 1}, {"jump": "Again"}, {"name": "Unused"}):
            spec = example(1)
            spec["charts"][0]["steps"][1]["choices"][1] = dict(when="Done") | outlet
            with self.subTest(outlet=outlet), self.assertRaises(ValueError):
                plan(spec)
        for label in ("Idle", "working", "Ready", "Unreferenced"):
            spec = example(1)
            spec["charts"][0]["steps"].insert(1, dict(name="Inserted", label=label, condition="Done"))
            with self.subTest(label=label), self.assertRaises(ValueError):
                plan(spec)
        spec = example(1)
        spec["charts"][0]["jump"] = "Idle"
        with self.assertRaises(ValueError):
            plan(spec)
        spec = example(1)
        spec["charts"][0]["steps"][0]["label"] = "Initial"
        with self.assertRaisesRegex(ValueError, "转移后的普通步"):
            plan(spec)
        spec = example(1)
        spec["charts"][0]["steps"].append(
            dict(
                parallel=[
                    dict(
                        steps=[
                            dict(
                                name="CheckBranch",
                                choices=[
                                    dict(when="Retry", jump="Again"),
                                    {"when": "Done", "continue": True},
                                ],
                            ),
                            dict(name="AfterCheck"),
                        ]
                    ),
                    dict(name="OtherBranch"),
                ],
                condition="Done",
            )
        )
        with self.assertRaisesRegex(ValueError, "同一序列"):
            plan(spec)
