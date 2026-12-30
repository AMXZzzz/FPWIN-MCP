"""Pro7 labelled sequence and mutually exclusive branch jumps."""

import unittest

from fpwin_mcp import sfc, sfc_edit
from fpwin_mcp.new_project import plan
from tests.test_sfc18 import edges


def route(dest):
    return [{"when": "X1", "jump": dest}, {"when": "X2", "continue": True}]


def graph():
    return dict(
        name="Paths",
        jump_scope="choice",
        steps=[
            dict(name="Idle", choices=route("Result")),
            dict(
                name="RoutePart",
                choices=[
                    dict(when="X3", steps=[dict(name="PickPart", choices=route("NextLane"))]),
                    dict(when="X4", steps=[dict(name="SendPart", label="NextLane", condition="X5")]),
                ],
            ),
            dict(name="Rejoined", condition="X7"),
            dict(name="FinishWork", label="Result", condition="X6"),
        ],
    )


class LabelTests(unittest.TestCase):
    def redirect(self, c, version, source, target, scope):
        _, p = plan(dict(version=version, charts=[c]))

        def labels(doc):
            return {
                n["name"]: n
                for n in sfc.read_chart(doc, doc.find(c["name"]))["items"]
                if n["type_code"] == 9
            }

        before = labels(p)
        ident = before[source]["jump_ids"][0]
        edit = dict(op="redirect_jump", id=ident, target=before[target]["target"], jump_scope=scope)
        result, new = sfc_edit.plan(p, {}, c["name"], [edit])
        self.assertEqual(result["edits"][0]["jump_scope"], scope)
        self.assertIn(ident, labels(new)[target]["jump_ids"])
        self.assertEqual(before, labels(p))
        return new

    def test_redirect_existing_choice_and_sequence(self):
        for version in ("7.7.4.0", "7.7.5.0"):
            c = graph()
            c["steps"][0]["choices"].insert(1, dict(when="X7", jump="Result"))
            c["steps"].append(dict(name="LastStep", label="LastLabel", choices=route("LastLabel")))
            with self.assertRaisesRegex(ValueError, "跨选择"):
                self.redirect(c, version, "Result", "NextLane", "sequence")
            new = self.redirect(c, version, "Result", "NextLane", "choice")
            self.assertIn((("Idle",), "X1", ("SendPart",)), edges(new, "Paths"))
            new = self.redirect(c, version, "Result", "LastLabel", "sequence")
            self.assertIn((("Idle",), "X1", ("LastStep",)), edges(new, "Paths"))
            with self.assertRaises(ValueError):
                self.redirect(c, version, "Result", "LastLabel", "backward")
            with self.assertRaises(ValueError):
                self.redirect(c, version, "Result", "LastLabel", "any")
            with self.assertRaises(ValueError):
                self.redirect(c, version, "NextLane", "Result", "choice")

    def test_redirect_cannot_cross_or_enter_parallel_lanes(self):
        c = dict(
            name="Lanes",
            jump_scope="choice",
            steps=[
                dict(
                    name="InitialLane", choices=[dict(when="X6", jump="LastLabel"), *route("LastLabel")]
                ),
                dict(
                    parallel=[
                        dict(
                            steps=[
                                dict(
                                    name="A1", choices=[dict(when="X7", jump="LoopA"), *route("LoopA")]
                                ),
                                dict(name="A2", label="LoopA"),
                            ]
                        ),
                        dict(
                            steps=[
                                dict(name="B1", choices=route("LoopB")),
                                dict(name="B2", label="LoopB"),
                            ]
                        ),
                    ],
                    condition="X3",
                ),
                dict(name="LastLane", label="LastLabel", condition="X4"),
            ],
        )
        for src, dst in (("LoopA", "LoopB"), ("LoopA", "LastLabel"), ("LastLabel", "LoopB")):
            with self.subTest(src=src, dst=dst), self.assertRaisesRegex(ValueError, "并行支路"):
                self.redirect(c, "7.7.5.0", src, dst, "choice")

    def test_choice_and_forward_edges(self):
        for v in ("7.7.4.0", "7.7.5.0"):
            c = graph()
            c["steps"][0]["choices"][0]["jump"] = "result"
            _, p = plan(dict(version=v, charts=[c]))
            view = sfc.read_chart(p, p.find("Paths"))
            self.assertEqual(view["linked_transitions"], 9)
            self.assertIn((("Idle",), "X1", ("FinishWork",)), edges(p, "Paths"))
            self.assertIn((("PickPart",), "X1", ("SendPart",)), edges(p, "Paths"))

    def test_jump_scopes(self):
        c = graph()
        del c["jump_scope"]
        with self.assertRaisesRegex(ValueError, "已经定义"):
            plan(dict(charts=[c]))
        c["jump_scope"] = "sequence"
        with self.assertRaisesRegex(ValueError, "跨选择"):
            plan(dict(charts=[c]))
        del c["steps"][1]
        _, p = plan(dict(charts=[c]))
        self.assertIn((("Idle",), "X1", ("FinishWork",)), edges(p, "Paths"))
        c["steps"][0]["choices"] = route("Unknown")
        with self.assertRaisesRegex(ValueError, "未定义"):
            plan(dict(charts=[c]))

    def test_simultaneous_lanes_not_interchangeable(self):
        c = dict(
            name="ParallelPaths",
            jump_scope="choice",
            steps=[
                dict(name="StartHere", condition="X0"),
                dict(
                    parallel=[
                        dict(
                            steps=[
                                dict(name="FirstLane", choices=route("SecondTarget")),
                                dict(name="EndFirst"),
                            ]
                        ),
                        dict(
                            steps=[
                                dict(name="SecondLane", condition="X3"),
                                dict(name="EndSecond", label="SecondTarget"),
                            ]
                        ),
                    ],
                    condition="X4",
                ),
            ],
        )
        with self.assertRaisesRegex(ValueError, "并行支路"):
            plan(dict(charts=[c]))
