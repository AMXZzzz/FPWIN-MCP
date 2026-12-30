"""Synthetic FP-XH timer chains and F310. No file provider, IDE or hardware."""

import unittest
from dataclasses import replace

from fpwin_mcp.fpx_batch import apply_edits
from fpwin_mcp.fpx_instructions import decode, flow, matches
from fpwin_mcp.fpx_layout import compile_layout, describe_layout
from fpwin_mcp.fpx_project import _prepare, export_spec
from fpwin_mcp.fpx_trace import blockers, requirements, trace_project


def timer(n=300, preset="K2", mode="TMY"):
    return dict(timer=f"T{n}", mode=mode, preset=preset)


def native(*rows):
    spec = dict(model="FP_XH_T", programs=[dict(name="Synth", networks=list(rows))])
    return _prepare(spec)[1]


def output(*args):
    return dict(function="F310", operands=list(args))


def operand(index, value):
    return dict(operation="operand", name="Synth", number=1, offset=1, index=index, operand=value)


class InlineTimers(unittest.TestCase):
    def test_tmy_pages_and_exact_grid_roundtrip(self):
        for n, hex_words in [
            (255, "F8F9 FAFF"),
            (256, "FFFE F8F9 FA00"),
            (300, "FFFE F8F9 FA2C"),
            (511, "FFFE F8F9 FAFF"),
            (512, "FFFD F8F9 FA00"),
            (1023, "FFFC F8F9 FAFF"),
        ]:
            with self.subTest(n=n):
                obj = native(dict(stages=["X0", timer(n)], outputs=[dict(coil="Y1")]))
                net = obj.networks[0][0]
                self.assertEqual(net.words, bytes.fromhex(f"B800 {hex_words} FA02 FC00 D001"))
                ops = decode(net)
                self.assertEqual(ops[1]["operands"], [f"T{n}", "K2"])
                self.assertTrue(matches(net, ops))
                self.assertEqual(flow(ops)["outputs"][-1]["condition"], 1)
                self.assertEqual(compile_layout(describe_layout(net))[:2], (net.words, net.image[12:]))
                self.assertTrue(export_spec(obj)["matching_except_timestamps"])

    def test_tmy_operand_edits_keep_width_and_detect_mismatched_prefix(self):
        obj = native(dict(stages=["X0", timer()], outputs=[dict(coil="Y1")]))
        old = obj.networks[0][0]
        new, _ = apply_edits(obj, [operand(1, "T302"), operand(2, "K5")])
        self.assertEqual(new.networks[0][0].words, bytes.fromhex("B800 FFFE F8F9 FA2E FA05 FC00 D001"))
        self.assertEqual(decode(old)[1]["operands"], ["T300", "K2"])
        with self.assertRaises(ValueError):
            apply_edits(obj, [operand(1, "T2")])
        bad = replace(old, words=old.words[:2] + bytes.fromhex("FFFD") + old.words[4:])
        self.assertFalse(matches(bad, decode(bad)))

    def test_gate_function_and_reset(self):
        obj = native(
            dict(stages=["X0", timer()], outputs=[dict(function="F0", operands=["K44", "DT100"])])
        )
        result = trace_project(
            obj,
            dict(X0=True),
            dt_values=dict(DT100=0),
            points=["T300", "DT100"],
            scans=[{}, {}, dict(X0=False)],
            elapsed_ms=[1999, 1, 0],
        )
        self.assertEqual(
            [i["values"] for i in result["items"]],
            [dict(T300=False, DT100=0), dict(T300=True, DT100=44), dict(T300=False, DT100=44)],
        )
        self.assertEqual([i["writes"]["DT100"] for i in result["items"]], [0, 1, 0])
        self.assertEqual(result["timer_state"]["T300"]["elapsed_ms"], 0)

    def test_terminal_timer_preserves_parallel_gate(self):
        obj = native(dict(stages=["X0"], outputs=[timer(), dict(coil="Y1")]))
        result = trace_project(obj, dict(X0=True), elapsed_ms=[10])
        self.assertEqual(result["final_bits"], dict(X0=True, T300=False, Y1=True))

    def test_series_timers_do_not_double_count_elapsed_time(self):
        obj = native(dict(stages=["X0", timer(300, "K3")], outputs=[timer(2, "K2")]))
        for elapsed in ([3100, 1899, 1], [4999, 1], [3000, 1999, 1], [5000]):
            with self.subTest(elapsed=elapsed):
                result = trace_project(
                    obj,
                    dict(X0=True),
                    points=["T300", "T2"],
                    elapsed_ms=elapsed,
                    scans=[{} for _ in elapsed],
                )
                self.assertEqual(
                    [i["values"]["T2"] for i in result["items"]], [False] * (len(elapsed) - 1) + [True]
                )
        part = trace_project(obj, dict(X0=True), elapsed_ms=[3100])
        self.assertEqual(part["timer_state"]["T2"]["elapsed_ms"], 100)
        resumed = trace_project(obj, dict(X0=True), elapsed_ms=[1899], timer_state=part["timer_state"])
        self.assertEqual(resumed["timer_state"]["T2"]["elapsed_ms"], 1999)
        self.assertFalse(resumed["final_bits"]["T2"])

    def test_parallel_joins_propagate_earliest_done_to_following_timer(self):
        obj = native(
            dict(stages=[[["X0", timer(350, "K3")], ["X2", timer(351, "K1")]]], outputs=[timer(4, "K2")])
        )
        self.assertTrue(export_spec(obj)["matching_except_timestamps"])
        for second, start in ((True, 1000), (False, 3000)):
            with self.subTest(second=second):
                result = trace_project(
                    obj,
                    dict(X0=True, X2=second),
                    scans=[{}, {}],
                    elapsed_ms=[start + 1999, 1],
                    points=["T4"],
                )
                self.assertEqual([i["values"]["T4"] for i in result["items"]], [False, True])

    def test_step_ladder_waits_for_done_bit(self):
        obj = native(
            dict(stages=["X0", timer()], next_process=1),
            dict(process=1, coil="R1"),
            dict(end_processes=True),
        )
        self.assertTrue(export_spec(obj)["matching_except_timestamps"])
        result = trace_project(
            obj, dict(X0=True, R1=False), scans=[{}, {}], elapsed_ms=[1999, 1], points=["R1"]
        )
        self.assertEqual([i["values"]["R1"] for i in result["items"]], [False, True])
        self.assertEqual([i["process_state"]["active"] for i in result["items"]], [[], [1]])

    def test_invalid_series_and_ambiguous_timer_fail_closed(self):
        for stages in [[timer()], ["X0", timer(1024)], ["X0", timer(300, "K2", "bad")]]:
            with self.subTest(stages=stages), self.assertRaises(ValueError):
                native(dict(stages=stages, outputs=[dict(coil="Y1")]))
        duplicate = native(dict(stages=["X0", timer()], outputs=[timer()]))
        with self.assertRaisesRegex(ValueError, "多个定时器"):
            trace_project(duplicate, dict(X0=True), elapsed_ms=[1000])


class WordOutputs(unittest.TestCase):
    @staticmethod
    def transfer(source="DT12", destination="WY4", op="F0"):
        return dict(stages=["X0"], outputs=[dict(function=op, operands=[source, destination])])

    def test_f0_wy_uses_y_image_in_both_directions(self):
        obj = native(self.transfer(), dict(stages=["X1"], outputs=[dict(coil="Y4B")]))
        net = obj.networks[0][0]
        self.assertEqual(net.words, bytes.fromhex("B800 F800 FA0C FB00 FA04 FA02"))
        self.assertTrue(export_spec(obj)["matching_except_timestamps"])
        self.assertEqual(blockers(obj)["total"], 0)
        req = {s["address"]: s for s in requirements(obj)["items"]}
        self.assertNotIn("WY4", req)
        self.assertEqual(req["Y4B"]["writes"], 2)
        self.assertEqual(req["Y40"]["writes"], 1)
        self.assertEqual(len([p for p in req if p.startswith("Y4")]), 16)
        result = trace_project(
            obj,
            dict(X0=True, X1=True),
            dt_values=dict(DT12=-32767),
            scans=[{}, dict(X0=False, X1=False)],
            points=["WY4", "Y40", "Y4B", "Y4F"],
            stop_when={"WY4": -32767},
        )
        self.assertEqual(result["items"][0]["values"], dict(WY4=-30719, Y40=True, Y4B=True, Y4F=True))
        self.assertEqual(result["items"][0]["writes"], dict(WY4=2, Y40=1, Y4B=2, Y4F=1))
        self.assertEqual(result["items"][1]["values"], dict(WY4=-32767, Y40=True, Y4B=False, Y4F=True))
        self.assertEqual(result["items"][1]["writes"], dict(WY4=1, Y40=0, Y4B=1, Y4F=0))
        self.assertTrue(result["breakpoint_hit"])
        self.assertNotIn("WY4", result["final_dt"])
        self.assertFalse(result["hardware_access"])

    def test_unpowered_move_retains_virtual_output_word(self):
        obj = native(self.transfer())
        result = trace_project(
            obj, dict(X0=False), dt_values=dict(WY4=1024, DT12=88), points=["Y4A", "WY4"]
        )
        self.assertEqual(result["items"][0]["values"], dict(Y4A=True, WY4=1024))
        self.assertEqual(result["items"][0]["writes"], dict(Y4A=0, WY4=0))
        with self.assertRaisesRegex(ValueError, "重复设初值"):
            trace_project(obj, dict(X0=False, Y40=True), dt_values=dict(WY4=1024))

    def test_bounds_and_operand_guard(self):
        for src, dst, op in [
            ("DT12", "WY100", "F0"),
            ("DT12", "WY2", "F1"),
            ("K4", "WY4", "F0"),
            ("WY2", "DT3", "F0"),
        ]:
            with self.subTest(src=src, dst=dst, op=op), self.assertRaises(ValueError):
                native(self.transfer(src, dst, op))
        for dst, bit in [("WY0", "YF"), ("WY99", "Y99F")]:
            with self.subTest(dst=dst):
                obj = native(self.transfer(destination=dst))
                result = trace_project(
                    obj, dict(X0=True), dt_values=dict(DT12=-32768), points=[bit, dst]
                )
                self.assertEqual(result["items"][0]["values"], {bit: True, dst: -32768})


class FloatAdd(unittest.TestCase):
    def test_direct_dt_words_edit_and_real_add(self):
        obj = native(dict(stages=["X0"], outputs=[output("DT1", "DT3", "DT5")]))
        net = obj.networks[0][0]
        self.assertEqual(
            net.words, bytes.fromhex("B800 F8FF FB78 FA01 FB00 FA03 FB00 FA05 FB00 " + "FD00 " * 6)
        )
        self.assertEqual(decode(net)[1]["function"], "F310_FADD")
        self.assertTrue(matches(net, decode(net)))
        self.assertTrue(export_spec(obj)["matching_except_timestamps"])
        edited, _ = apply_edits(obj, [operand(3, "DT7")])
        self.assertEqual(decode(edited.networks[0][0])[1]["operands"][-1], "DT7")
        result = trace_project(
            edited, dict(X0=True), dt_values=dict(DT1=0, DT2=0x3F80, DT3=0, DT4=0x4000)
        )
        self.assertEqual((result["final_dt"]["DT7"], result["final_dt"]["DT8"]), (0, 0x4040))
        self.assertFalse(result["hardware_access"])

    def test_unverified_immediate_overflow_and_nonfinite_rejected(self):
        for arg in ("K1", "H3F800000", "DT65535"):
            with self.subTest(arg=arg), self.assertRaises(ValueError):
                native(dict(stages=["X0"], outputs=[output(arg, "DT3", "DT5")]))
        obj = native(dict(stages=["X0"], outputs=[output("DT1", "DT3", "DT5")]))
        with self.assertRaises(ValueError):
            apply_edits(obj, [operand(3, "DT65535")])
        with self.assertRaises(ValueError):
            trace_project(obj, dict(X0=True), dt_values=dict(DT1=0, DT2=0x7F80, DT3=0, DT4=0x4000))
