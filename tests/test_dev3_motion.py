"""F381 ramp state, direction interlock, and TMX K0 offline comparisons."""

import unittest
from copy import deepcopy

from fpwin_mcp.fpx_trace import compare_k0
from tests.test_gr7_debug23 import load
from tests.test_gr7_inline_timers import timer
from tests.test_gr7_motion import native, rung, trace_project


def state():
    return dict(
        mode="trapezoid",
        words={
            "PM0.1.2": 0,
            "PM0.1.3": 0,
            "PM0.2.1": 1000,
            "PM0.2.2": 0,
            "PM0.2.14": 100,
            "PM0.2.15": 200,
            "PM0.2.16": 20000,
            "PM0.2.17": 0,
        },
    )


def run(inputs, ms, s=None, reverse=False):
    return trace_project(
        native(rung("F381", "H0", "K1" if reverse else "K0")),
        dict(X0=True),
        scans=inputs,
        position_state=s or state(),
        elapsed_ms=ms,
        points=["PM0.1.2", "PM0.1.3"],
    )


class Motion(unittest.TestCase):
    def test_ramp_coast_and_release(self):
        r = run([{}, {}, {}, {"X0": False}, {}, {}], [0, 50, 50, 100, 100, 100])
        self.assertEqual([i["values"]["PM0.1.2"] for i in r["items"]], [0, 287, 1050, 3050, 4575, 5150])
        self.assertEqual(r["position_events"]["jog_stopped"], 1)
        self.assertFalse(r["position_state"]["active"])
        self.assertFalse(r["live_verified"])

    def test_release_while_accelerating_and_restart(self):
        stage = run([{}, {"X0": False}], [0, 50], reverse=True)["position_state"]
        with self.assertRaises(ValueError):
            run([{}], [10], stage, True)
        with self.assertRaises(ValueError):
            run([{"X0": False}], [10], stage)
        bad = deepcopy(stage)
        bad["words"]["PM0.1.2"] += 1
        with self.assertRaises(ValueError):
            run([{"X0": False}], [10], bad, True)
        for intervals in ([200], [1, 49, 33, 117], [10] * 20):
            paused = deepcopy(stage)
            for ms in intervals:
                paused = run([{"X0": False}], [ms], paused, True)["position_state"]
            self.assertEqual(paused["words"]["PM0.1.2"], -1437)
            self.assertEqual(paused["words"]["PM0.1.3"], -1)
            self.assertFalse(paused["active"])
        back = run([{}, {}], [0, 100], paused)
        self.assertEqual(back["position_state"]["words"]["PM0.1.2"], -387)

    def test_speed_change_during_accel_and_snapshot(self):
        c = load(rung("F381", "H0", "K0"), position_state=state())
        c.call(None, "step", state_sha256=c.token, elapsed_ms=[0])
        cert = c.call(None, "checkpoint")["checkpoint"]
        self.assertTrue(c.call(None, "validate", checkpoint=cert)["validated"])
        mid = deepcopy(c.image["position_state"])
        mid["words"]["PM0.2.16"] = 30000
        seg = run([{}], [50], mid)["position_state"]
        self.assertEqual(seg["active"]["1/1/1"]["speed"], 20000)
        end = run([{}, {}], [50, 100], seg)
        self.assertEqual(end["position_events"]["jog_speed_change"], 1)
        self.assertEqual(end["position_state"]["words"]["PM0.1.2"], 3550)

    def test_zero_times(self):
        s = state()
        s["words"].update({"PM0.2.14": 0, "PM0.2.15": 0})
        r = run([{}, {"X0": False}], [0, 25], s)
        self.assertEqual(r["position_state"]["words"]["PM0.1.2"], 500)
        self.assertFalse(r["position_state"]["active"])

    def test_timer_hypotheses(self):
        n = native(dict(stages=["X0"], outputs=[timer(1, "K0", "TMX")]))
        kw = dict(
            bit_values=dict(X0=True),
            scans=[{}, {}, {"X0": False}, {"X0": True}],
            elapsed_ms=[0, 1, 1, 1],
        )
        result = compare_k0(n, ["T1"], **kw)
        self.assertEqual([e["cycle"] for e in result["differences"]], [1, 4])
        self.assertIsNone(result["matching_models"])
        actual = [{"T1": v} for v in (False, True, False, False)]
        report = compare_k0(n, ["T1"], actual, **kw)
        self.assertEqual(report["matching_models"], ["next_scan"])
        self.assertFalse(report["hardware_access"])
        self.assertEqual(report["first_mismatch"]["immediate"]["cycle"], 1)
        with self.assertRaises(ValueError):
            compare_k0(n, ["T1"], [{"T1": 0}] * 4, **kw)
        with self.assertRaises(ValueError):
            compare_k0(n, ["T1"], actual[:1], **kw)
        self.assertRaises(ValueError, trace_project, n, dict(X0=True), elapsed_ms=[1])
