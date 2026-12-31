import unittest
from copy import deepcopy

from fpwin_mcp.fpx_trace import trace_project
from fpwin_mcp.gr7_simulator import Controller
from tests.test_gr7_data23 import network
from tests.test_gr7_inline_timers import native, timer


def load(*rows, **params):
    controller = Controller()
    controller.call(
        None,
        "load",
        spec=dict(model="FP_XH_T", programs=[dict(name="Main", networks=list(rows))]),
        bit_values=dict(X0=True),
        **params,
    )
    return controller


def ramp(distance=1220):
    return dict(
        mode="trapezoid",
        words={
            "PM0.1.2": 0,
            "PM0.1.3": 0,
            "PM0.2.1": 100,
            "PM0.2.2": 0,
            "PM0.3.2": 100,
            "PM0.3.3": 100,
            "PM0.3.4": 1100,
            "PM0.3.5": 0,
            "PM0.3.6": distance,
            "PM0.3.7": -1 if distance < 0 else 0,
        },
    )


MOVE = network(380, "H0", "K1", "K0")


class Debug(unittest.TestCase):
    def test_watch_actual_writes_and_instruction_power(self):
        c = load(network(35, "DT0"), network(0, "K10", "DT0"), dt_values=dict(DT0=10))
        opts = dict(state_sha256=c.token, points=["DT0"], scans=[{"X0": False}, {"X0": True}, {}])
        r = c.call(None, "debug", debug=dict(written_to="DT0", occurrence=2), **opts)
        self.assertEqual(
            (r["event"]["mnemonic"], r["event"]["cycle"], r["values"]["DT0"]), ("F0", 2, 10)
        )
        hit = c.call(None, "debug", debug=dict(mnemonic="F35", power=False), **opts)
        self.assertFalse(hit["event"]["write"])
        step = c.call(
            None, "debug", debug=dict(written_to="DT0", mnemonic="F35", power=True, occurrence=2), **opts
        )
        self.assertEqual((step["event"]["cycle"], step["values"]["DT0"]), (3, 11))
        self.assertEqual(c.token, opts["state_sha256"])
        for bad in [
            dict(power=True),
            dict(written_to="DT0", power=0),
            dict(written_to="DT0", offset=1),
            dict(written_to="bad"),
            dict(mnemonic=[]),
            dict(mnemonic="F35", occurrence=0),
        ]:
            self.assertRaises(ValueError, c.call, None, "debug", debug=bad, **opts)

    def test_word_alias_and_same_value_write(self):
        c = load(dict(stages=["X0"], outputs=[dict(coil="R10")]))
        hit = c.call(
            None,
            "debug",
            state_sha256=c.token,
            scans=[{}, {}],
            points=["R10"],
            debug=dict(written_to="WR1", occurrence=2),
        )
        self.assertEqual(hit["event"]["cycle"], 2)
        self.assertTrue(hit["values"]["R10"])

    def test_break_before_error(self):
        c = load(network(35, "DT0"), network(32, "DT0", "DT1", "DT2"), dt_values=dict(DT0=12, DT1=0))
        token = c.token
        opts = dict(state_sha256=token, points=["DT0"])
        event = c.call(None, "debug", debug=dict(pb=1, network=1, offset=1), **opts)
        self.assertEqual(event["values"], dict(DT0=13))
        self.assertEqual(event["event"]["mnemonic"], "F35")
        step = c.call(None, "debug", debug=dict(event_index=event["next_event_index"]), **opts)
        self.assertEqual(step["event"]["network"], 2)
        self.assertTrue(step["preview_only"])
        self.assertFalse(step["hardware_access"])
        with self.assertRaisesRegex(ValueError, "除数"):
            c.call(None, "debug", debug=dict(event_index=step["next_event_index"]), **opts)
        self.assertEqual((c.token, c.image["dt_values"]["DT0"], c.cycles), (token, 12, 0))

    def test_debug_occurrence_and_guards(self):
        c = load(network(35, "DT0"), dt_values=dict(DT0=5))
        opts = dict(state_sha256=c.token, scans=[{}] * 3, points=["DT0"])
        hit = c.call(None, "debug", debug=dict(pb=1, network=1, offset=1, occurrence=2), **opts)
        self.assertEqual((hit["values"]["DT0"], hit["event_index"]), (7, 3))
        miss = c.call(None, "debug", debug=dict(event_index=6), **opts)
        self.assertEqual(miss["events_seen"], 6)
        self.assertFalse(miss["breakpoint_hit"])
        for d in [
            None,
            {},
            dict(event_index=True),
            dict(event_index=-1),
            dict(pb=1, network=1, occurrence=0),
            dict(network=1),
            dict(event_index=1, offset=1),
        ]:
            with self.assertRaises(ValueError):
                c.call(None, "debug", debug=d, **opts)
        c.call(None, "run", **opts)
        self.assertEqual(c.image["dt_values"]["DT0"], 8)
        with self.assertRaises(ValueError):
            c.call(None, "debug", debug=dict(event_index=0), **opts)

    def test_tmx_alternative(self):
        row = dict(stages=["X0"], outputs=[timer(1, "K0", "TMX")])
        with self.assertRaisesRegex(ValueError, "TMX K0"):
            load(row)
        for mode, expect in [
            ("immediate", [True, True, False, True]),
            ("next_scan", [False, True, False, False]),
        ]:
            c = load(row, zero_timer_mode=mode)
            result = []
            for x in [True, True, False, True]:
                r = c.call(
                    None, "step", state_sha256=c.token, scans=[dict(X0=x)], elapsed_ms=[0], points=["T1"]
                )
                result.append(r["items"][0]["values"]["T1"])
            self.assertEqual(result, expect)
            cert = c.call(None, "checkpoint")
            c.call(None, "validate", checkpoint=cert["checkpoint"])

    def test_trapezoid(self):
        r = trace_project(
            native(MOVE),
            dict(X0=True),
            scans=[{}] * 6,
            position_state=ramp(),
            elapsed_ms=[0, 50, 50, 1000, 50, 50],
            points=["PM0.1.2"],
        )
        self.assertEqual([e["values"]["PM0.1.2"] for e in r["items"]], [0, 17, 60, 1160, 1202, 1220])
        self.assertEqual(r["position_events"]["trapezoid_arrival"], 1)
        self.assertFalse(r["position_state"]["active"])
        self.assertFalse(r["hardware_access"])

    def test_short_reverse_replay(self):
        c = load(MOVE, position_state=ramp(-12))
        r = c.call(None, "run", state_sha256=c.token, scans=[{}, {}], elapsed_ms=[0, 20])
        p = r["position_profiles"]["1/1/1"]
        self.assertLess(p["peak_pps"], 1100)
        self.assertLess(p["signed_pps"], 0)
        saved = c.call(None, "checkpoint")["checkpoint"]
        other = Controller()
        other.call(None, "restore", checkpoint=saved)
        for ctl in [c, other]:
            r = ctl.call(None, "step", state_sha256=ctl.token, elapsed_ms=[100], points=["PM0.1.2"])
            self.assertEqual(r["items"][0]["values"]["PM0.1.2"], -12)
        corrupt = deepcopy(saved["image"]["position_state"])
        corrupt["words"]["PM0.1.2"] = 45
        with self.assertRaises(ValueError):
            load(MOVE, position_state=corrupt)

    def test_ramp_rejects_bad_inputs(self):
        for key, v in [("PM0.2.1", 1200), ("PM0.3.2", 0), ("PM0.3.3", 0)]:
            p = ramp()
            p["words"][key] = v
            with self.assertRaises(ValueError):
                trace_project(native(MOVE), dict(X0=True), position_state=p, elapsed_ms=[1])
        with self.assertRaises(ValueError):
            trace_project(native(MOVE), dict(X0=True), position_state=ramp())
