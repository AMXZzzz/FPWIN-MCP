"""Offline Pro7 redraw, SFC permutation and mixed-ST downgrade checks."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from fpwin_mcp import downgrade, gr7_ladder, ld_gr_redraw, new_project, sfc_asc, sfc_edit
from fpwin_mcp.project import Project, body_span, networks
from fpwin_mcp.workspace import Workspace, sha
from tests.samples import native
from tests.test_ldgr_series import MIXED, RUNG
from tests.test_pro775 import mixed, sample
from tests.test_sfc18 import example


def synthetic(height, body):
    a, b = body_span(RUNG)
    return RUNG[:a].replace("HEIGHT := 3", f"HEIGHT := {height}") + body.strip() + "\n" + RUNG[b:]


class PreservedLayouts(unittest.TestCase):
    def edit(self, block, spec):
        original = ld_gr_redraw.definition(block)
        self.assertIsNotNone(original)
        new = ld_gr_redraw.replace(block, **spec)
        gr7_ladder.verify_device_changes(block, new)
        self.assertEqual(ld_gr_redraw.definition(new), spec)
        self.assertEqual(ld_gr_redraw.replace(new, **original), block)
        return new

    def test_two_independent_rows(self):
        block = synthetic(
            9,
            """
B(B_CONTACT,,X0,3,1,5,3,);
B(B_COIL,,R1,9,1,11,3,);
B(B_CONTACT,,X2,3,4,5,6,);
B(B_COIL,,R4,9,4,11,6,);
B(B_CONTACT,,R3,3,7,5,9,);
L(1,2,3,2);
L(5,2,9,2);
L(1,5,3,5);
L(5,5,7,5);
L(7,5,9,5);
L(1,8,3,8);
L(5,8,7,8);
L(7,5,7,8);
L(1,0,1,9);
""",
        )
        for text in (block, block.replace("\n", "\r\n")):
            spec = ld_gr_redraw.definition(text)
            rows = spec["stages"][0]["rows"]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1]["stages"], [dict(parallel=[["X2"], ["R3"]])])
            rows[1]["stages"][0]["parallel"][0][0] = "X3"
            self.assertEqual(self.edit(text, spec), text.replace(",,X2,", ",,X3,"))
            rows[0]["stages"] = ["X5"]
            self.assertRaises(ValueError, ld_gr_redraw.replace, text, **spec)
            rows[:] = list(reversed(ld_gr_redraw.definition(text)["stages"][0]["rows"]))
            self.assertRaises(ValueError, ld_gr_redraw.replace, text, **spec)
        for extra in ["L(7,2,7,5);", "L(4,1,4,5);", "L(3,5,3,8);"]:
            self.assertIsNone(ld_gr_redraw.definition(block.replace("L(1,0,", extra + "\nL(1,0,")))

    def test_shared_bus_preserves_order(self):
        spec = dict(
            stages=[dict(parallel=[["X1"], ["/X2"]])],
            outputs=[dict(branches=[dict(contacts=["R2"], coil="R5"), dict(coil="R6")])],
        )
        block = ld_gr_redraw._render(RUNG, **spec)
        self.assertIn("L(7,2,7,5);", block)
        self.assertNotIn("rows", ld_gr_redraw.definition(block)["stages"][0])
        change = deepcopy(spec)
        change["outputs"][0]["branches"][0]["contacts"] = ["R3"]
        self.assertEqual(self.edit(block, change), block.replace(",,R2,", ",,R3,"))
        for part in [spec["outputs"][0]["branches"], spec["stages"][0]["parallel"]]:
            part.reverse()
            self.assertRaises(ValueError, ld_gr_redraw.replace, block, **spec)
            part.reverse()

    def test_step_prefix_is_fixed(self):
        block = synthetic(
            7,
            """
B(B_F,SSTP_STEP_START!,,7,0,17,4,,?DEN?HStepNumber?AENO);
B(B_VARIN,,5,5,2,7,4,);
B(B_COIL,,R8,3,5,5,7,);
L(1,2,7,2);
L(1,6,3,6);
L(1,0,1,7);
""",
        )
        spec = dict(stages=[dict(step_start=5)], outputs=[dict(coil="R9")])
        self.assertEqual(self.edit(block, spec), block.replace(",,R8,", ",,R9,"))
        self.assertRaises(ValueError, ld_gr_redraw.replace, RUNG, **spec)
        self.assertRaises(ValueError, ld_gr_redraw.replace, block, ["X1"], spec["outputs"])
        self.assertRaises(ValueError, ld_gr_redraw.replace, block, [dict(step_start=6)], spec["outputs"])
        self.assertRaises(ValueError, ld_gr_redraw.replace, block, spec["stages"], [dict(coil="Y2")])

    def test_positioning_pins_and_operand_types(self):
        for name, args, variant, invalid, title, width, height in [
            (
                "F380",
                ["H0", "K1", "K1"],
                ["H0", "K2", "K1"],
                ["H0", "K21", "K1"],
                "F380_Positioning_Start",
                14,
                6,
            ),
            ("F381", ["K0", "K0"], ["K0", "K1"], ["K0", "K2"], "F381_Positioning_Jog", 12, 5),
            ("F382", ["K0"], ["K1"], ["K6"], "F382_Positioning_Home", 12, 4),
            (
                "F384",
                ["H101", "K0", "K2", "DT4"],
                ["H101", "K0", "K2", "DT8"],
                ["H101", "K0", "K2", "DT32764"],
                "F384_POS_READ_DATA",
                13,
                6,
            ),
            (
                "F385",
                ["H102", "DT10", "K1", "H0"],
                ["H102", "DT20", "K1", "K0"],
                ["H101", "DT10", "K1", "H0"],
                "F385_POS_WRITE_DATA",
                12,
                7,
            ),
        ]:
            with self.subTest(name=name):
                stages = [dict(contact="X0", flags="R")]
                spec = dict(stages=stages, outputs=[dict(function=name, operands=args)])
                block = ld_gr_redraw._render(RUNG, **spec)
                self.assertIn(f"B(B_F,{title}!,,13,0,{13 + width},{height},,", block)
                self.assertIn("B(B_CONTACT,,X0,3,1,5,3,R);", block)
                self.assertIsNone(ld_gr_redraw.definition(block.replace("?DEN", "?DEn")))
                if name == "F384":
                    self.assertIn("B(B_VAROUT,,DT4,26,2,28,4,);", block)
                elif name == "F385":
                    self.assertIn("B(B_VARIN,,DT10,11,3,13,5,);", block)
                    self.assertIn("B(B_VARIN,,16#0,11,5,13,7,);", block)
                    self.assertNotIn("B_VAROUT", block)
                spec["outputs"][0]["operands"] = variant
                self.edit(block, spec)
                self.assertRaises(ValueError, ld_gr_redraw.replace, RUNG, **spec)
                self.assertRaises(
                    ValueError, ld_gr_redraw.replace, block, ["sys_bTrue"], spec["outputs"]
                )
                self.assertRaises(ValueError, ld_gr_redraw.replace, block, ["X1"], [dict(coil="R1")])
                spec["outputs"][0]["operands"] = invalid
                self.assertRaises(ValueError, ld_gr_redraw.replace, block, **spec)

    def test_positioning_shared_enable(self):
        outputs = [
            dict(function="F385", operands=["H102", "DT10", "K1", "H0"]),
            dict(function="F385", operands=["H102", "DT11", "K1", "H1"]),
            dict(function="F380", operands=["H1", "K1", "K1"]),
        ]
        spec = dict(stages=[dict(parallel=[["X0"], ["X2"]])], outputs=[dict(branches=outputs)])
        block = ld_gr_redraw._render(RUNG, **spec)
        self.assertIn("L(7,2,7,9);", block)
        self.assertIn("L(7,9,7,16);", block)
        self.assertIn("L(1,0,1,20);", block)
        outputs[:2] = reversed(outputs[:2])
        self.assertRaises(ValueError, ld_gr_redraw.replace, block, **spec)
        outputs[:2] = reversed(outputs[:2])
        outputs[1]["operands"][1] = "DT12"
        self.assertEqual(self.edit(block, spec), block.replace(",,DT11,", ",,DT12,"))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            src = root / "axis.pro"
            body = MIXED.replace(RUNG.replace("\n", "\r\n"), block.replace("\n", "\r\n"))
            raw = native(hardware={"gr_body": body})
            src.write_bytes(raw)
            w = Workspace([root], output=root / "out")
            w.load(src)
            item, _, net = w.network("Main", 2)
            meta, _ = gr7_ladder.network(w.current, item, 2, net[0], True)
            self.assertTrue(meta["redraw_editable"])
            self.assertEqual(meta["redraw"]["outputs"][0]["branches"][1]["operands"][1], "DT11")
            w.set_ld_gr_parallel("Main", 2, spec["stages"], spec["outputs"], sha(net[0]))
            out = w.save("axis-edited", w.preview()["diff_sha256"])
            self.assertEqual(raw, src.read_bytes())
            p = Project(Path(out["path"]).read_bytes())
            saved = networks(p.sources[p.find("Main")["id"]])[1][0]
            self.assertEqual(saved, net[0].replace(",,DT11,", ",,DT12,"))


class ImportedRungs(unittest.TestCase):
    def redraw(self, stages, out):
        spec = dict(stages=stages, outputs=[out])
        new = ld_gr_redraw.replace(RUNG, **spec)
        self.assertEqual(ld_gr_redraw.definition(new), spec)
        gr7_ladder.verify_device_changes(RUNG, new)
        self.assertEqual(ld_gr_redraw.replace(new, **ld_gr_redraw.definition(RUNG)), RUNG)
        return new

    def test_typed_pins(self):
        for name, args, values in [
            ("F0", ["K-12", "WR21"], ["-12", "WR21"]),
            ("F1", ["K65536", "WR254"], ["65536", "DWR254"]),
            ("F11", ["K1", "WR1", "WR3"], ["1", "WR1", "WR3"]),
            ("F23", ["DT1", "K2", "DT3"], ["DDT1", "2", "DDT3"]),
            ("F27", ["DT1", "DT2", "DT3"], ["DT1", "DT2", "DT3"]),
            ("F28", ["DT1", "K2", "DT3"], ["DDT1", "2", "DDT3"]),
            ("F35", ["DT25"], ["DT25"]),
            ("F36", ["DT30"], ["DDT30"]),
            ("F310", ["DT1", "DT3", "DT5"], ["RDT1", "RDT3", "RDT5"]),
            ("F311", ["DT1", "DT3", "DT5"], ["RDT1", "RDT3", "RDT5"]),
            ("F312", ["DT1", "DT3", "DT5"], ["RDT1", "RDT3", "RDT5"]),
            ("F313", ["DT1", "DT3", "DT5"], ["RDT1", "RDT3", "RDT5"]),
            ("F326", ["DT2", "DT4"], ["DDT2", "RDT4"]),
            ("F332", ["DT2", "DT4"], ["RDT2", "DDT4"]),
        ]:
            with self.subTest(name=name):
                new = self.redraw(["sys_bTrue"], dict(function=name, operands=args))
                actual = [r["operand"] for r in gr7_ladder.scan(new) if r["kind"].startswith("B_VAR")]
                self.assertEqual(actual, values)
                self.assertIsNone(ld_gr_redraw.definition(new.replace("?DEN", "?Den")))
        self.assertIsNone(ld_gr_redraw.definition(new.replace("RDT2", "DDT2")))

    def test_timer_and_coil(self):
        for mode, title, right in [
            ("TMX", "TM_100ms", 20),
            ("TMY", "TM_1s", 18),
            ("TMR", "TM_10ms", 19),
        ]:
            new = self.redraw(["R511F"], dict(timer="T10", mode=mode, preset="K15"))
            self.assertIn(f"B(B_F,{title}!,,13,0,{right},5,,?Dstart?HNum?DSV?AT);", new)
            self.assertIn("B(B_VARIN,,10,11,2,13,4,);", new)
            self.assertIn("B(B_VARIN,,15,11,3,13,5,);", new)
        new = self.redraw(["/T10", {"edge": "DFN"}], dict(coil="R2000", flags="E"))
        self.assertIn("B(B_F,DFN!,,8,0,13,3,,?Di?Co);", new)
        self.assertIn("B(B_COIL,,R2000,21,1,23,3,E);", new)

    def test_compare_and_save_copy(self):
        stages = [dict(compare="<>", bits=32, left="DT1", right="DT5"), "/X2"]
        outputs = [dict(coil="R2", flags="S")]
        expected = self.redraw(stages, outputs[0])
        self.assertIn("B(B_CONTACT,,DDT1 <> DDT5,7,1,9,3,);", expected)
        self.assertIn("B(B_CONTACT,,X2,17,1,19,3,N);", expected)
        self.assertIn("L(9,2,17,2);", expected)
        self.assertIsNone(ld_gr_redraw.definition(expected.replace("DDT5", "DT5")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            src = root / "data.pro"
            raw = native(hardware={"gr_body": MIXED})
            src.write_bytes(raw)
            w = Workspace([root], output=root / "out")
            w.load(src)
            token = sha(w.network("Main", 2)[2][0])
            w.set_ld_gr_parallel("Main", 2, stages, outputs, token)
            self.assertRaises(ValueError, w.set_ld_gr_parallel, "Main", 2, stages, outputs, token)
            out = w.save("edited", w.preview()["diff_sha256"])
            self.assertEqual(raw, src.read_bytes())
            p = Project(Path(out["path"]).read_bytes())
            saved = networks(p.sources[p.find("Main")["id"]])[1][0]
            self.assertEqual(saved, expected.replace("\n", "\r\n"))

    def test_timer_done_as_contact_path(self):
        for mode, right, contact in [("TMX", 20, 33), ("TMY", 18, 27)]:
            timer = dict(timer="T5", mode=mode, preset="K10")
            coil = dict(coil="R6", flags="S")
            direct = self.redraw(["X0", timer], coil)
            self.assertIn(f"L({right},2,{contact},2);", direct)
            self.assertIn(f"B(B_COIL,,R6,{contact},1,{contact + 2},3,S);", direct)
            via_contact = self.redraw(["X0", timer, "/X1"], coil)
            self.assertIn(f"B(B_CONTACT,,X1,{contact},1,{contact + 2},3,N);", via_contact)
            self.assertIn(f"L({contact + 2},2,{contact + 6},2);", via_contact)
        for stages in ([timer], ["X0", timer, timer], ["X0", dict(timer, mode="TMR")]):
            self.assertRaises(ValueError, ld_gr_redraw.replace, RUNG, stages, [coil])

    def test_compact_branches(self):
        rows = [
            dict(coil="R2", flags="E"),
            dict(function="F1", operands=["K99", "DT4"]),
            dict(function="F311", operands=["DT8", "DT10", "DT12"]),
            dict(timer="T10", mode="TMX", preset="DT20"),
        ]
        new = self.redraw(["X0"], dict(branches=rows))
        self.assertIn("NETWORK_HEIGHT := 17 ;", new)
        self.assertIn("B(B_F,F1_DMV!,,13,3,19,7,", new)
        self.assertIn("B(B_F,F311_FSUB!,,13,7,20,12,", new)
        self.assertIn("B(B_VARIN,,DT20,11,15,13,17,);", new)
        self.assertIn("L(7,2,7,5);\nL(7,5,13,5);\nL(7,5,7,9);", new)
        self.assertIsNone(ld_gr_redraw.definition(new.replace("L(7,5,7,9);", "")))
        new = self.redraw(["X0"], dict(branches=rows[1:]))
        self.assertIn("L(5,2,13,2);\nL(7,2,7,6);", new)
        new = self.redraw(["X0"], dict(branches=[dict(coil="R1"), dict(coil="R3")]))
        self.assertIn("B(B_COIL,,R3,9,4,11,6,);", new)
        self.assertIn("L(7,2,7,5);", new)
        for invalid in ([], rows[:1], rows * 5, [rows[1], None], [rows[1], {"branches": rows}]):
            self.assertRaises(ValueError, ld_gr_redraw.replace, RUNG, ["X0"], [dict(branches=invalid)])

    def test_converter_order_parallel_truth_table(self):
        from itertools import product

        from tests.test_shapes_dev3 import powered

        paths = [["X0"], ["X1", "/X2"], ["X3"]]
        stages = [dict(parallel=paths), "X4"]
        block = self.redraw(stages, dict(coil="R5"))
        self.assertIn("B(B_COIL,,R5,21,1,23,3,);\nB(B_CONTACT,,X1,3,4,5,6,);", block)
        self.assertIn("L(13,2,13,5);", block)
        self.assertIn("L(13,5,13,8);", block)
        for bits in product([True, False], repeat=5):
            expected = (bits[0] or (bits[1] and not bits[2]) or bits[3]) and bits[4]
            self.assertEqual(powered(block, {f"X{i}": v for i, v in enumerate(bits)}), {"R5": expected})
        for out, y in [
            (dict(function="F0", operands=["K3", "DT10"]), 6),
            (dict(timer="T5", mode="TMX", preset="K15"), 7),
        ]:
            block = self.redraw(stages, out)
            self.assertIn(f"L(13,2,13,{y});", block)
            self.assertIsNone(ld_gr_redraw.definition(block.replace(f"L(13,2,13,{y});", "")))
        for invalid in ([["X0"]], [["R1"], []], ["/R3", "X2"], [["X1"]] * 5):
            self.assertRaises(
                ValueError, ld_gr_redraw.replace, RUNG, [dict(parallel=invalid)], [dict(coil="R5")]
            )

    def test_reject_unsupported_variants(self):
        for out in [
            dict(timer="T1024", mode="TMX", preset="K10"),
            dict(timer="T1", mode="TMX", preset="K-1"),
            dict(timer="T1", mode="TMX", preset="K32768"),
            dict(function="F1", operands=["K3", "WR255"]),
            dict(function="F36", operands=["DT65535"]),
            dict(function="F310", operands=["DT1", "K1", "DT5"]),
            dict(function="F312", operands=["DT1", "DT2", "DT65535"]),
            dict(coil="T1", flags="S"),
        ]:
            self.assertRaises(ValueError, ld_gr_redraw.replace, RUNG, ["X0"], [out])
        for stage in [
            "R5120",
            "T1024",
            "sys_bUnknown",
            dict(compare="=", bits=16, left="DT1", right="K32768"),
            dict(compare="<>", bits=32, left="DT65535", right="DT0"),
        ]:
            self.assertRaises(ValueError, ld_gr_redraw.replace, RUNG, [stage], [dict(coil="R0")])


class ExistingCharts(unittest.TestCase):
    def test_three_way_order(self):
        choices = [dict(when=f"X{i}", name=f"Lane{i}", condition=f"X{i + 1}") for i in (0, 2, 4)]
        _, p = new_project.plan(
            dict(
                charts=[
                    dict(
                        name="Mux",
                        steps=[
                            dict(name="Entry", choices=choices),
                            dict(name="FinishMux", condition="X6"),
                        ],
                    )
                ]
            )
        )
        p = sfc_edit.ChartProject(p.binary)

        def apply(order):
            return sfc_edit.plan(p, [], "Mux", [dict(op="reorder_branches", id=5, order=order)])

        report, q = apply([16, 6, 11])
        self.assertEqual(report["edits"][0]["after"], [17, 7, 12])
        chart = sfc_asc.signature(q, q.find("Mux"))
        self.assertEqual([v[2] for v in chart["choices"]["Entry"]], ["X4", "X0", "X2"])
        for order in ([6, 11], [6, 11, 16], [6, 11, 11], [6, 11, 17], [6, 11, 16.0], None):
            self.assertRaises(ValueError, apply, order)

    def test_nested_parallel_and_choice_roundtrip(self):
        _, p = new_project.plan(example())
        p = sfc_edit.ChartProject(p.binary)
        ops = [
            dict(op="reorder_branches", id=5, order=[24, 6]),
            dict(op="reorder_branches", id=10, order=[16, 11]),
        ]
        _, q = sfc_edit.plan(p, [], "NestedCycle", ops)
        _, r = sfc_edit.plan(q, [], "NestedCycle", ops)
        body = p.find("NestedCycle")["body_id"]
        self.assertNotEqual(p.content(body), q.content(body))
        self.assertEqual(p.content(body), r.content(body))


class InlineST(unittest.TestCase):
    def test_spaced_selectors(self):
        code = "part [ 0 ] . data [ 2 ] := value [ 3 ] . count + 1;"
        report, p, _ = downgrade.plan(Project(sample(mixed(code))), {}, None)
        self.assertTrue(report["can_save"])
        self.assertIn("B(B_VARIN,,value[3].count + 1,", p.sources[3])
        self.assertIn("B(B_VAROUT,,part[0].data[2],", p.sources[3])
        code = "arr [ Idx ] . x := arr [ Idx ] . y;"
        self.assertIn("arr[Idx].x", downgrade.lower(mixed(code), "LD", {"idx"})[1])
        self.assertRaises(ValueError, downgrade.lower, mixed(code), "LD")
        for bad in ("1 . 2", "x [ Idx + 1 ]", "a [ 1 , 2 ]", "a . x y", "x [ 1 2 ]"):
            self.assertRaises(ValueError, downgrade.lower, mixed(f"x := {bad};"), "LD", {"idx"})
