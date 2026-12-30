"""Offline control transfer tests. Synthetic programs only."""

import unittest

from examples.verify_gr7_process import subroutine_sample
from fpwin_mcp.fpx_batch import apply_edits
from fpwin_mcp.fpx_calls import validate_project
from fpwin_mcp.fpx_program import inspect_body
from fpwin_mcp.fpx_project import _prepare, export_spec
from fpwin_mcp.fpx_trace import blockers, coverage, requirements, trace_project
from fpwin_mcp.gr7_simulator import Controller


class CallsTests(unittest.TestCase):
    def setUp(self):
        self.spec = subroutine_sample()
        self.rows = self.spec["programs"][0]["networks"]
        self.args = dict(
            bit_values={"X0": True, "X1": True, "R1": False}, dt_values={"DT310": 0, "DT11": 0}
        )
        self.plan, self.native, _ = _prepare(self.spec)

    def test_round_trip(self):
        self.assertEqual(
            self.plan["branches"], dict(calls=1, subroutines=1, labels=1, loops=1, max_call_depth=1)
        )
        expected = {
            1: "b800 f8f6 fa05",
            3: "f8fa",
            4: "ff05",
            6: "fe07",
            8: "fff7 a950 f8f7 fa07 fa36 fb01",
            10: "f8fd",
        }
        for number, text in expected.items():
            self.assertEqual(self.native.select("#1", number).words, bytes.fromhex(text))
        self.assertTrue(export_spec(self.native)["matching_except_timestamps"])
        pb = inspect_body(networks=self.rows, view="layouts")
        other = inspect_body(layouts=[r["layout"] for r in pb["items"]])
        self.assertEqual(other["code_sha256"], pb["code_sha256"])
        self.assertEqual(other["drawing_sha256"], pb["drawing_sha256"])
        self.assertEqual(trace_project(self.native, **self.args)["final_dt"]["DT11"], 3)
        changed, _ = apply_edits(
            self.native,
            [dict(operation="control_map", mapping=[dict(family="subroutine", before=5, after=1)])],
        )
        self.assertEqual(validate_project(changed), self.plan["branches"])
        self.assertEqual(trace_project(changed, **self.args)["final_dt"]["DT11"], 3)

    def test_linked_loop_preserves_counter_and_operands(self):
        edit = dict(operation="control_map", mapping=[dict(family="loop", before=7, after=255)])
        n, log = apply_edits(self.native, [edit])
        self.assertEqual(log["changed_sections"], [3, 40])
        self.assertEqual(n.select("#1", 6).words.hex(), "feff")
        self.assertEqual(n.select("#1", 8).words.hex(), "fff7a950f8f7fafffa36fb01")
        self.assertEqual(trace_project(n, **self.args)["final_dt"], dict(DT310=0, DT11=3))
        self.native.special_comments[0x0218, 7] = (0, ["A", "", ""])
        self.assertRaises(ValueError, apply_edits, self.native, [edit])

    def test_conditional_call_loop_and_hold(self):
        result = trace_project(self.native, **self.args, scans=[{}, dict(X0=False, X1=False)])
        self.assertEqual([r["after"] for r in result["items"] if r["mnemonic"] == "LOOP"], [2, 1, 0])
        self.assertEqual([r["jump"] for r in result["items"] if r["mnemonic"] == "CALL"], [True, False])
        self.assertEqual(result["final_dt"], dict(DT310=0, DT11=3))
        self.assertTrue(result["final_bits"]["R2"])
        req = {r["address"]: r for r in requirements(self.native)["items"]}
        self.assertTrue(req["R1"]["initial"])
        self.assertEqual((req["DT310"]["writes"], req["DT310"]["reads"]), (2, 1))
        self.assertEqual(self.args["dt_values"]["DT11"], 0)
        self.assertEqual(trace_project(self.native, **self.args, limit=1)["final_dt"]["DT11"], 3)

    def test_forward_loop_and_limits(self):
        loop = dict(stages=["X0"], loop=1, counter="DT0")
        rows = [loop, dict(contacts=["R1"], coil="R3"), dict(label=1)]
        for initial, after, coil in [(0, 0, True), (1, 0, True), (2, 1, False)]:
            result = inspect_body(
                networks=rows,
                view="trace",
                bit_values=dict(R1=True, R3=False, X0=True),
                dt_values={"DT0": initial},
            )
            self.assertEqual(result["final_dt"], {"DT0": after})
            self.assertEqual(result["final_bits"]["R3"], coil)
        for counter in (-1, 32767):
            with self.assertRaises(ValueError):
                inspect_body(
                    networks=list(reversed(rows)),
                    view="trace",
                    bit_values=dict(R1=True, X0=True),
                    dt_values={"DT0": counter},
                )

    def test_isolated_subroutine_keeps_positions_and_ignores_call_enable(self):
        self.assertEqual(
            coverage(self.native)["items"][0]["subroutines"],
            [dict(pb=1, subroutine=5, start=4, end=10, calls=[], loops=[7])],
        )
        req = requirements(self.native, programs=["#1"], subroutine=5)
        self.assertNotIn("X0", {r["address"] for r in req["items"]})
        self.assertRaises(ValueError, requirements, self.native, subroutine=4)
        sim = Controller()
        loaded = sim.call(
            None,
            "load",
            spec=self.spec,
            bit_values={"X1": True},
            dt_values={"DT11": 0},
            programs=["#1"],
            subroutine=5,
        )
        first = sim.call(None, "step", state_sha256=loaded["state_sha256"])
        self.assertTrue(first["isolated"] and first["items"][-1]["isolated_return"])
        self.assertEqual((first["items"][0]["network"], first["items"][-1]["network"]), (4, 10))
        self.assertNotIn("R2", first["final_bits"])
        self.assertEqual(sim.call(None, "readback")["image"]["subroutine"], 5)
        second = sim.call(None, "step", state_sha256=first["state_sha256"])
        self.assertEqual(second["final_dt"]["DT11"], 6)

    def test_static_issues_paged(self):
        self.rows[1] = dict(stages=["R9000"], outputs=[dict(coil="R1")])
        self.rows[0] = dict(stages=["R901F"], call=5)
        native = _prepare(self.spec)[1]
        x = blockers(native, limit=1)
        y = blockers(native, offset=x["next_offset"], limit=1)
        self.assertEqual((x["total"], y["next_offset"]), (2, None))
        self.assertEqual(x["by_category"], {"operand": 2})
        self.assertEqual([v["items"][0]["network"] for v in (x, y)], [1, 2])
        self.assertFalse(blockers(self.native)["items"])

    def test_virtual_relays_snapshot_and_breakpoint(self):
        rows = [
            dict(stages=[bit], outputs=[dict(coil=f"R{i}")])
            for i, bit in enumerate(["R9010", "R9011", "R9012", "R9013", "R9014", "R901C", "/R901C"])
        ]
        spec = dict(programs=[dict(name="Pulse", networks=rows)])
        native = _prepare(spec)[1]
        report = requirements(native)
        self.assertEqual(report["clock_periods_ms"], {"R901C": 1000})
        self.assertTrue(report["requires_elapsed_ms"])
        self.assertRaises(ValueError, trace_project, native, {})
        self.assertRaises(ValueError, trace_project, native, dict(R9011=True), elapsed_ms=[0])
        self.assertRaises(
            ValueError,
            trace_project,
            native,
            {},
            elapsed_ms=[0],
            scan_state=dict(cycles=True, elapsed_ms=0),
        )
        ctl = Controller()
        state = ctl.call(None, "load", spec=spec, bit_values={})
        out = ctl.call(
            None,
            "run",
            scans=[{}, {}, {}],
            elapsed_ms=[0, 500, 500],
            state_sha256=state["state_sha256"],
            points=["R3", "R4", "R901C"],
            stop_when={"R901C": False},
        )
        self.assertEqual(out["scan_state"], {"cycles": 2, "elapsed_ms": 500})
        self.assertEqual(out["items"][0]["values"], dict(R3=True, R4=False, R901C=True))
        self.assertEqual(
            out["final_bits"], dict(R0=True, R1=False, R2=False, R3=False, R4=True, R5=False, R6=True)
        )
        self.assertEqual(ctl.call(None, "trace")["system_relays"], out["system_relays"])
        other = Controller()
        v = other.call(None, "load", spec=spec, **ctl.call(None, "readback")["image"])
        final = other.call(None, "step", state_sha256=v["state_sha256"], elapsed_ms=[500])
        self.assertEqual(final["scan_state"], dict(cycles=3, elapsed_ms=1000))
        self.assertEqual(
            final["final_bits"], dict(R0=True, R1=False, R2=True, R3=False, R4=True, R5=True, R6=False)
        )

    def test_five_calls_then_resume(self):
        rows = [dict(stages=["X0"], call=0), dict(end_main=True)]
        for n in range(5):
            rows += [
                dict(sub=n),
                dict(stages=["X0"], call=n + 1) if n < 4 else dict(contacts=["R1"], coil="R2"),
                {"return": True},
            ]
        run = inspect_body(networks=rows, view="trace", bit_values=dict(X0=True, R1=True))
        self.assertTrue(run["final_bits"]["R2"])
        self.assertEqual(max(e.get("call_depth", 0) for e in run["items"]), 5)
        for dst in (0, 5):
            bad = rows[:-2] + [
                dict(stages=["X0"], call=dst),
                {"return": True},
                dict(sub=5),
                {"return": True},
            ]
            self.assertRaises(
                ValueError, inspect_body, networks=bad, view="trace", bit_values=dict(X0=True)
            )

    def test_reject_incomplete_and_cross_region_branches(self):
        for i, invalid in [
            (0, dict(stages=["X0"], call=1)),
            (2, {}),
            (3, dict(sub=4)),
            (5, dict(label=1)),
            (7, dict(stages=["X0"], loop=7, counter="I0DT10")),
            (9, {}),
            (9, dict(end_main=True)),
            (6, dict(stages=["X1"], call=5)),
            (1, dict(stages=["X1"], loop=7, counter="DT310")),
        ]:
            spec = subroutine_sample()
            spec["programs"][0]["networks"][i] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _prepare(spec)
        self.assertRaises(
            ValueError,
            apply_edits,
            self.native,
            [dict(operation="splice", name="#1", number=1, remove_count=1, networks=[{}])],
        )

    def test_controller_no_partial_effect_on_error(self):
        self.rows[4] = {}
        sim = Controller()
        load = sim.call(
            None,
            "load",
            spec=self.spec,
            bit_values=self.args["bit_values"],
            dt_values={"DT11": 1, "DT310": -1},
        )
        with self.assertRaises(ValueError):
            sim.call(None, "step", state_sha256=load["state_sha256"])
        snap = sim.call(None, "readback")
        self.assertEqual(snap["image"]["dt_values"], {"DT11": 1, "DT310": -1})
        self.assertEqual(snap["state_sha256"], load["state_sha256"])
