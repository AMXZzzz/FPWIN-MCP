"""FP0R offline control words, ST extraction and single-axis estimates."""

import unittest
from itertools import product
from types import SimpleNamespace

from fpwin_mcp import axis_control as axis
from fpwin_mcp import fp0r, new_project
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace


class AxisCodeTests(unittest.TestCase):
    def test_f171_jog_positioning_requires_explicit_variant(self):
        for typ, out, calc in product((0, 1), axis.OUTPUTS, (True, False)):
            encoded = axis.encode("F171", "relative", out, typ, calc, variant="jog_positioning")
            self.assertEqual(encoded, axis.decode_jog_positioning(encoded["code"]))
            self.assertEqual(encoded["digits"][2]["meaning"], "jog_positioning")
            self.assertTrue(encoded["code"].startswith(f"16#101{typ}"))
            self.assertIsNone(encoded["pro7_low_digits"])
            with self.assertRaises(ValueError):
                axis.decode("F171", encoded["code"])
        for code in ("16#000", "H10000000", "H10100010", "H10100004", "H10111000", "H10120000"):
            with self.assertRaises(ValueError):
                axis.decode_jog_positioning(code)
        with self.assertRaises(ValueError):
            axis.encode("F172", "forward", variant="jog_positioning")

    def test_same_digits_have_different_meanings(self):
        for code in ("16#10000010", "DWORD#16#1000_0010", "H10000010", "0X10000010", 0x10000010):
            self.assertEqual(axis.decode("F171", code)["mode"], "absolute")
            jog = axis.decode("F172", code, channel=2)
            self.assertEqual(jog["mode"], "reverse")
            self.assertEqual(jog["reverse_pulse"], "Y5")
            self.assertIsNone(jog["forward_sign"])
            self.assertEqual(
                jog["digits"][6],
                dict(index=1, bits=[4, 7], value=1, field="direction", meaning="reverse"),
            )
        self.assertEqual(axis.decode("F172", "16#010", motion_type=1)["code"], "16#10010010")
        self.assertEqual(axis.decode("F172", "16#010", motion_type=1)["mode"], "absolute")

    def test_round_trip_all_supported_codes(self):
        for inst, typ, calc, output in product(("F171", "F172"), (0, 1), (True, False), axis.OUTPUTS):
            modes = ("forward", "reverse") if (inst, typ) == ("F172", 0) else ("relative", "absolute")
            for mode, irq in product(modes, (False, True) if inst == "F171" else (False,)):
                info = axis.encode(inst, mode, output, typ, calc, irq)
                self.assertEqual(
                    (info["mode"], info["output"], info["calculation_only"], info["interrupt"]),
                    (mode, output, calc, irq),
                )
                self.assertEqual(axis.decode(inst, info["code"]), info)
                if irq:
                    self.assertIsNone(info["pro7_low_digits"])
                else:
                    short = axis.decode(inst, info["pro7_low_digits"], motion_type=typ)
                    self.assertEqual(short["value"], info["value"])

    def test_pulse_and_direction_polarities(self):
        for output in ("forward_off", "forward_on"):
            jog = axis.encode("F172", "reverse", output=output, channel=3)
            self.assertEqual(jog["forward_pulse"], "Y6")
            self.assertEqual(jog["reverse_pulse"], "Y6")
            self.assertEqual(jog["mapping"]["ccw_or_sign"], "Y7")
            self.assertEqual(jog["forward_sign"], output == "forward_on")
            self.assertEqual(jog["reverse_sign"], output == "forward_off")

    def test_invalid_codes_and_type_conflicts(self):
        for code in (
            -1,
            True,
            2**32,
            0.1,
            0x10,
            "10000010",
            "16#100000100",
            "H10000003",
            "H10000020",
            "H10000200",
            "H10001000",
            "H10020000",
            "H10100000",
        ):
            with self.subTest(code=code), self.assertRaises(ValueError):
                axis.decode("F172", code)
        for kw in (dict(motion_type=1), dict(channel=4), dict(channel=True), dict(motion_type=False)):
            with self.assertRaises(ValueError):
                axis.decode("F171", "H10000000", **kw)
        with self.assertRaises(ValueError):
            axis.encode("F172", "forward", motion_type=1)
        with self.assertRaises(ValueError):
            axis.encode("F172", "reverse", interrupt=True)

    def test_actual_template_fields(self):
        project = new_project.blank(model=fp0r.C32)
        rows = axis.configuration(project, None)["channels"]
        self.assertEqual([r["project_field"] for r in rows], [f"system:{454 + i}" for i in range(4)])
        self.assertEqual(rows[3]["busy"], "R9123")
        self.assertEqual(rows[2]["elapsed_words"], ["DT90420", "DT90421"])
        self.assertEqual(rows[0]["target_words"], ["DT90402", "DT90403"])
        with self.assertRaises(ValueError):
            axis.configuration(new_project.blank(), None)


class AxisLogicTests(unittest.TestCase):
    @staticmethod
    def project(src, language="ST"):
        variables = [
            dict(name="jog", type="F172_PulseOutput_Jog_Type0_DUT_1"),
            dict(name="move", type="F171_PulseOutput_Trapezoidal_Type1_DUT"),
        ]
        obj = dict(name="Demo", language=language, variables=variables)
        return SimpleNamespace(entries={1: obj}, sources={1: src}, plc="FP0R")

    def test_comments_strings_dynamic_channels_and_errors(self):
        p = self.project("""(* F172_PulseOutput_Jog(jog,3); *)
s := 'F171_PulseOutput_Trapezoidal(move,2)';
other.dwControlCode := 16#10000010;
Jog.dwControlCode := 16#010;
move.dwControlCode := 16#10000010;
move.diTargetValue := sys_diPulseChannel1ElapsedValue + 50;
E_F172_PulseOutput_Jog(n_iPulseOutputChannel:=2,s_dutDataTable:=jog);
F171_PulseOutput_Trapezoidal(move, MIN(a[1,2], channel));
F172_PulseOutput_Jog(move, 4);""")
        part = axis.analyze(p, "demo", 0, 2)
        self.assertEqual(part["total"], 7)
        self.assertEqual(part["next_offset"], 2)
        first, second = part["items"]
        self.assertEqual((first["line"], first["mode"]), (4, "reverse"))
        self.assertIn("issue", second)
        target, ref, jog, move, bad = axis.analyze(p, "", 2, 10)["items"]
        self.assertEqual(target["field"], "diTargetValue")
        self.assertEqual(ref["channel"], 1)
        self.assertEqual(jog["channel"], 2)
        self.assertIsNone(move["channel"])
        self.assertEqual(move["channel_expression"], "MIN(a[1,2], channel)")
        self.assertFalse(bad["dut_matches"])
        self.assertIn("issue", bad)
        with self.assertRaises(ValueError):
            axis.analyze(p, "missing", 0, 10)

    def test_embedded_st_and_graphic_call(self):
        def network(kind, body):
            return f"NET_WORK\nNETWORK_TYPE := NWTYPE{kind};\nNETWORK_BODY\n{body}\nEND_NETWORK_BODY\nEND_NET_WORK\n"

        p = self.project(
            network("ST", "global.axis.diTargetSpeed := speed;")
            + network("LD", "B(B_F,@F171_PulseOutput_Trapezoidal-1!,x)")
            + network("ST", "F172_PulseOutput_Jog(global.axis,3);"),
            "LD",
        )
        rows = axis.analyze(p, "", 0, 10)["items"]
        self.assertEqual(
            [(r["network"], r["event"]) for r in rows],
            [(1, "assignment"), (2, "graphic_call"), (3, "call")],
        )
        self.assertNotIn("mode", rows[0])


class MotionTests(unittest.TestCase):
    def test_absolute_and_short_move(self):
        r = axis.simulate(
            "F171", "H10000010", [0, 100, 200, 300], 1000, 3000, 100, 100, target_value=-700
        )
        self.assertEqual([s["position"] for s in r["samples"]], [0, -200, -500, -700])
        self.assertEqual(r["planned_end_ms"], 300)
        self.assertEqual(r["ramp_reference_hz"], 3000)
        short = axis.simulate(
            "F171", "H10000000", [0, 50, 100], 1000, 3000, 100, 100, start_position=5, target_value=150
        )
        self.assertEqual(short["peak_hz"], 2000)
        self.assertEqual(short["planned_end_ms"], 100)
        self.assertEqual(short["planned_end_position"], 155)

    def test_reverse_jog_and_stop_during_ramp(self):
        args = ("F172", "H10000010", [0, 50, 100, 200, 300], 1000, 2000, 4900, 4900)
        self.assertIsNone(axis.simulate(*args)["planned_end_ms"])
        jog = axis.simulate(*args, stop_ms=200)
        self.assertEqual(jog["planned_end_position"], -500)
        self.assertEqual(jog["planned_end_ms"], 300)
        self.assertEqual(jog["ramp_reference_hz"], 50000)
        self.assertFalse(jog["samples"][-1]["emitting"])
        brief = axis.simulate(*args, stop_ms=50)
        self.assertEqual(brief["planned_end_position"], -125)
        self.assertEqual(brief["planned_end_ms"], 100)

    def test_calculate_only_type1_and_zero_distance(self):
        for inst in ("F171", "F172"):
            r = axis.simulate(
                inst,
                "H10010110",
                [0, 100, 300],
                1000,
                2000,
                4900,
                4900,
                start_position=100,
                target_value=600,
            )
            self.assertEqual(r["ramp_reference_hz"], 50000)
            self.assertEqual(r["planned_end_ms"], 300)
            self.assertTrue(all(s["position"] == 100 and not s["emitting"] for s in r["samples"]))
            self.assertEqual(r["samples"][-1]["planned_position"], 600)
        zero = axis.simulate("F171", "H10000000", [0], 50000, 50000, 1, 1, target_value=0)
        self.assertEqual(zero["planned_end_ms"], 0)
        self.assertEqual(zero["samples"][0]["phase"], "done")

    def test_limits(self):
        params = dict(
            instruction="F172",
            control_code="H10000000",
            times_ms=[0, 500],
            initial_hz=1000,
            target_hz=2000,
            acceleration_ms=10,
            deceleration_ms=10,
        )
        for override in (
            dict(times_ms=[-1]),
            dict(times_ms=[0, 0]),
            dict(times_ms=list(range(257))),
            dict(initial_hz=45, target_hz=10001),
            dict(target_hz=50001),
            dict(acceleration_ms=0),
            dict(target_value=0),
            dict(instruction="F171"),
            dict(start_position=2147483647),
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                axis.simulate(**(params | override))


class AxisMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_tools_available_read_only(self):
        app = create_server(Workspace(["."], read_only=True))
        tools = {tool.name: tool.annotations for tool in await app.list_tools()}
        for name in (
            "decode_motion_control",
            "encode_motion_control",
            "analyze_axis_logic",
            "inspect_axis_configuration",
            "simulate_axis_motion",
        ):
            self.assertTrue(tools[name].readOnlyHint)
        _, enc = await app.call_tool("encode_motion_control", dict(instruction="F172", mode="reverse"))
        self.assertEqual(enc["code"], "16#10000010")
        _, info = await app.call_tool("inspect_axis_configuration", {})
        self.assertEqual(info["source"], "reference")
        self.assertEqual(len(info["channels"]), 4)
