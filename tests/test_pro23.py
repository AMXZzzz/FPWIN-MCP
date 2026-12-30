"""Offline Pro7 native copy and layout regressions."""

import unittest

from fpwin_mcp import downgrade, fp0h, new_project, sfc_edit
from fpwin_mcp.project import Project
from tests.test_hardware18 import raw_copy
from tests.test_pro775 import mixed, sample
from tests.test_shapes_dev3 import edges


class Pro23(unittest.TestCase):
    def test_segment(self):
        for version in ("7.7.4.0", "7.7.5.0"):
            _, p = new_project.plan(
                dict(
                    version=version,
                    charts=[
                        dict(
                            name="Line",
                            steps=[
                                dict(name=name, condition=f"X{i}")
                                for i, name in enumerate(
                                    ("Entry", "Midway", "CloseGate", "Leaving", "LastStep")
                                )
                            ],
                        )
                    ],
                )
            )
            move = dict(op="move_segment", id=7, count=2, after_step=4)
            report, q = sfc_edit.plan(p, {}, "Line", [move])
            self.assertEqual(report["edits"][0]["steps"], [8, 10])
            self.assertIn((("Entry",), "X1", ("CloseGate",)), edges(q, "Line"))
            self.assertIn((("CloseGate",), "X2", ("Leaving",)), edges(q, "Line"))
            self.assertIn((("Leaving",), "X0", ("Midway",)), edges(q, "Line"))
            _, back = sfc_edit.plan(q, {}, "Line", [move | dict(after_step=6)])
            self.assertEqual(edges(back, "Line"), edges(p, "Line"))
            for change in [
                dict(count=True),
                dict(count=1),
                dict(count=5),
                dict(after_step=10),
                dict(after_step=8),
            ]:
                with self.assertRaises(ValueError):
                    sfc_edit.plan(p, {}, "Line", [move | change])

    def test_guarded_moves(self):
        code = "DT1 := 4; IF X0 AND NOT R1 THEN DT0 := INT#123; END_IF; DT2 := DT0;"
        src = sample(mixed(code))
        report, q, _ = downgrade.plan(Project(src), {}, None)
        self.assertTrue(report["can_save"])
        self.assertEqual(report["conversions"][0]["guarded_contacts"], 2)
        self.assertEqual(q.version, "7.7.4.0")
        text = Project(q.binary).sources[3]
        for part in [
            "B(B_CONTACT,,X0,3,2,5,4,);",
            "B(B_CONTACT,,R1,7,2,9,4,N);",
            "L(1,3,3,3);",
            "L(5,3,7,3);",
            "L(9,3,19,3);",
            "B(B_VARIN,,INT#123,",
        ]:
            self.assertIn(part, text)
        self.assertEqual(text.count("E_MOVE!"), 3)
        self.assertIn("NWTYPEST", Project(src).sources[3])
        self.assertIn(
            "B(B_CONTACT,,Flag",
            downgrade.lower(mixed("if Flag then x := y; end_if;"), "LD", bools={"flag"})[1],
        )

    def test_unsafe_guards(self):
        for code in (
            "IF X0 THEN x := y; x:=z; END_IF;",
            "IF X0 THEN a := 1; ELSE a := 2; END_IF;",
            "IF X0 THEN a := b/c; END_IF;",
            "IF X0 OR X1 THEN a := 2; END_IF;",
            "IF X0 THEN a := arr[0]; END_IF;",
            "IF X0 THEN b := 2;",
            "IF X0 AND X1 AND X2 AND X3 THEN v:=1; END_IF;",
            "IF unknown THEN x:=y; END_IF;",
        ):
            with self.subTest(code=code), self.assertRaises(ValueError):
                downgrade.lower(mixed(code), "LD")

    def test_ftp_group(self):
        p = raw_copy(new_project.blank(model=fp0h.ET), {577: "hide_login", 578: "hide_secret"})
        cfg = p.config
        r = cfg.ethernet("ftp")
        self.assertEqual(len(r["settings"]), 6)
        self.assertFalse(any(v["editable"] for v in r["settings"].values()))
        for group in [r, cfg.ethernet("all")]:
            self.assertNotIn("hide_login", str(group))
            self.assertNotIn("hide_secret", str(group))
        self.assertIsNone(r["settings"]["username"]["value"])
        self.assertIsNone(r["settings"]["password"]["value"])
        self.assertEqual(cfg.system_coverage()["ethernet.ftp"]["protected"], 2)
        self.assertEqual(sum(g["total"] for g in cfg.system_coverage().values()), len(cfg.rows))
        self.assertFalse(any(g["editable"] for g in cfg.system_coverage(True).values()))
        with self.assertRaises(ValueError):
            new_project.blank().config.ethernet("ftp")
