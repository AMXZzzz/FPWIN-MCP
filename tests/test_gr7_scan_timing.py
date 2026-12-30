"""Offline scan intervals only. All programs below are synthetic."""

import unittest

from fpwin_mcp.fpx_project import _prepare, export_spec
from fpwin_mcp.fpx_trace import requirements, trace_project


def timer(n, seconds=2):
    return dict(timer=f"T{n}", mode="TMY", preset=f"K{seconds}")


def rung(*stages, outputs):
    return dict(stages=list(stages), outputs=outputs)


def program(*rungs):
    spec = dict(model="FP_XH_T", programs=[dict(name="Clock", networks=list(rungs))])
    return _prepare(spec)[1]


def first():
    return rung("X0", outputs=[timer(300, 3)])


def elapsed(result, n=301):
    return result["timer_state"][f"T{n}"]["elapsed_ms"]


def run(obj, durations, **args):
    return trace_project(
        obj,
        dict(X0=True, X1=True, X2=True, R1=False),
        scans=[{} for _ in durations],
        elapsed_ms=durations,
        **args,
    )


class ScanTiming(unittest.TestCase):
    def test_split_inline_and_step_gates_match_for_same_scan_partition(self):
        cases = [
            [rung("X0", timer(300, 3), outputs=[timer(301)])],
            [first(), rung("T300", outputs=[timer(301)])],
            [
                dict(stages=["X0", timer(300, 3)], next_process=1),
                dict(process=1),
                rung("R9010", outputs=[timer(301)]),
                dict(end_processes=True),
            ],
            [
                dict(stages=["X0", timer(300, 3)], next_process=1),
                dict(process=1, coil="R1"),
                rung("R1", "T300", outputs=[timer(301)]),
                dict(end_processes=True),
            ],
        ]
        for i, rows in enumerate(cases):
            obj = program(*rows)
            self.assertTrue(export_spec(obj)["matching_except_timestamps"])
            for durations in ([3100], [100] * 31, [2200, 800, 100], [2999, 101]):
                with self.subTest(i=i, durations=durations):
                    result = run(obj, durations)
                    self.assertEqual(elapsed(result), 100)
                    self.assertFalse(result["final_bits"]["T301"])
            self.assertFalse(run(obj, [4999])["final_bits"]["T301"])
            self.assertTrue(run(obj, [5000])["final_bits"]["T301"])

    def test_read_before_timer_write_uses_previous_image_and_never_looks_ahead(self):
        obj = program(rung("T300", outputs=[timer(301)]), first())
        snap = run(obj, [3100])
        self.assertTrue(snap["final_bits"]["T300"])
        self.assertEqual(elapsed(snap), 0)
        self.assertEqual(elapsed(run(obj, [250], timer_state=snap["timer_state"])), 250)
        self.assertEqual(elapsed(run(obj, [3100, 250])), 250)

    def test_backwards_step_activation_is_not_backdated(self):
        obj = program(
            dict(process=1),
            rung("R9010", outputs=[timer(301)]),
            dict(end_processes=True),
            dict(stages=["X0", timer(300, 3)], next_process=1),
        )
        snap = run(obj, [3100])
        self.assertEqual(snap["process_state"]["initial"], [1])
        self.assertEqual(elapsed(snap), 0)
        later = run(obj, [125], timer_state=snap["timer_state"], process_state=snap["process_state"])
        self.assertEqual(elapsed(later), 125)
        self.assertEqual(later["timer_state"], run(obj, [3100, 125])["timer_state"])

    def test_forward_step_chain_and_resume_only_pay_for_each_transition_once(self):
        obj = program(
            dict(stages=["X0", timer(300, 3)], next_process=1),
            dict(process=1),
            dict(stages=["R9010", timer(301, 1)], next_process=2),
            dict(process=2),
            rung("R9010", outputs=[timer(302)]),
            dict(end_processes=True),
        )
        snap = run(obj, [4100])
        self.assertEqual(elapsed(snap, 302), 100)
        event = next(e for e in snap["items"] if e.get("device") == "T302")
        self.assertEqual((event["input_delay_ms"], event["delta_ms"]), (4000, 100))
        later = run(
            obj,
            [1899, 1],
            timer_state=snap["timer_state"],
            process_state=snap["process_state"],
            points=["T302"],
        )
        self.assertEqual([i["values"]["T302"] for i in later["items"]], [False, True])
        self.assertEqual(later["timer_state"], run(obj, [4100, 1899, 1])["timer_state"])

    def test_repeated_nstl_does_not_retime_already_active_step(self):
        obj = program(
            dict(stages=["X0", timer(300, 3)], next_process=1),
            dict(process=1),
            rung("R9010", outputs=[timer(301, 5)]),
            dict(end_processes=True),
        )
        initial = dict(active=[1], pending=[], initial=[])
        self.assertEqual(elapsed(run(obj, [3100], process_state=initial)), 3100)

    def test_shared_predecessor_multiple_tails_reconstruct_and_each_get_full_remainder(self):
        for guarded in (False, True):
            branches = [timer(301), timer(302, 3), dict(coil="Y1")]
            if guarded:
                branches[0]["contacts"] = ["X1"]
                branches[1]["contacts"] = ["X2"]
            obj = program(rung("X0", timer(300, 3), outputs=branches))
            self.assertTrue(export_spec(obj)["matching_except_timestamps"])
            result = run(obj, [3100])
            self.assertEqual([elapsed(result, n) for n in (301, 302)], [100, 100])
            self.assertTrue(result["final_bits"]["Y1"])

    def test_contact_join_should_take_later_for_and_earlier_for_or(self):
        obj = program(
            first(),
            rung("X0", outputs=[timer(301, 1)]),
            rung("T300", "T301", outputs=[timer(302, 4)]),
            rung([["T300"], ["T301"]], outputs=[timer(303, 4)]),
            rung([["T300", "X1"], ["T301", "X2"]], outputs=[timer(304, 4)]),
        )
        for durations in ([4100], [100] * 41):
            result = run(obj, durations)
            self.assertEqual([elapsed(result, i) for i in [302, 303, 304]], [1100, 3100, 3100])

    def test_timer_driven_coil_and_call_preserve_activation_time(self):
        obj = program(
            dict(stages=["X0", timer(300, 3)], call=1),
            rung("R1", outputs=[timer(301)]),
            rung("X0", outputs=[timer(302, 4)]),
            dict(end_main=True),
            dict(sub=1),
            rung("R9010", outputs=[dict(coil="R1")]),
            {"return": True},
        )
        result = run(obj, [3100])
        self.assertEqual(elapsed(result), 100)
        self.assertEqual(elapsed(result, 302), 3100)

    def test_word_output_relay_and_partial_initialization(self):
        obj = program(
            rung("X0", timer(300, 3), outputs=[dict(function="F0", operands=["DT7", "WY0"])]),
            rung("X1", "Y1", outputs=[timer(301)]),
        )
        self.assertEqual(elapsed(run(obj, [3100], dt_values=dict(DT7=2))), 100)
        initial = {r["address"] for r in requirements(obj)["items"] if r["initial"]}
        self.assertTrue({f"Y{i:X}" for i in range(16)} <= initial)
        partial = {f"Y{i:X}": False for i in range(15)}
        with self.assertRaisesRegex(ValueError, "WY0 保持"):
            trace_project(
                obj, dict(X0=True, X1=True, **partial), dt_values=dict(DT7=2), elapsed_ms=[2999]
            )
        result = trace_project(
            obj, dict(X0=True, X1=True, **partial), dt_values=dict(DT7=2), elapsed_ms=[3100]
        )
        self.assertEqual(elapsed(result), 100)
