"""Offline FP-XH tests using generated memory images. No native project or USB required."""

import struct
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from fpwin_mcp.fpx import CELL, device_address
from fpwin_mcp.fpx_instructions import basic
from fpwin_mcp.fpx_parallel import WIRE
from fpwin_mcp.fpx_project import _prepare
from fpwin_mcp.fpx_trace import blockers, compare_k0, requirements, trace_project
from fpwin_mcp.gr7_simulator import Controller, next_image
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace
from tests.test_gr7_indexed23 import function, sample
from tests.test_gr7_inline_timers import native, timer
from tests.test_gr7_native import network
from tests.test_gr7_scans import bit, data


def mtrn(port=1, clear=False):
    count = (0, 40, 8192) if clear else (3, 21, 0)
    return function(
        159,
        [(10, 21, 0), count, (port, 40, 8192)],
        "F89F FA0A FB00 " + ("FA00 FC00" if clear else "FA03 FB00") + f" FA0{port} FC00",
    )


def send(**kwargs):
    args = dict(
        bit_values={"X0": True},
        dt_values={"DT3": 3, "DT11": 0x4241, "DT12": 0x4443},
        offline_model="fp_xh",
    )
    return trace_project(sample(mtrn()), **(args | kwargs))


def fill_spec():
    return dict(
        model="FP_XH_T",
        programs=[
            dict(
                name="M",
                networks=[
                    bit("X1", "R1"),
                    data("F11", "K7", "DT100", "DT24100"),
                    data("F0", "K9", "DT23500"),
                ],
            )
        ],
    )


def relay_rung(source, target):
    contact = (device_address(source)[1], 1, 0, 2, 1, 0, 0x1111, 1, 0)
    coil = (device_address(target)[1], 3, 0, 2, 1, 0, 0x1111, 1, 0)
    read, write = basic(contact, "ST"), basic(coil, "OT")
    contact = (*contact[:7], len(read), 0)
    coil = (*coil[:7], len(write), len(read))
    codes = read + write
    return network(
        struct.pack(f">{len(codes)}H", *codes),
        CELL.pack(*contact) + CELL.pack(*WIRE) * 8 + CELL.pack(*coil),
    )


class RelayTests(unittest.TestCase):
    def test_program_sees_flag_changes_on_both_sides_of_the_send(self):
        obj = sample(
            relay_rung("R913A", "R0"),
            relay_rung("R9039", "R1"),
            mtrn(),
            relay_rung("R9038", "R2"),
            relay_rung("R913B", "R3"),
            relay_rung("R914B", "R4"),
        )
        self.assertEqual(blockers(obj)["total"], 6)
        self.assertEqual(blockers(obj, offline_model="fp_xh")["modeled"], {"COM relay": 5, "F159": 1})
        out = trace_project(
            obj,
            dict(X0=True),
            offline_model="fp_xh",
            dt_values=dict(DT3=2, DT11=0x4241),
            serial_inputs=[{"1": {"rx_hex": "5566"}}],
            points=["R0", "R1", "R2", "R3", "R4", "DT0", "DT1"],
        )
        self.assertEqual(
            list(out["items"][0]["values"].values()), [True, True, False, False, True, 0, 0x6655]
        )
        self.assertEqual(out["serial_events"][0]["action"], "receive")
        self.assertEqual(out["serial_events"][1]["action"], "send")

    def test_maximum_payload_and_configuration_capacity(self):
        words = {f"DT{i}": -1 for i in range(11, 1035)}
        words["DT3"] = 2048
        out = send(dt_values=words)
        self.assertEqual(out["serial_events"][0]["payload_hex"], "FF" * 2048)
        obj = sample(mtrn())
        a = obj.sections[1][0] + 32 + 416 * 2
        buf = bytearray(obj.data)
        struct.pack_into(">HH", buf, a, 600, 2)
        obj.data = bytes(buf)
        with self.assertRaisesRegex(ValueError, "缓冲区"):
            trace_project(
                obj,
                dict(X0=False),
                offline_model="fp_xh",
                dt_values={},
                serial_inputs=[{"1": {"rx_hex": "31323334"}}],
            )
        got = trace_project(
            obj,
            dict(X0=False),
            offline_model="fp_xh",
            dt_values={},
            serial_inputs=[{"1": {"rx_hex": "3132"}}],
        )
        self.assertEqual(got["final_dt"], dict(DT600=2, DT601=0x3231))

    def test_monitoring_an_unused_port_cannot_change_checkpoint_replay(self):
        c = Controller()
        c.call(
            None,
            "load",
            spec=fill_spec(),
            bit_values={"X0": True},
            offline_model="fp_xh",
            network_range=[2, 3],
        )
        c.call(None, "step", state_sha256=c.token, points=["R914B"])
        snap = c.call(None, "checkpoint")["checkpoint"]
        self.assertTrue(Controller().call(None, "validate", checkpoint=snap)["validated"])


class SerialTests(unittest.TestCase):
    def test_project_buffer_and_requirements_are_explicit(self):
        obj = sample(mtrn(), mtrn(2, True))
        self.assertEqual(blockers(obj)["total"], 2)
        with self.assertRaisesRegex(ValueError, "F159"):
            requirements(obj)
        report = requirements(obj, offline_model="fp_xh")
        self.assertEqual(report["modeled"], {"F159": 2})
        self.assertEqual(report["serial_ports"]["1"]["rx_start"], "DT0")
        self.assertEqual(report["serial_ports"]["2"]["rx_start"], "DT2048")
        self.assertEqual(report["serial_ports"]["1"]["rx_words"], 2048)
        rows = {r["address"]: r for r in report["items"]}
        self.assertEqual(rows["DT10"]["payload_start"], "DT11")
        self.assertEqual(rows["DT10"]["byte_count"], "DT3")
        self.assertEqual(rows["DT2048"]["writes"], 1)
        self.assertEqual(rows["R9038"]["kind"], "serial_state")
        self.assertFalse(rows["R9038"]["initial"])

    def test_send_positive_negative_and_busy(self):
        result = send()
        self.assertEqual(
            result["serial_events"],
            [
                dict(
                    cycle=1,
                    port="1",
                    action="send",
                    count=3,
                    payload_hex="414243",
                    terminator_requested=True,
                )
            ],
        )
        self.assertFalse(result["hardware_access"])
        self.assertEqual(result["final_dt"]["DT10"], 3)
        self.assertFalse(result["serial_state"]["1"]["tx_ready"])
        self.assertFalse(result["serial_state"]["1"]["rx_done"])
        negative = send(dt_values={"DT3": -2, "DT11": -1})
        self.assertFalse(negative["serial_events"][0]["terminator_requested"])
        self.assertEqual(negative["serial_events"][0]["payload_hex"], "FFFF")
        with self.assertRaisesRegex(ValueError, "发送中"):
            send(scans=[{}, {}])
        with self.assertRaisesRegex(ValueError, "没有待完成"):
            send(serial_inputs=[{"1": {"tx_complete": True}}])

    def test_explicit_completion_and_aliases_have_matching_scan_state(self):
        points = ["R913B", "R9039", "R913A", "R9038", "DT0", "DT1", "DT2"]
        args = dict(
            dt_values={"DT3": 2, "DT11": 0x4141, "DT1": 0, "DT2": 0x1200},
            points=points,
            scans=[{}, {"X0": False}, {}],
            serial_inputs=[{}, {}, {"1": {"tx_complete": True, "rx_hex": "F1FF03"}}],
        )
        copy = deepcopy(args)
        out = send(**args)
        self.assertEqual(args, copy)
        self.assertEqual(
            [list(r["values"].values()) for r in out["items"]],
            [[False] * 4 + [0, 0, 0x1200]] * 2 + [[True] * 4 + [3, -15, 0x1203]],
        )
        self.assertEqual([e["action"] for e in out["serial_events"]], ["send", "tx_complete", "receive"])
        self.assertEqual(out["items"][0]["writes"]["R9039"], 1)
        self.assertFalse(out["items"][2]["writes"]["R913B"])
        self.assertTrue(out["serial_state"]["1"]["rx_done"])

    def test_k0_preserves_payload_and_reopens_only_the_target_port(self):
        obj = sample(mtrn(2, True))
        res = trace_project(
            obj,
            dict(X0=True),
            dt_values={},
            offline_model="fp_xh",
            serial_inputs=[{"2": {"rx_hex": "ABCD"}, "1": {"rx_hex": "3031"}}],
            points=["R9142", "R9048", "R9143", "R9049", "DT2048", "DT2049", "R9038", "DT0", "DT1"],
        )
        self.assertEqual(
            list(res["items"][0]["values"].values()),
            [False, False, True, True, 0, -12885, True, 2, 0x3130],
        )
        self.assertEqual(res["serial_events"][-1]["action"], "clear_rx")
        self.assertNotIn("DT10", res["final_dt"])
        self.assertNotIn("payload_hex", res["serial_events"][-1])

    def test_pending_rx_is_never_overwritten_or_auto_acknowledged(self):
        inputs = dict(
            scans=[{"X0": False}, {}],
            serial_inputs=[{"1": {"rx_hex": "0000"}}, {"1": {"rx_hex": "2233"}}],
        )
        with self.assertRaisesRegex(ValueError, "尚未"):
            send(**inputs)
        with self.assertRaisesRegex(ValueError, "原高字节"):
            send(serial_inputs=[{"1": {"rx_hex": "01"}}])
        with self.assertRaisesRegex(ValueError, "发送数据"):
            send(dt_values={"DT3": 4, "DT11": 0})
        for n in (-32768, -2049, 2049):
            with self.subTest(n=n), self.assertRaisesRegex(ValueError, "H8000|2048"):
                send(dt_values={"DT3": n})

    def test_invalid_state_or_frame_stays_offline(self):
        for args in (
            dict(serial_inputs=[{"1": {"rx_hex": "0"}}]),
            dict(serial_inputs=[{"2": {"rx_hex": "zz"}}]),
            dict(serial_inputs=[{"1": {"tx_complete": 1}}]),
            dict(serial_inputs=[{"1": {"rx_hex": "AA" * 2049}}]),
            dict(serial_inputs=[{"1": {"port": "COM1"}}]),
            dict(serial_inputs=[{"4": {"rx_hex": "ab"}}]),
            dict(serial_inputs=[]),
            dict(serial_state={"1": {"tx_ready": 1}}),
            dict(bit_values={"X0": True, "R9038": True}),
        ):
            with self.subTest(args=str(args)[:80]), self.assertRaises(ValueError):
                send(**args)
        model = _prepare(dict(model="FP0R16", programs=[dict(name="Main", networks=[bit("X0", "R1")])]))[
            1
        ]
        with self.assertRaisesRegex(ValueError, "FP-XH"):
            trace_project(model, {"X0": True}, offline_model="fp_xh")
        with self.assertRaisesRegex(ValueError, "offline_model"):
            trace_project(native(bit("X0", "R1")), {"X0": True}, points=["R914B"])

    def test_send_can_be_resumed_with_a_user_supplied_response(self):
        first = send()
        kw = next_image(first, {"offline_model": "fp_xh"})
        self.assertIn("serial_state", kw)
        second = trace_project(
            sample(mtrn()),
            **kw,
            scans=[{"X0": False}],
            serial_inputs=[{"1": {"tx_complete": True, "rx_hex": "3031"}}],
            points=["DT0", "DT1", "R9038", "R9039"],
        )
        self.assertEqual(list(second["items"][0]["values"].values()), [2, 0x3130, True, True])
        self.assertEqual(first["serial_state"]["1"], dict(tx_ready=False, rx_done=False))


class LargeImageTests(unittest.TestCase):
    def test_one_past_legacy_limit_both_boundaries_and_sparse_continuation(self):
        obj = native(data("F11", "K1", "DT0", "DT256"))
        result = trace_project(
            obj, {"X0": True}, dt_values={"DT257": -13}, points=["DT0", "DT256", "DT257"]
        )
        self.assertEqual(result["dt_ranges"], [dict(start="DT0", end="DT256", value=1)])
        self.assertEqual(result["final_dt"], {"DT257": -13})
        self.assertEqual(list(result["items"][0]["writes"].values()), [1, 1, 0])
        kw = next_image(result, {})
        kw["dt_values"] = {"DT128": -7}
        held = trace_project(obj, **kw, scans=[{"X0": False}], points=["DT0", "DT128", "DT256"])
        self.assertEqual(list(held["items"][0]["values"].values()), [1, -7, 1])
        self.assertFalse(any(held["items"][0]["writes"].values()))

    def test_requirements_and_nested_overlap(self):
        obj = native(
            data("F11", "K1", "DT0", "DT19999"),
            data("F11", "K2", "DT900", "DT1900"),
            data("F0", "K3", "DT901"),
        )
        report = requirements(obj)
        self.assertEqual(report["modeled"], {"F11 range": 2})
        self.assertLess(report["total"], 10)
        out = trace_project(
            obj, {"X0": True}, dt_values={}, points=["DT899", "DT900", "DT901", "DT1900", "DT1901"]
        )
        self.assertEqual(list(out["items"][0]["values"].values()), [1, 2, 3, 2, 1])
        self.assertEqual(list(out["items"][0]["writes"].values()), [1, 2, 3, 2, 1])
        self.assertEqual(out["final_dt"], {"DT901": 3})
        self.assertEqual(len(out["dt_ranges"]), 3)
        continued = trace_project(obj, **next_image(out, {}), scans=[{"X0": False}])
        self.assertEqual(out["dt_ranges"], continued["dt_ranges"])
        self.assertEqual(out["final_dt"], continued["final_dt"])

    def test_invalid_and_overlapping_initial_ranges(self):
        obj = native(bit("X0", "R1"))
        interval = dict(start="DT0", end="DT300", value=4)
        for ranges in [
            [interval, interval],
            [interval | dict(value=True)],
            [interval | dict(end="DT65536")],
            [interval | dict(start="DT301")],
            [interval | dict(start="R1")],
            ["DT1"],
        ]:
            with self.subTest(ranges=ranges), self.assertRaises(ValueError):
                trace_project(obj, {"X0": True}, dt_ranges=ranges)

    def test_powered_write_budget_and_unpowered_holds(self):
        obj = native(data("F11", "K1", "DT0", "DT29999"))
        with self.assertRaisesRegex(ValueError, "131072"):
            trace_project(obj, {"X0": True}, dt_values={}, scans=[{}] * 5)
        out = trace_project(
            obj, {"X0": False}, dt_values={"DT2345": 21}, scans=[{}] * 10, points=["DT2345"]
        )
        self.assertEqual(out["items"][-1]["values"]["DT2345"], 21)
        self.assertNotIn("dt_ranges", out)
        with self.assertRaisesRegex(ValueError, "初值"):
            trace_project(obj, {"X0": False}, dt_values={}, points=["DT1"])

    def test_debug_no_commit_and_checkpoint_roundtrip(self):
        c = Controller()
        start = c.call(
            None,
            "load",
            spec=fill_spec(),
            network_range=[2, 3],
            bit_values={"X0": True},
            offline_model="fp_xh",
            serial_state={"3": {"tx_ready": False}},
        )
        init = start["state_sha256"]
        dbg = c.call(
            None, "debug", state_sha256=init, debug={"written_to": "DT23000"}, points=["DT23000"]
        )
        self.assertEqual(dbg["values"]["DT23000"], 7)
        self.assertEqual(dbg["event"]["network"], 2)
        self.assertEqual(c.token, init)
        first = c.call(None, "step", state_sha256=init, points=["DT23500", "R914B"])
        self.assertEqual(first["items"][0]["values"], dict(DT23500=9, R914B=False))
        with self.assertRaisesRegex(ValueError, "待完成"):
            c.call(None, "step", state_sha256=c.token, serial_inputs=[{"1": {"tx_complete": True}}])
        self.assertEqual(c.token, first["state_sha256"])
        c.call(
            None,
            "step",
            state_sha256=c.token,
            scans=[{"X0": False}],
            serial_inputs=[{"3": {"tx_complete": True}}],
        )
        snapshot = c.call(None, "checkpoint")["checkpoint"]
        dest = Controller()
        dest.call(None, "restore", checkpoint=snapshot)
        self.assertEqual(c.image, dest.image)
        self.assertTrue(dest.image["serial_state"]["3"]["tx_ready"])
        self.assertEqual(dest.image["network_range"], [2, 3])
        self.assertEqual(dest.call(None, "trace")["serial_events"][0]["action"], "tx_complete")


class OperandTests(unittest.TestCase):
    def test_index_pair_high_word_negative_zero_and_in_place_scan(self):
        mul = function(
            30, [(1, 21, 0), (100, 40, 8192), (12, 29, 0)], "F81E FA01 FB00 FA64 FC00 FA00 FACF"
        )
        obj = sample(mul)
        self.assertEqual(blockers(obj)["total"], 0)
        for n in (0, 1, -2, 3000, -32000):
            out = trace_project(obj, dict(X0=True), dt_values={"DT1": n}, points=["IC", "ID", "R900B"])
            v = out["items"][0]["values"]
            self.assertEqual((v["IC"] & 65535) + (v["ID"] << 16), n * 100)
            self.assertEqual(v["R900B"], n == 0)
            self.assertEqual(out["items"][0]["writes"], dict(IC=1, ID=1, R900B=1))

    def test_last_index_is_explicit_and_never_wraps_to_i0(self):
        obj = sample(
            function(
                30, [(1, 21, 0), (100, 40, 8192), (13, 29, 0)], "F81E FA01 FB00 FA64 FC00 FA00 FADF"
            )
        )
        with self.assertRaisesRegex(ValueError, "高字"):
            requirements(obj)
        out = trace_project(
            obj, dict(X0=True), dt_values={"DT1": -1000, "I0": 23}, offline_model="fp_xh"
        )
        e = out["items"][-1]
        self.assertTrue(e["assumed"])
        self.assertEqual(e["unmapped_high_word"], -2)
        self.assertEqual(e["product"], -100000)
        self.assertEqual(out["final_dt"], {"DT1": -1000, "ID": 31072, "I0": 23})

    def test_dgt_wrap_retains_untouched_digit(self):
        obj = sample(
            function(6, [(1, 21, 0), (0x22, 42, 8192), (3, 21, 0)], "F806 FA01 FB00 FA22 FD00 FA03 FB00")
        )
        self.assertEqual(blockers(obj)["total"], 1)
        out = trace_project(
            obj, {"X0": True}, dt_values={"DT1": 0x1234, "DT3": 0x5000}, offline_model="fp_xh"
        )
        self.assertEqual(out["final_dt"]["DT3"], 0x5412)
        self.assertTrue(out["items"][-1]["assumed"])
        self.assertEqual(out["items"][-1]["model"], "dgt_word_wrap")

    def test_isolated_range_keeps_coordinates_and_refuses_control_branches(self):
        obj = native(
            bit("X1", "R1"), dict(stages=["X0"], outputs=[timer(2, "K0", "TMX")]), dict(end_main=True)
        )
        for r in ([1], [0, 1], [1, 4], [True, 2], [2, 1], [2, 3]):
            with self.subTest(r=r), self.assertRaises(ValueError):
                requirements(obj, network_range=r, zero_timer_mode="immediate")
        out = compare_k0(
            obj, ["T2"], bit_values={"X0": True}, network_range=[2, 2], elapsed_ms=[0, 0], scans=[{}, {}]
        )
        self.assertEqual(out["network_range"], [2, 2])
        self.assertEqual([r["cycle"] for r in out["differences"]], [1])


class SubroutineTests(unittest.TestCase):
    def test_loop_visits_never_duplicate_elapsed_time(self):
        obj = native(
            dict(end_main=True),
            dict(sub=1),
            dict(label=1),
            bit("X1", "R1"),
            bit("X2", "R2"),
            dict(loop=1, counter="DT5", stages=["X0"]),
            {"return": True},
        )
        timer_net, edge_net = native(
            dict(stages=["X1"], outputs=[timer(8, "K1", "TMX")]), bit("↑R4", "R2")
        ).networks[0]
        obj.networks[0][3:5] = [timer_net, edge_net]
        with self.assertRaisesRegex(ValueError, "LOOP"):
            requirements(obj, subroutine=1)
        args = dict(
            subroutine=1,
            offline_model="fp_xh",
            bit_values=dict(X0=True, X1=True, R4=True),
            elapsed_ms=[40],
            dt_values=dict(DT5=3),
            edge_memory={"1/5/0": False},
        )
        out = trace_project(obj, **args)
        events = out["items"]
        self.assertEqual([e["delta_ms"] for e in events if e["mnemonic"] == "TMX"], [40, 0, 0])
        self.assertEqual([e["power"] for e in events if e["mnemonic"] == "ST↑"], [True, False, False])
        self.assertEqual(out["timer_state"]["T8"]["elapsed_ms"], 40)
        self.assertFalse(out["final_bits"]["T8"])
        self.assertEqual(sum(bool(e.get("repeated_visit")) for e in events), 2)
        resume = next_image(out, args)
        resume["dt_values"]["DT5"] = 3
        out = trace_project(obj, **resume, elapsed_ms=[60])
        self.assertTrue(out["final_bits"]["T8"])

    def test_unavailable_flag_can_only_be_skipped_when_power_is_known(self):
        first = (0, 1, 0, 0, 1, 0, 0x1111, 1, 0)
        flag = (device_address("R900B")[1], 1, 0, 2, 1, 0, 0x1111, 2, 1)
        coil = (1, 3, 0, 2, 1, 0, 0x1111, 1, 3)
        codes = basic(first, "ST") + basic(flag, "AN") + basic(coil, "OT")
        net = network(
            struct.pack(f">{len(codes)}H", *codes),
            CELL.pack(*first) + CELL.pack(*flag) + CELL.pack(*WIRE) * 7 + CELL.pack(*coil),
        )
        obj = sample(net)
        with self.assertRaisesRegex(ValueError, "运算标志"):
            trace_project(obj, {"X0": True})
        result = trace_project(obj, {"X0": False})
        self.assertFalse(result["final_bits"]["R1"])
        self.assertTrue(result["items"][1]["short_circuit"])
        self.assertNotIn("R900B", result["system_relays"])


class ToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_batch_and_body_use_range_image(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        service = create_server(Workspace([root], read_only=True))
        opts = dict(
            network_range=[2, 2],
            bit_values=dict(X0=True),
            dt_ranges=[dict(start="DT101", end="DT103", value=0)],
        )
        _, result = await service.call_tool(
            "inspect_gr7_batch",
            dict(
                spec=fill_spec(),
                offline_model="fp_xh",
                edits=[dict(operation="operand", name="M", number=2, offset=1, index=1, operand="K5")],
                points=["DT120"],
                **opts,
            ),
        )
        self.assertEqual(result["comparison"]["items"][0]["values"]["DT120"], dict(before=7, after=5))
        self.assertFalse(result["staged"])
        _, out = await service.call_tool(
            "inspect_gr7_program_body",
            dict(view="trace", networks=fill_spec()["programs"][0]["networks"], **opts),
        )
        self.assertEqual(out["dt_ranges"], [dict(start="DT100", end="DT24100", value=7)])

    async def test_real_server_tool_options(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        service = create_server(Workspace([root], read_only=True))
        _, result = await service.call_tool(
            "trace_gr7_program",
            dict(
                view="watch",
                spec=fill_spec(),
                network_range=[2, 3],
                bit_values={"X0": True},
                dt_ranges=[{"start": "DT50", "end": "DT51", "value": 1}],
                serial_inputs=[{"1": {"rx_hex": "FF01"}}],
                offline_model="fp_xh",
                points=["DT1", "DT50", "DT120", "R9038"],
            ),
        )
        self.assertEqual(result["items"][0]["values"], dict(DT1=511, DT50=1, DT120=7, R9038=True))
        self.assertEqual(result["network_range"], [2, 3])
        self.assertTrue(result["isolated"])
        self.assertFalse(result["hardware_access"])
