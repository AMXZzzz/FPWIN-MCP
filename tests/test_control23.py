import unittest

from examples.verify_gr7_process import subroutine_sample
from fpwin_mcp import downgrade, new_project, sfc_edit
from fpwin_mcp.gr7_simulator import Controller
from fpwin_mcp.ladder_watch import control_sites, describe
from tests.test_pro775 import mixed
from tests.test_shapes_dev3 import edges


class Control(unittest.TestCase):
    def test_offline_call_depth_and_markers(self):
        controller = Controller()
        controller.call(
            None,
            "load",
            spec=subroutine_sample(),
            bit_values={"X0": True, "X1": True, "R1": False},
            dt_values={"DT310": 0, "DT11": 0},
        )
        token = controller.token

        def preview(debug):
            return controller.call(None, "debug", state_sha256=token, debug=debug, points=["DT11"])

        for n, mnemonic in {1: "CALL", 3: "ED", 4: "SUB", 6: "LBL", 8: "LOOP", 10: "RET"}.items():
            net = controller.native.select("#1", n)
            pos = control_sites(net, 1, n)[0]
            self.assertEqual(pos["mnemonic"], mnemonic)
            self.assertFalse(pos["live_state_verified"])
            self.assertEqual(preview(pos["debug"])["event"]["mnemonic"], mnemonic)
            w = describe(net, "#1", n, "0" * 64)
            if n == 1:
                self.assertTrue(w["logic"])
            if n == 8:
                self.assertTrue(w["logic"])
            if n == 3:
                self.assertIsNone(w)
        self.assertEqual(preview({"next_network": 1})["event"]["mnemonic"], "SUB")
        for d in [{"step_over": 1}, {"step_out": 3}]:
            result = preview(d)
            self.assertEqual(result["event"]["network"], 2)
            self.assertEqual(result["values"]["DT11"], 3)
            self.assertTrue(result["preview_only"])
        self.assertFalse(preview({"step_out": 0})["breakpoint_hit"])
        self.assertEqual(controller.token, token)
        self.assertEqual(controller.image["dt_values"]["DT11"], 0)
        for d in ({"step_out": -1}, {"step_out": 1, "network": 1, "pb": 1}, {"step_over": False}):
            with self.assertRaises(ValueError):
                preview(d)

    def test_held_if_else(self):
        code = "IF Ready AND NOT Blocked THEN A := B; B := INT#2; ELSE A := C; B := INT#3; END_IF;"

        def lower(source, local_names=("ready", "blocked", "a", "b")):
            return downgrade.lower(
                mixed(source), "LD", bools={"ready", "blocked"}, local_names=local_names
            )[1]

        text = lower(code)
        self.assertEqual(text.count("E_MOVE!"), 6)
        self.assertEqual(text.count("B(B_CONTACT,,Ready,3,2,5,4,N);"), 2)
        self.assertEqual(text.count("B(B_CONTACT,,Blocked,7,2,9,4,);"), 2)
        self.assertEqual(text.count("B(B_CONTACT,,Blocked,7,2,9,4,N);"), 2)
        self.assertNotIn("NWTYPEST", text)
        for invalid in [
            code.replace("A := B", "Ready := FALSE"),
            code.replace("B := INT#2", "Y0 := TRUE"),
            code.replace("Ready", "X0"),
            code.replace("ELSE", "ELSIF Ready"),
            code.replace("A := B", "A := B / C"),
            code.replace("END_IF;", ""),
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                lower(invalid)

    def test_reorder_and_round_trip(self):
        for version in ["7.7.4.0", "7.7.5.0"]:
            rows = [
                dict(name=name, condition="X" + str(i))
                for i, name in enumerate(("Entry", "Midway", "CloseGate", "Leaving", "LastStep"))
            ]
            _, project = new_project.plan(dict(version=version, charts=[dict(name="Line", steps=rows)]))
            change = dict(op="reorder_segment", id=5, order=[10, 6, 8])
            report, updated = sfc_edit.plan(project, {}, "Line", [change])
            self.assertEqual(report["edits"][0]["before"], [6, 8, 10])
            self.assertIn((("Entry",), "X2", ("Leaving",)), edges(updated, "Line"))
            self.assertIn((("Leaving",), "X0", ("Midway",)), edges(updated, "Line"))
            _, back = sfc_edit.plan(updated, {}, "Line", [change | dict(id=9, order=[6, 8, 10])])
            self.assertEqual(edges(back, "Line"), edges(project, "Line"))
            for order in ([10], [8, 10], [6, 8, 10], [8, 8, 10], [True, 8, 10], [6, 8, 99]):
                with self.assertRaises(ValueError):
                    sfc_edit.plan(project, {}, "Line", [change | dict(order=order)])
