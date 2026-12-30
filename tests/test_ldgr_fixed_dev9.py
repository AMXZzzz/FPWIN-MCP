"""Synthetic LD_GR graphs. Test the public replacement and copy/verify paths."""

import tempfile
import unittest
from copy import deepcopy
from itertools import product
from pathlib import Path

from fpwin_mcp import gr7_ladder as ladder
from fpwin_mcp import ld_gr_redraw as redraw
from fpwin_mcp.project import Project, networks
from fpwin_mcp.workspace import Workspace, sha
from tests.samples import native
from tests.test_ldgr_series import MIXED, RUNG
from tests.test_pro_edits_extra import synthetic
from tests.test_shapes_dev3 import powered

NEXT = synthetic(
    8,
    """
B(B_CONTACT,,X0,3,1,5,3,);
B(B_CONTACT,,R1,9,1,11,3,N);
B(B_F,NSTL_NEXT_STEP!,,19,0,29,4,,?DEN?HStepNumber?AENO);
B(B_VARIN,,5,17,2,19,4,);
B(B_CONTACT,,R2,9,5,11,7,);
B(B_F,NSTL_NEXT_STEP!,,19,4,29,8,,?DEN?HStepNumber?AENO);
B(B_VARIN,,6,17,6,19,8,);
L(1,2,3,2);
L(5,2,7,2);
L(7,2,9,2);
L(11,2,19,2);
L(7,2,7,6);
L(7,6,9,6);
L(11,6,19,6);
L(1,0,1,8);
""",
)
TIMER = synthetic(
    5,
    """
B(B_CONTACT,,X0,3,1,5,3,);
B(B_F,TM_100ms!,,13,0,20,5,,?Dstart?HNum?DSV?AT);
B(B_VARIN,,2,11,2,13,4,);
B(B_VARIN,,42,11,3,13,5,);
B(B_F,NSTL_NEXT_STEP!,,37,0,47,4,,?DEN?HStepNumber?AENO);
B(B_VARIN,,5,35,2,37,4,);
L(1,2,3,2);
L(5,2,13,2);
L(20,2,37,2);
L(1,0,1,5);
""",
)
EDGE = synthetic(
    4,
    """
B(B_CONTACT,,X0,3,1,5,3,);
B(B_F,DF!,,8,0,13,3,,?Di?Co);
B(B_F,F0_MV!,,25,0,31,4,,?DEN?D@'s'?AENO?Cd);
B(B_VARIN,,4,23,2,25,4,);
B(B_VAROUT,,WR8,31,2,33,4,);
L(1,2,3,2);
L(5,2,8,2);
L(13,2,25,2);
L(1,0,1,4);
""",
)
BRIDGE = synthetic(
    6,
    """
B(B_CONTACT,,X0,3,1,5,3,);
B(B_CONTACT,,X1,9,1,11,3,);
B(B_CONTACT,,X2,15,1,17,3,);
B(B_COIL,,R0,21,1,23,3,);
B(B_CONTACT,,X3,9,4,11,6,N);
L(1,2,3,2);
L(5,2,7,2);
L(7,2,9,2);
L(11,2,13,2);
L(13,2,15,2);
L(17,2,21,2);
L(7,2,7,5);
L(7,5,9,5);
L(11,5,13,5);
L(13,2,13,5);
L(1,0,1,6);
""",
)
BUS = synthetic(
    9,
    """
B(B_CONTACT,,X0,3,1,5,3,);
B(B_COIL,,R1,9,1,11,3,);
B(B_COIL,,R2,9,4,11,6,);
B(B_COIL,,R3,9,7,11,9,);
L(1,2,3,2);
L(5,2,7,2);
L(7,2,9,2);
L(7,2,7,8);
L(7,5,9,5);
L(7,8,9,8);
L(1,0,1,9);
""",
)


def fixed(spec):
    return spec["stages"][0]["fixed_graph"]


class FixedGraph(unittest.TestCase):
    def change(self, block, number, value):
        spec = redraw.definition(block)
        before = deepcopy(spec)
        cell = fixed(spec)["cells"][number]
        cell[cell["editable"]] = value
        result = redraw.replace(block, **spec)
        self.assertEqual(redraw.definition(result), spec)
        self.assertEqual(redraw.replace(result, **before), block)
        ladder.verify_device_changes(block, result)
        return result

    def test_step_destinations_are_fixed(self):
        spec = redraw.definition(NEXT)
        self.assertEqual([c["numbers"] for c in fixed(spec)["cells"] if "control" in c], [[5], [6]])
        self.assertEqual(self.change(NEXT, 1, "R7"), NEXT.replace(",,R1,", ",,R7,"))
        self.assertEqual(self.change(NEXT, 3, "R7"), NEXT.replace(",,R2,", ",,R7,"))
        for index, key, value in [
            (2, "numbers", [7]),
            (1, "flags", "R"),
            (1, "contact", "X1"),
            (2, "control", "MC"),
            (3, "y", 5),
            (1, "editable", "flags"),
        ]:
            bad = deepcopy(spec)
            fixed(bad)["cells"][index][key] = value
            self.assertRaises(ValueError, redraw.replace, NEXT, **bad)
        for key in ("cells", "wires"):
            bad = deepcopy(spec)
            fixed(bad)[key].reverse()
            self.assertRaises(ValueError, redraw.replace, NEXT, **bad)
        self.assertRaises(ValueError, redraw.replace, RUNG, **spec)
        self.assertRaises(ValueError, redraw.replace, NEXT, **redraw.definition(RUNG))
        self.assertRaises(
            ValueError, ladder.verify_device_changes, NEXT, NEXT.replace(",,5,17,", ",,7,17,")
        )

    def test_one_typed_operand(self):
        self.assertEqual(self.change(TIMER, 1, "K47"), TIMER.replace(",,42,", ",,47,"))
        self.assertEqual(self.change(EDGE, 2, ["K9", "WR8"]), EDGE.replace(",,4,23,", ",,9,23,"))
        for data, i, value in [
            (TIMER, 1, "DT1"),
            (TIMER, 1, "K-2"),
            (TIMER, 1, "K99999"),
            (EDGE, 2, ["K2", "WR7"]),
            (EDGE, 2, ["K4", "DT8"]),
            (EDGE, 2, ["K4", "WR256"]),
        ]:
            self.assertRaises(ValueError, self.change, data, i, value)
        bad = redraw.definition(TIMER)
        fixed(bad)["cells"][1]["timer"] = "T1"
        self.assertRaises(ValueError, redraw.replace, TIMER, **bad)
        bad = redraw.definition(EDGE)
        fixed(bad)["cells"][1]["edge"] = "DFN"
        self.assertRaises(ValueError, redraw.replace, EDGE, **bad)

    def test_bridge_truth_table_and_bus_tap(self):
        changed = self.change(BRIDGE, 3, "R6")
        for x0, x1, x2, x3 in product((False, True), repeat=4):
            inputs = dict(X0=x0, X1=x1, X2=x2, X3=x3)
            self.assertEqual(powered(changed, inputs), dict(R6=x0 and (x1 or not x3) and x2))
        changed = self.change(BUS, 2, "R8")
        for x in [True, False]:
            self.assertEqual(powered(changed, dict(X0=x)), dict(R1=x, R8=x, R3=x))

    def test_reject_unknown_broken_or_bypassed_graph(self):
        for bad in [
            NEXT.replace("HStepNumber", "HStep"),
            NEXT.replace("B_VARIN", "B_VAROUT"),
            NEXT.replace("L(7,2,7,6);", ""),
            NEXT.replace("L(7,6,9,6);", "L(7,6,11,6);"),
            NEXT.replace("L(7,6,9,6);", "L(7,6,9,6);\nL(7,6,9,6);"),
            NEXT.replace("L(7,6,9,6);", "L(7,6,9,2);"),
            TIMER.replace("L(20,2,37,2);", "L(19,2,37,2);"),
            EDGE.replace("DF!", "UNKNOWN!"),
            BRIDGE.replace("L(13,2,13,5);", "L(13,2,13,4);"),
            BRIDGE.replace("L(7,5,9,5);", "L(1,5,13,5);"),
            BUS.replace("L(7,5,9,5);", "L(1,5,9,5);"),
            BUS.replace("L(7,8,9,8);", ""),
        ]:
            self.assertIsNone(redraw.definition(bad))

    def test_workspace_copy_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            body = MIXED.replace(RUNG.replace("\n", "\r\n"), NEXT.replace("\n", "\r\n"))
            raw = native(hardware={"gr_body": body})
            source = root / "sequence.pro"
            source.write_bytes(raw)
            w = Workspace([root], output=root / "out")
            w.load(source)
            item, _, net = w.network("Main", 2)
            meta, _ = ladder.network(w.current, item, 2, net[0], True)
            self.assertTrue(meta["redraw_editable"])
            spec = meta["redraw"]
            fixed(spec)["cells"][1]["contact"] = "R9"
            w.set_ld_gr_parallel("Main", 2, spec["stages"], spec["outputs"], sha(net[0]))
            result = w.save("revised", w.preview()["diff_sha256"])
            self.assertEqual(source.read_bytes(), raw)
            p = Project(Path(result["path"]).read_bytes())
            self.assertEqual(
                networks(p.sources[p.find("Main")["id"]])[1][0], net[0].replace(",,R1,", ",,R9,")
            )
