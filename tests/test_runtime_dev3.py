"""Offline GR7 tests with no hardware, native backend or installed IDE."""

import struct
import unittest
from copy import deepcopy
from unittest.mock import patch

from examples.verify_v021_runtime import inputs, sample
from fpwin_mcp.fpx import CELL, Native
from fpwin_mcp.fpx_batch import apply_edits, inspect_batch
from fpwin_mcp.fpx_defaults import MODELS, defaults
from fpwin_mcp.fpx_instructions import EXTENDED, decode, instruction_cells, matches
from fpwin_mcp.fpx_program import _compile, inspect_body
from fpwin_mcp.fpx_project import Block, _address_table, _assemble, _prepare
from fpwin_mcp.fpx_trace import requirements, trace_project
from fpwin_mcp.gr7_simulator import Controller
from tests.test_gr7_21 import control


def master():
    def normal(x, r):
        return _compile(dict(stages=[x], outputs=[dict(coil=r)]))

    words, grid, marker = normal("X0", "R9")
    mc = (
        words[:2] + bytes.fromhex("f8f0 fa02"),
        grid[:-20] + CELL.pack(*instruction_cells(10, [(2, 0, 19, 0)], 1)[0][0]),
        marker,
    )
    b = Block.new(dict(name="Main"))
    b.records = [mc, normal("X1", "R0"), control(2, 20, "f8f1 fa02"), normal("X1", "R1")]
    profile = MODELS["FP0R16"]
    return Native(_assemble(profile, [b], defaults(profile), _address_table({})), None)


def calculate(no, *operands, dt=None):
    return inspect_body(
        networks=[dict(stages=["X0"], outputs=[dict(function=f"F{no}", operands=[*operands])])],
        view="trace",
        bit_values=dict(X0=True),
        dt_values=dt or {},
    )["items"][-1]


class Runtime(unittest.TestCase):
    def test_nonexecuting_drawing_keeps_program_and_flags(self):
        active = Block.new(dict(name="Main", networks=[dict(contacts=["R1"], coil="R2")]))
        b = Block.new(dict(name="Other", enabled=False, networks=[dict(contacts=["R1"], coil="R2")]))
        b.records[0] = (b"", b.records[0][1], 0x201)
        profile = MODELS["FP0R16"]
        n = Native(_assemble(profile, [active, b], defaults(profile), _address_table({})), None)
        ed = dict(
            operation="redraw_retained",
            name="Other",
            number=1,
            stages=["X0", [["R1"], ["R2"]]],
            outputs=[dict(coil="Y1")],
        )
        addr = dict(operation="drawing_device", name="Other", number=1, row=1, column=1, address="X4")
        after, log = apply_edits(n, [ed, addr, addr | dict(column=10, address="Y3")])
        self.assertEqual(log["changed_sections"], [40])
        self.assertFalse(after.programs[1]["enabled"])
        self.assertEqual(after.select("Other", 1).words, b"")
        self.assertEqual(
            [v.get("operand") for v in after.network("Other", 1, False)[1]], ["X4", "R1", "Y3", "R2"]
        )
        self.assertRaises(ValueError, apply_edits, n, [ed | dict(name="Main")])
        self.assertRaises(ValueError, apply_edits, n, [ed, addr | dict(address="Y4")])

    def setUp(self):
        self.enterContext(
            patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError("backend called"))
        )

    def test_all_blocks(self):
        spec = sample()
        summary, native, _ = _prepare(spec)
        self.assertEqual((summary["networks"], summary["steps"]), (37, 245))
        seen = set()
        for pb, networks in zip(spec["programs"], native.networks, strict=True):
            block = inspect_body(networks=pb["networks"], include_bytes=True)
            rows = inspect_body(body=block["body"], view="layouts", limit=100)
            self.assertTrue(rows["reassembled"])
            self.assertEqual(rows["structural_networks"], 0)
            for net in networks:
                instructions = decode(net)
                self.assertTrue(matches(net, instructions))
                for op in instructions:
                    if op["mnemonic"].startswith("F"):
                        seen.add(int(op["mnemonic"][1:]))
        self.assertEqual(
            set(EXTENDED), set(range(65, 69)) | set(range(84, 89)) | {2, 3, 17, 21, 26, 32, 34, 37, 38}
        )
        self.assertTrue((set(EXTENDED) | {311, 312, 313, 326, 328, 332}) <= seen)
        watches = trace_project(native, **inputs())
        self.assertEqual(
            [x["values"]["T1"] for x in watches["items"]], [False, False, True, True, False]
        )
        self.assertEqual(watches["final_dt"]["DT7009"], 35)
        self.assertEqual(watches["duration_ms"], 2020)

    def test_boundaries(self):
        self.assertEqual(calculate(37, "DT1", dt={"DT1": -1})["after"], -2)
        self.assertRaisesRegex(ValueError, "范围", calculate, 37, "DT1", dt={"DT1": -32768})
        self.assertEqual(calculate(17, "DT1", dt={"DT1": 128})["after"], -32768)
        self.assertEqual(calculate(68, "DT1", "H0", "DT2", dt={"DT1": -1})["after"], 0)
        result = calculate(32, "DT1", "K3", "DT3", dt={"DT1": -11})
        self.assertEqual((result["after"], result["remainder"]), (-3, -2))
        self.assertRaisesRegex(
            ValueError, "除数", calculate, 32, "DT1", "DT2", "DT3", dt={"DT1": -1, "DT2": 0}
        )

    def test_real(self):
        def real(x):
            lo, hi = struct.unpack("<hh", struct.pack("<f", x))
            return dict(DT1=lo, DT2=hi, DT3=0, DT4=0)

        self.assertEqual(calculate(328, "DT1", "DT3", dt=real(-1.25))["after"], -2)
        self.assertEqual(calculate(332, "DT1", "DT3", dt=real(-1.25))["after"], -1)
        for x in (float("nan"), float("inf"), 1e-42, 0.5, -1.5):
            self.assertRaises(ValueError, calculate, 332, "DT1", "DT3", dt=real(x))
        self.assertRaisesRegex(ValueError, "除数", calculate, 313, "DT1", "DT3", "DT5", dt=real(1))
        self.assertRaisesRegex(ValueError, "溢出", calculate, 312, "DT1", "DT1", "DT5", dt=real(1e30))

    def test_timer_and_preflight(self):
        nets = sample()["programs"][2]["networks"]
        _, native, _ = _prepare(dict(programs=[dict(name="Timers", networks=nets)]))
        initial = dict(X1=True)
        self.assertTrue(requirements(native)["requires_elapsed_ms"])
        run = dict(scans=[{}, {}], bit_values=initial, elapsed_ms=[10, 10])
        first = trace_project(native, **run)
        self.assertTrue(first["final_bits"]["T0"])
        self.assertFalse(first["final_bits"]["T1"])
        follow = trace_project(native, initial, elapsed_ms=[180], timer_state=first["timer_state"])
        self.assertTrue(follow["final_bits"]["T1"])
        self.assertFalse(first["final_bits"]["T1"])
        self.assertEqual(initial, {"X1": True})
        for elapsed in (None, [], [-2], [True], [1, 3], [86400001]):
            self.assertRaises(ValueError, trace_project, native, initial, elapsed_ms=elapsed)
        for field, value in [("elapsed_ms", 50), ("target_ms", 30), ("base_ms", 100)]:
            broken = deepcopy(first["timer_state"])
            broken["T0"][field] = value
            self.assertRaises(
                ValueError, trace_project, native, initial, elapsed_ms=[10], timer_state=broken
            )
        edits = [
            dict(
                operation="parallel",
                name="Timers",
                number=1,
                stages=["X1"],
                outputs=[dict(mode="TMR", timer="T0", preset="K3")],
            )
        ]
        comp = inspect_batch(native, "0" * 64, edits, points=["R0"], **run)["comparison"]
        self.assertEqual(comp["first_difference"], 2)
        self.assertEqual(comp["value_change_cycles"], 1)
        self.assertEqual(comp["write_change_cycles"], 0)

    def test_master_control(self):
        n = master()
        edit = dict(operation="move_mce", name="Main", number=3, position=4)
        new, log = apply_edits(n, [edit])
        self.assertEqual(log["changed_sections"], [3, 40])
        for doc, expected in [(n, True), (new, False)]:
            result = trace_project(
                doc, dict(X0=False, X1=True), scans=[{}, {"X0": True}], points=["R0", "R1"]
            )
            self.assertEqual(result["items"][0]["values"], dict(R0=False, R1=expected))
            self.assertEqual(result["items"][1]["values"], dict(R0=True, R1=True))
        for change in [dict(number=2), dict(position=2), dict(position=5), dict(position=True)]:
            self.assertRaises(ValueError, apply_edits, n, [edit | change])
        restored, _ = apply_edits(new, [edit | dict(number=4, position=3)])
        self.assertEqual(restored.snapshot(), n.snapshot())

    def test_controller(self):
        ctl = Controller()
        spec = sample()
        data = inputs()
        before = ctl.call(
            None, "load", spec=spec, bit_values=data.pop("bit_values"), dt_values=data.pop("dt_values")
        )
        self.assertFalse(Controller().call(None, "status")["loaded"])
        spec.clear()
        token = before["state_sha256"]
        for stop in [{"T1": 1}, {"DT1": True}, {"X0": 1}, {"DT999": 1}, {}]:
            self.assertRaises(
                ValueError, ctl.call, None, "run", **data, state_sha256=token, stop_when=stop
            )
        self.assertEqual(ctl.call(None, "status"), before)
        result = ctl.call(
            None, "run", **data, state_sha256=token, stop_when={"T1": True, "DT7002": 29}, limit=1
        )
        self.assertEqual((result["cycles_completed"], result["elapsed_total_ms"]), (3, 200))
        self.assertTrue(result["breakpoint_hit"])
        self.assertRaises(ValueError, ctl.call, None, "reset", state_sha256=token)
        key = result["state_sha256"]
        self.assertRaises(ValueError, ctl.call, None, "step", state_sha256=key, **data)
        self.assertRaises(ValueError, ctl.call, None, "step", state_sha256=key)
        result["final_dt"].clear()
        data["scans"].clear()
        read = ctl.call(None, "readback")
        self.assertEqual(read["image"]["dt_values"]["DT7002"], 29)
        trace = ctl.call(None, "trace", offset=251, limit=1)
        self.assertEqual((trace["total"], trace["items"][0]["cycle"]), (252, 3))
        self.assertEqual(trace["state_sha256"], key)
        step = ctl.call(None, "step", elapsed_ms=[1800], state_sha256=key)
        self.assertEqual(step["start_cycle"], 4)
        self.assertTrue(step["final_bits"]["T2"])
        fresh = Controller()
        v = fresh.call(None, "load", spec=read["spec"], **read["image"])
        restored = fresh.call(None, "step", elapsed_ms=[1800], state_sha256=v["state_sha256"])
        for field in ("final_bits", "final_dt", "timer_state", "edge_memory"):
            self.assertEqual(restored[field], step[field])
        reset = ctl.call(None, "reset", state_sha256=step["state_sha256"])
        self.assertNotEqual(reset["state_sha256"], token)
        self.assertEqual(reset["cycles_completed"], 0)
        self.assertRaises(ValueError, ctl.call, None, "trace")
        self.assertFalse(ctl.call(None, "unload", state_sha256=reset["state_sha256"])["loaded"])

    def test_controller_failure_rolls_back_prior_cycles(self):
        spec = dict(
            programs=[
                dict(
                    name="Run",
                    networks=[dict(stages=["X0"], outputs=[dict(function="F37", operands=["DT1"])])],
                )
            ]
        )
        ctl = Controller()
        status = ctl.call(None, "load", spec=spec, bit_values=dict(X0=True), dt_values=dict(DT1=-32767))
        self.assertRaisesRegex(
            ValueError,
            "第 2 次",
            ctl.call,
            None,
            "run",
            scans=[{}, {}],
            state_sha256=status["state_sha256"],
        )
        self.assertEqual(ctl.call(None, "status"), status)
        self.assertEqual(ctl.call(None, "readback")["image"]["dt_values"], dict(DT1=-32767))
