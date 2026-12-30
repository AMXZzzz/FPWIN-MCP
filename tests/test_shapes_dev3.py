"""Measured LD_GR boxes, SFC edits, FP0R settings, ST lowering and ASC variants."""

import unittest
from itertools import product

from fpwin_mcp import downgrade, fp0r, new_project, sfc_edit
from fpwin_mcp import gr7_ladder as ld
from fpwin_mcp import ld_gr_redraw as redraw
from fpwin_mcp.asc import AscProject
from fpwin_mcp.project import Project
from tests.test_ldgr_series import RUNG
from tests.test_pro775 import mixed, sample
from tests.test_serial_buffers import COPY, WIDE
from tests.test_sfc18 import edges


def powered(block, bits):
    """Follow the drawn wires directly, independent of the authoring spec."""
    nodes = {(1, 2)}
    arcs = []
    coils = {}
    for r in ld.scan(block):
        if r["kind"] == "wire":
            x, y, u, v = r["points"]
            for a in range(x, u + 1):
                for b in range(y, v + 1):
                    if a < u:
                        arcs.append(((a, b), (a + 1, b)))
                    if b < v:
                        arcs.append(((a, b), (a, b + 1)))
        elif r["kind"] == "B_CONTACT":
            if bits[r["operand"]] ^ bool(r["flags"]):
                x, y, u, _ = r["rect"]
                arcs.append(((x, y + 1), (u, y + 1)))
        elif r["kind"] == "B_COIL":
            x, y, *_ = r["rect"]
            coils[r["operand"]] = (x, y + 1)
    while True:
        size = len(nodes)
        for a, b in arcs:
            if a in nodes or b in nodes:
                nodes.update((a, b))
        if len(nodes) == size:
            return {k: v in nodes for k, v in coils.items()}


class Shapes(unittest.TestCase):
    def test_unequal_paths_shared_buses_and_multiple_coils(self):
        stages = ["X0", [["X1", "/X2"], ["X3"], ["X4"]], [["X5"], ["X6", "X7"]], "X8"]
        outputs = [dict(coil="R0"), dict(coil="Y1")]
        b = redraw.replace(RUNG, stages, outputs)
        ld.verify_device_changes(RUNG, b)
        self.assertEqual(redraw.definition(b), dict(stages=stages, outputs=outputs))
        self.assertEqual(redraw.replace(b, **redraw.definition(RUNG)), RUNG)
        for bits in product([True, False], repeat=9):
            x = dict(enumerate(bits))
            on = x[0] and ((x[1] and not x[2]) or x[3] or x[4]) and (x[5] or (x[6] and x[7])) and x[8]
            self.assertEqual(powered(b, {f"X{i}": v for i, v in x.items()}), dict(R0=on, Y1=on))
        for bad in [
            b.replace("L(1,0,", "L(2,0,"),
            b.replace("11 ;", "3 ;"),
            b.replace("合成测试", "other"),
            b.replace("B(B_COIL", "B(B_COMMENT"),
        ]:
            self.assertRaises(ValueError, ld.verify_device_changes, RUNG, bad)

    def test_rebuild_functions(self):
        boxes = {
            "F11": ["K3", "DT20", "DT22"],
            "F30": ["DT20", "K11", "DT30"],
            "F31": ["DT30", "K65536", "DT34"],
            "F33": ["DT34", "K5", "DT40"],
            "F39": ["DT10", "K2", "DT10"],
        }
        for fn, args in boxes.items():
            spec = dict(stages=["R0"], outputs=[dict(function=fn, operands=args)])
            b = redraw.replace(RUNG, **spec)
            self.assertEqual(redraw.definition(b), spec)
            if fn in ("F11", "F31"):
                self.assertIn(COPY if fn == "F11" else WIDE, b)
            self.assertIsNone(redraw.definition(b.replace("?DEN", "?DEn")))
            self.assertEqual(redraw.replace(b, **redraw.definition(RUNG)), RUNG)
        definition = dict(stages=["X0", {"edge": "DF"}], outputs=[dict(coil="R0")])
        self.assertEqual(redraw.definition(redraw.replace(RUNG, **definition)), definition)

    def test_signed_single_word_box(self):
        for fn, args in (("F11", ["K-32768", "DT1", "DT3"]), ("F30", ["DT1", "K-3", "DT100"])):
            spec = dict(stages=[[["R0"], ["/X1"]]], outputs=[dict(function=fn, operands=args)])
            block = redraw.replace(RUNG, **spec)
            self.assertIn("B(B_VARIN,,-", block)
            self.assertEqual(redraw.definition(block), spec)
            self.assertEqual(redraw.replace(block, **redraw.definition(RUNG)), RUNG)

    def test_reject_guesses(self):
        for o in (
            dict(coil="Y2", mode="SET"),
            dict(coil="X1"),
            dict(coil="Y1);"),
            dict(function="F11", operands=["K1", "DT10", "DT3"]),
            dict(function="F11", operands=["K-32769", "DT1", "DT3"]),
            dict(function="F31", operands=["DT1", "K-1", "DT30"]),
            dict(function="F31", operands=["DT1", "K2", "DT65535"]),
            dict(function="F33", operands=["DT1", "K0", "DT4"]),
            dict(function="F20", operands=["K1", "DT4"]),
        ):
            self.assertRaises(ValueError, redraw.replace, RUNG, ["R0"], [o])
        for stages in ([[["X0"], []]], ["R0"] * 10, [["X1"]], ["/X0", {"edge": "DF/"}]):
            self.assertRaises(ValueError, redraw.replace, RUNG, stages, [dict(coil="Y1")])

    def test_legacy_declarations(self):
        data = (
            "var_global non_retain\ra,b : INT; x AT %MX0.0.1 : BOOL; (* flag *)\r"
            "s:STRING := 'a;(*x*)'; arrayValue : ARRAY [0..1]\rOF INT;\rend_var\r"
        )
        for raw in [data.encode("utf-8-sig"), data.encode("utf-16")]:
            p = AscProject(raw, ".asc")
            variables = p.find("GVL")["variables"]
            self.assertEqual([v["name"] for v in variables], ["a", "b", "x", "s", "arrayValue"])
            self.assertEqual(variables[-1]["type"], "ARRAY [0..1] OF INT")
            self.assertEqual(variables[3]["initial"], "'a;(*x*)'")
            self.assertEqual(variables[2]["comment"], "flag")
            self.assertEqual(variables[0]["scope"], "VAR_GLOBAL_NON_RETAIN")
            f, a, b, _ = p.addresses[variables[2]["id"]]
            self.assertEqual(p.documents[f][0][a:b], "%MX0.0.1")
            self.assertRaises(ValueError, p.render, {})
        for bad in ("a,A : INT;", "a,b AT %MX0.0.1 : BOOL;", "a : INT", "s:STRING := 'abc;"):
            self.assertRaises(
                ValueError, AscProject, ("VAR_GLOBAL\n" + bad + "\nEND_VAR").encode(), ".asc"
            )

    def test_complex_st(self):
        code = "flag := NOT (dt100 >= 1) AND (dt101 MOD 2 = 0) OR a XOR b; val := -1.2E-4;"
        report, lowered, _ = downgrade.plan(Project(sample(mixed(code))), {}, None)
        self.assertTrue(report["can_save"])
        q = Project(lowered.binary)
        self.assertEqual(q.version, "7.7.4.0")
        self.assertIn("NOT (dt100 >= 1) AND (dt101 MOD 2 = 0) OR a XOR b", q.sources[3])
        self.assertIn("-1.2E-4", q.sources[3])
        code = "out1 := data[Idx].val + 1;"
        self.assertRaises(ValueError, downgrade.lower, mixed(code), "LD")
        self.assertIn("data[Idx].val", downgrade.lower(mixed(code), "LD", {"idx"})[1])
        for bad in ("x >= = y", "x NOT y", "NOT", "x[Idx+1]", "arr[0,1]", "f(x)", "x := y", "x AND"):
            self.assertFalse(downgrade._expression(bad, {"idx"}))

    def test_sfc_pair_roundtrip(self):
        for version in ("7.7.4.0", "7.7.5.0"):
            _, p = new_project.plan(
                dict(
                    version=version,
                    charts=[
                        dict(
                            name="Line",
                            steps=[
                                dict(name=n, condition=f"X{i}")
                                for i, n in enumerate(("Entry", "Midway", "CloseGate", "Leaving"))
                            ],
                        )
                    ],
                )
            )
            original = edges(p, "Line")
            move = dict(op="move_pair", id=7, after_step=4)
            info, q = sfc_edit.plan(p, {}, "Line", [move])
            self.assertEqual(info["linked_transitions"], 4)
            self.assertIn((("Entry",), "X1", ("CloseGate",)), edges(q, "Line"))
            self.assertIn((("CloseGate",), "X0", ("Midway",)), edges(q, "Line"))
            _, restored = sfc_edit.plan(q, {}, "Line", [move | dict(after_step=6)])
            self.assertEqual(edges(restored, "Line"), original)
            for dest in (True, 6, 7, 8, 12):
                self.assertRaises(
                    ValueError, sfc_edit.plan, p, {}, "Line", [move | dict(after_step=dest)]
                )

    def test_fp0r_receive_buffers(self):
        _, created = new_project.plan(
            dict(model="FP0R16", serial=dict(TOOL=dict(buffer_start=600, buffer_words=32)))
        )
        self.assertEqual(created.config.serial_receive_buffers()["TOOL"]["last"], 631)
        for model in fp0r.MODELS:
            p = new_project.blank(model=model)
            cfg = p.config
            first = cfg.serial_changes("TOOL", buffer_start=50, buffer_words=16)
            second = cfg.serial_changes("COM1", buffer_start=66, buffer_words=32)
            updates = {f"system:{k}": v for k, v in (first | second).items()}
            q = Project(p.render({}, settings=updates))
            cfg.verify(q.config, updates)
            self.assertTrue(q.config.serial_receive_buffers()["TOOL"]["editable"])
            self.assertFalse(q.config.serial_ports(True)["receive_buffers"]["COM1"]["editable"])
            self.assertEqual(q.config.serial_receive_buffers()["COM1"]["last"], 97)
            self.assertRaisesRegex(ValueError, "重叠", q.render, {}, settings={"system:339": "65"})
            self.assertRaisesRegex(
                ValueError, "超出", q.render, {}, settings={"system:339": str(fp0r.DT_LIMITS[model])}
            )
            for opts in [
                dict(buffer_start=0),
                dict(buffer_start=True, buffer_words=10),
                dict(buffer_start=0, buffer_words=2049),
            ]:
                self.assertRaises(ValueError, cfg.serial_changes, "TOOL", **opts)

    def test_all_32k_serial_buffers_and_ethernet_conflict(self):
        for model, n in (("ET", 4), ("T", 4), ("FP0H_ET", 3), ("FP0H_T", 3)):
            ports = {f"COM{i}": dict(buffer_start=1000 + 100 * i, buffer_words=100) for i in range(n)}
            spec = dict(model=model, serial=ports)
            _, p = new_project.plan(spec)
            table = Project(p.binary).config.serial_ports()["receive_buffers"]
            self.assertEqual(set(table), set(ports))
            for i in range(n):
                self.assertEqual(table[f"COM{i}"]["last"], 1099 + 100 * i)
            if model.endswith("ET"):
                conn = dict(
                    enabled="#1",
                    mode="#2",
                    source_port="12109",
                    buffer_capacity="25",
                    buffer_start="999",
                )
                self.assertRaisesRegex(
                    ValueError, "重叠", new_project.plan, spec | dict(ethernet=dict(user1=conn))
                )
                _, q = new_project.plan(
                    spec | dict(ethernet=dict(user1=conn | dict(buffer_start="975")))
                )
                self.assertRaisesRegex(ValueError, "重叠", q.render, {}, settings={"system:598": "999"})
                self.assertRaisesRegex(ValueError, "重叠", q.render, {}, settings={"system:3776": "976"})
