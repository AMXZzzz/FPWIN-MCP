"""Deterministic FP-XH simulations. No hardware or Panasonic installation needed."""

import unittest
from copy import deepcopy

from examples.verify_gr7_motion import frames, initial, lab
from fpwin_mcp import fpx_motion as pm
from fpwin_mcp.fpx_batch import apply_edits, inspect_batch
from fpwin_mcp.fpx_program import inspect_body
from fpwin_mcp.fpx_project import _prepare, export_spec
from fpwin_mcp.fpx_trace import blockers, coverage, position_sites, requirements, trace_project
from fpwin_mcp.gr7_simulator import Controller


def rung(name, *args, bit="X0"):
    return dict(stages=[bit], outputs=[dict(function=name, operands=list(args))])


def native(*rows):
    return _prepare(dict(model="FP_XH_T", programs=[dict(name="Lab", networks=list(rows))]))[1]


def simulation(n, coords, scans, times, **kwargs):
    return trace_project(
        n,
        dict(X0=True),
        position_state=dict(mode="linear", words=coords),
        scans=scans,
        elapsed_ms=times,
        **kwargs,
    )


class TestMotion(unittest.TestCase):
    def test_round_trip_and_pmx(self):
        report, n, _ = _prepare(lab())
        self.assertEqual(report["steps"], 82)
        restored = export_spec(n)["spec"]
        self.assertEqual(_prepare(restored)[1].networks[0][5].words, n.networks[0][5].words)
        row = pm.describe(n, 5, 1)["items"][0]
        self.assertEqual((row["channel"], row["axis"]["jog_speed"]), (5, 1000))
        self.assertEqual(len(row["tables"]), 20)
        self.assertEqual(row["tables"][-1]["target_speed"], 1000)
        self.assertNotIn("PM1.1.2", pm.settings(n))
        self.assertEqual(len(pm.settings(n)), 1219)
        self.assertRaises(ValueError, pm.describe, _prepare({})[1], 0, 1)

    def test_model_and_region_boundaries(self):
        for args in [
            ("F380", "H6", "K1", "K0"),
            ("F380", "H0", "K0", "K0"),
            ("F380", "H1", "K21", "K0"),
            ("F380", "H0", "K1", "K2"),
            ("F381", "H0", "K2"),
            ("F382", "K6"),
            ("F384", "H401", "K2", "K2", "DT65535"),
            ("F384", "H501", "K3", "K2", "DT0"),
            ("F385", "H201", "DT1", "K2", "K0"),
            ("F385", "H8002", "DT1", "K1", "K0"),
            ("F385", "H0", "DT0", "K1", "K7"),
            ("F384", "H3", "K8", "K2", "DT0"),
            ("F384", "H302", "K21", "K2", "DT0"),
            ("F385", "H1", "DT0", "K0", "K2"),
        ]:
            with self.subTest(args=args):
                self.assertRaises(ValueError, native, rung(*args))
        self.assertRaisesRegex(ValueError, "FP-XH", _prepare, lab() | dict(model="FP0R16"))
        self.assertRaisesRegex(
            ValueError,
            "FP-XH",
            apply_edits,
            _prepare({})[1],
            [
                dict(
                    operation="splice",
                    name="PB1",
                    number=1,
                    remove_count=1,
                    networks=[rung("F382", "K0")],
                )
            ],
        )

    def test_constant_edit_and_batch_comparison(self):
        n = _prepare(lab())[1]
        edit = dict(operation="operand", name="LabMotion", number=7, offset=1, index=2, operand="K1")
        self.assertRaises(ValueError, apply_edits, n, [edit | dict(operand="K2")])
        original = n.data
        compare = inspect_batch(n, "base", [edit], **initial(), **frames())["comparison"]
        self.assertEqual(compare["first_difference"], 2)
        self.assertEqual(compare["position_mode"], "linear")
        self.assertEqual(n.data, original)

    def test_site_pagination_and_local_condition(self):
        n = _prepare(lab())[1]
        r = position_sites(n, offset=1, limit=2, include_conditions=True)
        self.assertEqual((r["total"], r["next_offset"], r["unverified_networks"]), (8, 3, 0))
        read, write = r["items"]
        self.assertEqual(read["destinations"], ["DT20", "DT21"])
        self.assertEqual(read["local_condition"]["nodes"][0]["operands"], ["X1"])
        self.assertEqual(
            read["words"][1],
            dict(address="PM3.1.3", field="coordinate", part="high", startup_value=None),
        )
        self.assertEqual(write["words"][0]["field"], "jog_speed")
        self.assertEqual(write["words"][0]["startup_value"], 1000)
        self.assertEqual(position_sites(n)["items"][4]["words"][0]["field"], "movement")

    def test_startup_watch_without_motion_rungs(self):
        n = native({})
        r = trace_project(n, {}, points=["PM0.2.16"])
        self.assertEqual(r["items"][0]["values"], {"PM0.2.16": 1000})
        self.assertRaises(ValueError, trace_project, n, {}, points=["PM0.1.2"])
        self.assertRaises(ValueError, trace_project, _prepare({})[1], {}, points=["PM0.2.16"])

    def test_preflight(self):
        n = _prepare(lab())[1]
        self.assertEqual(blockers(n)["by_mnemonic"], {"TMX": 1})
        policy = dict(zero_timer_mode="immediate")
        self.assertEqual(blockers(n, **policy)["total"], 0)
        self.assertEqual(coverage(n, **policy)["ready_blocks"], 1)
        r = requirements(n, **policy)
        self.assertEqual(r["inputs_by_kind"]["position_state.words"], 2)
        self.assertEqual(r["linear_coordinates"], ["PM0.1.2", "PM0.1.3", "PM1.1.2", "PM1.1.3"])
        self.assertIsNone(r["subroutine"])
        self.assertEqual(r["modeled"]["TMX K0"], 1)
        self.assertRaises(ValueError, blockers, n, zero_timer_mode="force")

    def test_transfer_order_and_watch(self):
        n = native(rung("F385", "H301", "DT0", "K2", "K2"), rung("F384", "H301", "K2", "K2", "DT9"))
        words = dict(DT0=-2, DT1=-1)
        result = trace_project(n, dict(X0=True), dt_values=words)
        self.assertEqual(result["final_dt"], words | dict(DT9=-2, DT10=-1))
        self.assertEqual(result["items"][-1]["signed32"], -2)
        self.assertEqual(words, dict(DT0=-2, DT1=-1))
        w = trace_project(
            n,
            dict(X0=True),
            dt_values=words,
            points=["PM3.1.3", "DT10"],
            scans=[{}, dict(X0=False)],
            position_inputs=[{}, {"PM3.1.3": 0}],
        )
        self.assertEqual([x["writes"]["PM3.1.3"] for x in w["items"]], [1, 0])
        self.assertEqual(w["items"][1]["changed"], ["PM3.1.3"])
        self.assertEqual(w["items"][1]["values"]["DT10"], -1)

    def test_common_and_configuration(self):
        n = native(
            rung("F385", "H500", "DT0", "K1", "K2"),
            rung("F384", "H200", "K2", "K1", "DT9"),
            rung("F384", "H502", "K16", "K2", "DT10"),
        )
        self.assertEqual(requirements(n)["inputs_by_kind"]["position_state.words"], 0)
        r = trace_project(n, dict(X0=True), dt_values=dict(DT0=3))
        self.assertEqual(r["final_dt"], dict(DT0=3, DT9=3, DT10=1000, DT11=0))
        self.assertEqual(pm.settings(n)["PM0.0.2"], 0)

    def test_requests_and_no_fabricated_home(self):
        n = _prepare(lab())[1]
        given = initial()
        del given["position_state"]
        r = trace_project(n, **given, elapsed_ms=[50, 50], scans=[{}, {}])
        self.assertFalse(r["hardware_access"])
        self.assertFalse(r["position_state"]["active"])
        self.assertEqual(r["position_events"]["jog"], 1)
        home = next(e for e in r["items"] if e.get("command") == "home")
        self.assertTrue(home["requires_feedback"])
        self.assertNotIn("PM2.1.2", r["position_state"]["words"])
        calc = next(e for e in r["items"] if e.get("command") == "start")
        self.assertIsNone(calc["target"])
        self.assertFalse(calc["simulated_motion"])

    def test_home_data_set_and_readback(self):
        n = native(rung("F382", "K2"), rung("F384", "H201", "K2", "K2", "DT0"))
        state = {"PM2.2.3": 6, "PM2.2.12": -15, "PM2.2.13": -1}
        first = simulation(n, state, [{}], [0], dt_values={})
        self.assertEqual(first["final_dt"], dict(DT0=-15, DT1=-1))
        self.assertTrue(first["items"][1]["assumed"])
        self.assertEqual(first["position_events"]["home_data_set"], 1)
        state["PM2.2.3"] = 1
        self.assertRaisesRegex(ValueError, "PM2.1.2", simulation, n, state, [{}], [0], dt_values={})

    def test_calc_only_table_20(self):
        n = native(rung("F380", "H4", "K20", "K1"))
        state = {"PM4.3.190": 1, "PM4.3.196": -3, "PM4.3.197": -1}
        r = simulation(n, state, [{}], [0])
        self.assertEqual(r["items"][-1]["target"], -3)
        self.assertEqual(r["position_events"], dict(calculate=1))
        self.assertEqual(r["position_state"]["words"], state)

    def test_absolute_relative_and_pause(self):
        n = native(rung("F380", "H0", "K1", "K0"))
        for mode, expected in [(1, -3), (0, 7)]:
            state = {"PM0.3.0": mode, "PM0.3.6": -3, "PM0.3.7": -1, "PM0.1.2": 10, "PM0.1.3": 0}
            r = simulation(n, state, [{}, dict(X0=False), {}], [0, 2, 20], points=["PM0.1.2"])
            self.assertEqual([x["values"]["PM0.1.2"] for x in r["items"]], [10, 8, expected])
            self.assertEqual(r["position_events"], dict(start=1, linear_arrival=1))

    def test_jog_speed_change_and_fractional_pulses(self):
        n = native(rung("F385", "H102", "DT0", "K2", "K16", bit="X1"), rung("F381", "H1", "K1"))
        state = {"PM1.1.2": 0, "PM1.1.3": 0, "PM1.2.16": 500}
        frames = [dict(X1=False), {}, dict(X1=True), dict(X0=False), {}]
        r = simulation(
            n, state, frames, [0, 1, 1, 1, 9], points=["PM1.1.2"], dt_values=dict(DT0=3000, DT1=0)
        )
        self.assertEqual([x["values"]["PM1.1.2"] for x in r["items"]], [0, 0, -1, -4, -4])
        self.assertEqual(r["position_events"]["jog_speed_change"], 1)
        self.assertEqual(r["position_events"]["jog_stop"], 1)
        self.assertFalse(r["position_state"]["active"])

    def test_unsupported_dynamics_fail_closed(self):
        n = native(rung("F380", "H0", "K1", "K0"))
        start = {"PM0.1.2": 20, "PM0.1.3": 0}
        for extra in [{"PM0.3.1": 1}, {"PM0.3.4": 0}, {"PM0.0.0": 256}, {"PM0.0.1": 3}]:
            self.assertRaises(ValueError, simulation, n, start | extra, [{}], [1])
        self.assertRaises(ValueError, simulation, n, {}, [{}], [1])
        self.assertRaises(ValueError, simulation, n, start, [{}], None)
        self.assertRaises(
            ValueError,
            simulation,
            native(rung("F381", "H0", "K0"), rung("F381", "H0", "K1")),
            start,
            [{}],
            [0],
        )

    def test_feedback_missing_and_invalid(self):
        n = native(rung("F384", "H1", "K2", "K2", "DT0"))
        for inputs in [[], [{"PM0.1.2": 5}], [{"PM0.1.2": True}], [{"PM0.2.3": 5}], [{"PM0.1.4": 7}]]:
            self.assertRaises(
                ValueError, trace_project, n, dict(X0=True), dt_values={}, position_inputs=inputs
            )
        self.assertTrue(trace_project(n, dict(X0=False))["cycles"])
        self.assertRaises(
            ValueError, trace_project, n, dict(X0=False), position_state={"held": ["1/1/1"]}
        )

    def test_linear_jog_requires_matching_resume(self):
        n = native(rung("F381", "H0", "K1"))
        state = simulation(n, {"PM0.1.2": 0, "PM0.1.3": 0}, [{}], [0])["position_state"]
        self.assertTrue(state["active"])
        state["active"].clear()
        with self.assertRaisesRegex(ValueError, "保持点动"):
            trace_project(n, dict(X0=True), elapsed_ms=[1], position_state=state)

    def test_controller_resume_rollback_and_replay(self):
        c = Controller()
        c.call(None, "load", spec=lab(), **initial())
        c.call(None, "step", state_sha256=c.token, elapsed_ms=[0])
        snap = c.call(None, "readback")
        token = c.token
        with self.assertRaisesRegex(ValueError, "匀速段"):
            c.call(
                None,
                "run",
                state_sha256=token,
                scans=[{}, {}],
                elapsed_ms=[1, 1],
                position_inputs=[{}, {"PM0.1.2": 17}],
            )
        self.assertEqual(c.call(None, "readback"), snap)
        restored = Controller()
        restored.call(None, "load", spec=snap["spec"], **snap["image"])
        data = {k: v[1:] if k != "points" else v for k, v in frames().items()}
        for ctl in (c, restored):
            r = ctl.call(None, "run", state_sha256=ctl.token, **data, stop_when={"PM0.1.2": 5})
            self.assertEqual(r["cycles"], 2)
            self.assertEqual(r["position_state"], ctl.call(None, "trace")["position_state"])
        self.assertEqual(c.image, restored.image)
        self.assertEqual(c.image["position_state"]["words"]["PM1.1.2"], 3)
        c.call(None, "reset", state_sha256=c.token)
        self.assertFalse(c.image["position_state"]["active"])


class TestTimer(unittest.TestCase):
    def test_k0_restores_before_rung_resets_same_scan(self):
        n = native(
            dict(stages=["T1"], outputs=[dict(coil="R2")]), *lab()["programs"][0]["networks"][8:10]
        )
        inputs = dict(bit_values=dict(X8=True), elapsed_ms=[0])
        self.assertRaises(ValueError, trace_project, n, **inputs)
        r = trace_project(n, **inputs, zero_timer_mode="immediate")
        self.assertEqual([r["final_bits"][k] for k in ("R2", "T1", "R1")], [False, True, True])
        self.assertTrue(next(e for e in r["items"] if e["mnemonic"] == "TMX")["assumed"])
        before = deepcopy(r["timer_state"])
        q = trace_project(
            n, **inputs, scans=[dict(X8=False)], timer_state=before, zero_timer_mode="immediate"
        )
        self.assertEqual([q["final_bits"][k] for k in ("R2", "T1", "R1")], [True, False, False])
        self.assertEqual(before, r["timer_state"])
        self.assertRaises(ValueError, trace_project, n, **inputs, timer_state=before)
        before["T1"]["target_ms"] = 100
        self.assertRaises(
            ValueError, trace_project, n, **inputs, timer_state=before, zero_timer_mode="immediate"
        )

    def test_no_implicit_timer_shortcut(self):
        row = lab()["programs"][0]["networks"][8]
        for mode, preset in [("TMY", "K0"), ("TMR", "K0"), ("TMX", "DT1"), ("TMX", "K32768")]:
            row["outputs"][0].update(mode=mode, preset=preset)
            self.assertRaises(
                ValueError,
                inspect_body,
                networks=[row],
                view="trace",
                bit_values=dict(X8=True),
                dt_values=dict(DT1=0),
                elapsed_ms=[1],
                zero_timer_mode="immediate",
            )

    def test_external_timer_only_when_unbound(self):
        row = dict(stages=["T1"], outputs=[dict(coil="R2")])
        spec = dict(model="FP_XH_T", programs=[dict(name="Contacts", networks=[row])])
        n = _prepare(spec)[1]
        self.assertEqual(requirements(n)["external_timers"], ["T1"])
        self.assertRaisesRegex(ValueError, "T1", trace_project, n, {})
        c = Controller()
        c.call(None, "load", spec=spec, bit_values=dict(T1=True))
        for _ in range(2):
            self.assertTrue(c.call(None, "step", state_sha256=c.token)["final_bits"]["R2"])
        bound = native(row, lab("K1")["programs"][0]["networks"][8])
        self.assertRaises(ValueError, trace_project, bound, dict(T1=True, X8=False), elapsed_ms=[1])
