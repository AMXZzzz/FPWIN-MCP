"""All hardware responses here are either queued or generated in memory."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from fpwin_mcp import mewtocol as m
from fpwin_mcp.bench_mode import ModeControl
from fpwin_mcp.fpx_project import _prepare
from fpwin_mcp.ladder_watch import describe, ladder, variables
from tests.test_mewtocol_usb import CPU, STATUS, Wire, adapter

PROG = m._frame("EE", "$RT2016328000600000")
OFF = m._frame("EE", "$RC0")
ON = m._frame("EE", "$RC1")
OK = m._frame("EE", "$RM")


class Modes(unittest.TestCase):
    def setUp(self):
        self.usb = self.enterContext(patch("serial.tools.list_ports.comports", return_value=[adapter()]))
        self.channel = self.enterContext(patch("serial.Serial"))
        self.line = Wire()
        self.channel.return_value.__enter__.return_value = self.line
        self.enterContext(patch("fpwin_mcp.bench_mode.time.sleep"))
        self.target = m.parse_target([*CPU, "--mode-control", "--contacts", "R0", "X1"])
        self.control = ModeControl(m.Monitor(self.target))

    def run_plan(self, replies):
        self.line.responses = [PROG, PROG, OFF, *replies]
        plan = self.control.preview("RUN", 400, ["R0"])
        self.assertEqual(self.line.requests, [b"#RT"])
        self.assertEqual(self.line.responses[0], PROG)
        result = self.control.apply(plan["plan_id"], True)
        with self.assertRaises(ValueError):
            self.control.apply(plan["plan_id"], True)
        self.assertEqual(self.line.requests.count(b"#RMR"), 1)
        self.assertEqual(self.line.requests.count(b"#RMP"), 1)
        self.assertEqual(self.channel.call_count, 2)
        return result

    def test_full_cycle(self):
        result = self.run_plan([OK, STATUS, ON, ON, OK, PROG, OFF])
        self.assertTrue(result["verified"])
        self.assertTrue(result["stop_verified"])
        self.assertEqual(result["samples"], [{"R0": True}] * 2)
        self.assertEqual(result["after_values"], {"R0": False})
        self.assertEqual(
            self.line.requests,
            [
                b"#RT",
                b"#RT",
                b"#RCSR0000",
                b"#RMR",
                b"#RT",
                b"#RCSR0000",
                b"#RCSR0000",
                b"#RMP",
                b"#RT",
                b"#RCSR0000",
            ],
        )

    def test_missing_ack(self):
        result = self.run_plan([b"", STATUS, OK, PROG, OFF])
        self.assertTrue(result["stop_verified"])
        self.assertFalse(result["verified"])
        self.assertFalse(result["samples"])

    def test_timeout_contact(self):
        result = self.run_plan([OK, STATUS, b"", OK, PROG, OFF])
        self.assertTrue(result["stop_verified"])
        self.assertFalse(result["verified"])
        self.assertIn("sampling_error", result)

    def test_rejected_stop(self):
        result = self.run_plan([OK, STATUS, ON, ON, m._frame("EE", "!63"), STATUS])
        self.assertFalse(result["stop_verified"])
        self.assertIn("PROG", result["warning"])

    def test_no_ack_for_stop(self):
        result = self.run_plan([OK, STATUS, ON, ON, b"", PROG, OFF])
        self.assertTrue(result["stop_verified"])
        self.assertFalse(result["verified"])

    def test_plan_binding(self):
        self.line.responses = [PROG]
        token = self.control.preview("RUN")["plan_id"]
        self.usb.return_value = [adapter(location="elsewhere")]
        with self.assertRaisesRegex(ValueError, "USB"):
            self.control.apply(token, True)
        self.assertEqual(self.line.requests, [b"#RT"])

    def test_cpu_changed(self):
        self.line.responses = [PROG, STATUS]
        token = self.control.preview("RUN")["plan_id"]
        with self.assertRaisesRegex(ValueError, "CPU"):
            self.control.apply(token, True)
        self.assertEqual(self.line.requests, [b"#RT"] * 2)

    def test_blocked_targets(self):
        for kwargs in (
            dict(station=1),
            dict(axis_family="FP0R"),
            dict(cpu=False, read_dt=(0, 0)),
            dict(usb_test_dt=1),
        ):
            with self.assertRaises(ValueError):
                replace(self.target, **kwargs)
        for code in [
            "2016320000600000",
            "2016328200600000",
            "2016328000610000",
            "2016328000000100",
            "2116328000000000",
            "2016128000000000",
            "2016328100000000",
        ]:
            self.line.responses = [m._frame("EE", "$RT" + code)]
            with self.assertRaises(ValueError):
                self.control.preview("RUN")
        self.assertEqual(set(self.line.requests), {b"#RT"})

    def test_limits_and_confirmation(self):
        for dwell, points in [(99, []), (3001, []), (True, []), (300, ["Y0"]), (300, ["R0", "R00"])]:
            with self.assertRaises(ValueError):
                self.control.preview("RUN", dwell, points)
        self.assertFalse(self.line.requests)
        self.line.responses = [PROG, PROG]
        token = self.control.preview("RUN")["plan_id"]
        with self.assertRaises(ValueError):
            self.control.apply(token, False)
        with self.assertRaises(ValueError):
            self.control.apply(token, True)
        token = self.control.preview("RUN")["plan_id"]
        with (
            patch("fpwin_mcp.bench_mode.time.monotonic", return_value=float("inf")),
            self.assertRaises(ValueError),
        ):
            self.control.apply(token, True)
        self.assertEqual(self.line.requests, [b"#RT"] * 2)


class Views(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.target = m.parse_target(
            "--simulate --read-dt 10:17 --cpu --contacts R0 X1 --mode-control --watch".split()
        )
        self.m = m.Monitor(self.target)
        self.m.peer.contacts["R0000"] = True
        spec = dict(
            programs=[
                dict(name="Test", networks=[dict(stages=["R0", "/X1"], outputs=[dict(coil="R5")])])
            ]
        )
        self.w = describe(_prepare(spec)[1].networks[0][0], "Test", 1, "0" * 64)

    def test_overlay(self):
        result = ladder(self.m, self.w)
        self.assertEqual(result["not_sampled"], ["R5"])
        cells = result["samples"][0]["cells"]
        self.assertEqual([x["contact_closed"] for x in cells], [True, True, None])
        self.assertIsNone(cells[-1]["value"])
        self.assertFalse(result["program_match_verified"])
        self.w["cells"][0][3] = "X1"
        with self.assertRaises(ValueError):
            ladder(self.m, self.w)

    def test_no_points(self):
        with self.assertRaises(ValueError):
            ladder(m.Monitor(replace(self.target, contacts=("Y1",))), self.w)

    def test_parallel_logic_and_unauthorized_branch(self):
        net = dict(stages=["R0", [["X1"], ["X2"]]], outputs=[dict(coil="R5")])
        pb = _prepare(dict(programs=[dict(name="P", networks=[net])]))[1]
        w = describe(pb.networks[0][0], "#1", 1, "0" * 64)

        def condition():
            data = ladder(self.m, w)
            self.assertTrue(data["condition_overlay"])
            return data["samples"][0]["cells"][-1]["sample_condition"]

        self.assertIsNone(condition())
        self.m.peer.contacts["X0001"] = True
        self.assertIs(condition(), True)
        self.m.peer.contacts["R0000"] = False
        self.assertIs(condition(), False)

    def test_typed_values(self):
        self.m.peer.words.update({10: 65535, 11: 65535, 13: 0x3F80, 15: 0x7F80})
        data = variables(
            self.m,
            dict(
                正=["DT10", "UINT"],
                负=["DT10", "DINT"],
                单字=["DT11", "INT"],
                标志=["R0", "BOOL"],
                极限=["DT10", "UDINT"],
                比例=["DT12", "REAL"],
                异常=["DT14", "REAL"],
            ),
        )
        self.assertEqual(
            data["samples"][0]["variables"],
            dict(正=65535, 负=-1, 单字=-1, 标志=True, 极限=4294967295, 比例=1.0, 异常=None),
        )

    def test_boundary_before_io(self):
        with patch.object(self.m, "_exchange", side_effect=AssertionError):
            for field in (
                ["DT17", "DINT"],
                ["DT9", "INT"],
                ["DT10", "BOOL"],
                ["R2", "BOOL"],
                ["X1", "REAL"],
            ):
                with self.assertRaises(ValueError):
                    variables(self.m, dict(a=field))

    async def test_opt_in_and_simulation(self):
        default = m.create_server(replace(self.target, mode_control=False, watch=False))
        srv = m.create_server(self.target)

        def names(tools):
            return {t.name for t in tools}

        self.assertEqual(
            names(await srv.list_tools()) - names(await default.list_tools()),
            {
                "preview_mewtocol_mode",
                "apply_mewtocol_mode",
                "monitor_mewtocol_variables",
                "monitor_mewtocol_ladder",
            },
        )
        for action in ["PROG", "PROG", "RUN"]:
            plan = (await srv.call_tool("preview_mewtocol_mode", dict(action=action, dwell_ms=100)))[1]
            result = (
                await srv.call_tool("apply_mewtocol_mode", dict(plan_id=plan["plan_id"], confirmed=True))
            )[1]
            self.assertTrue(result["verified"])
            self.assertEqual(result["after"]["mode"], "PROG")
        values = (await srv.call_tool("monitor_mewtocol_ladder", dict(watch=self.w)))[1]
        self.assertFalse(values["samples"][0]["cells"][0]["contact_closed"])
