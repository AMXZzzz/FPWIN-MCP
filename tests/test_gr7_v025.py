"""FP-XH serial register packing, scan timing and structured cross-PB execution."""

import struct
import unittest
from copy import deepcopy

from fpwin_mcp import gr7_settings as cfg
from fpwin_mcp.fpx import Native
from fpwin_mcp.fpx_batch import apply_edits
from fpwin_mcp.fpx_defaults import MODELS, defaults
from fpwin_mcp.fpx_project import Block, _address_table, _assemble, _prepare, export_spec
from fpwin_mcp.fpx_trace import requirements, trace_project
from fpwin_mcp.gr7_timing import analyze


def spec(*rows, model="FP_XH_T", **settings):
    return dict(
        model=model,
        programs=[
            dict(name="Main", networks=list(rows) or [dict(stages=["X0"], outputs=[dict(coil="R0")])])
        ],
        **settings,
    )


def op(name, *args):
    return dict(stages=["X0"], outputs=[dict(function=name, operands=list(args))])


def sequence(*rows):
    profile = MODELS["FP_XH_T"]
    blocks = [
        Block.new(dict(name=f"Block{i}", networks=part), allow_processes=True)
        for i, part in enumerate(rows, 1)
    ]
    return Native(_assemble(profile, blocks, defaults(profile), _address_table({})))


class Registers(unittest.TestCase):
    def setUp(self):
        self.native = _prepare(spec())[1]
        self.data = cfg.payload(self.native)
        self.xh = self.native.profile

    def test_pro7_import_registers(self):
        # Synthetic A, checked with the Pro 7.7.5 importer. No FB or file backend needed.
        buf = bytearray(self.data)
        struct.pack_into(">6H", buf, 32 + 2 * 410, 0x0C0B, 0x0E0D, 0x2200, 0x0103, 0x2171, 0x4365)
        struct.pack_into(">4H", buf, 32 + 2 * 416, 8000, 20, 8100, 20)
        struct.pack_into(">2H", buf, 32 + 2 * 422, 8150, 20)
        values = cfg.ports(cfg.words(buf))
        self.assertEqual([p["station"] for p in values.values()], [11, 12, 13, 14])
        self.assertEqual([p["baud_rate"] for p in values.values()], [57600, 115200, 19200, 38400])
        self.assertEqual(values["COM0"]["parity"], "odd")
        self.assertTrue(cfg.PRESETS["ky_2_28"].items() <= values["COM1"].items())
        self.assertEqual(values["COM2"]["header"], "STX")
        self.assertEqual(values["COM2"]["terminator"], "ETX")
        self.assertIsNone(values["COM3"]["terminator"])
        self.assertEqual(cfg.issues(values), [])
        with self.assertRaises(ValueError):
            cfg.words(buf[1:])
        damaged = bytes(4) + buf[4:]
        with self.assertRaises(ValueError):
            cfg.words(damaged)

    def test_all_four_ports_isolated(self):
        for i, port in enumerate(cfg.PORTS):
            for baud in cfg.RATES:
                with self.subTest(port=port, baud=baud):
                    change = dict(
                        station=31 + i,
                        baud_rate=baud,
                        protocol="general_purpose",
                        parity="even",
                        data_bits=7,
                        stop_bits=2,
                        rx_start=128 + 40 * i,
                        rx_words=20,
                        header="STX",
                        terminator="CRLF",
                        rx_timeout_10us=400 + i,
                    )
                    new, report = cfg.configure(self.xh, self.data, {port: change})
                    numbers = cfg.words(new)
                    self.assertEqual(numbers[412], 2 << (4 * i))
                    self.assertEqual(numbers[413 + i // 2] >> (8 * (i % 2)) & 255, 0x5E)
                    self.assertEqual(numbers[424 + i], 400 + i)
                    self.assertEqual(numbers[(420, 416, 418, 422)[i]], 128 + 40 * i)
                    self.assertTrue(change.items() <= report["after"][port].items())
                    self.assertEqual(cfg.configure(self.xh, new, {port: change})[0], new)
                    self.assertEqual(new[: 32 + 410 * 2], self.data[: 32 + 410 * 2])
                    self.assertEqual(new[32 + 428 * 2 :], self.data[32 + 428 * 2 :])

    def test_minimum_patch_and_lossless_export(self):
        old = dict(
            protocol="general_purpose",
            header="STX",
            terminator="ETX",
            parity="none",
            baud_rate=9600,
            rx_start=8000,
            rx_words=20,
        )
        _, source, _ = _prepare(spec(serial_ports={"COM1": old}))
        mismatch = cfg.check_link(source, "COM1", {"station": 1}, "ky_2_28", 0, 10)
        self.assertEqual(mismatch["suggested_fields"], dict(protocol="MEWTOCOL-COM", baud_rate=115200))
        before = source.data
        fixed, log = apply_edits(
            source, [dict(operation="serial", serial_ports={"COM1": mismatch["suggested_fields"]})]
        )
        self.assertEqual(log["changed_sections"], [1])
        self.assertEqual(source.data, before)
        self.assertEqual([d["register"] for d in cfg.readback_delta(source, fixed)], [412, 413, 415])
        self.assertEqual(cfg.typed(fixed)["COM1"]["rx_start"], 8000)
        self.assertFalse(cfg.typed(fixed)["COM1"]["buffer_active"])
        self.assertEqual(cfg.typed(fixed)["COM1"]["format_hex"], "01")
        self.assertTrue(cfg.check_link(fixed, "COM1", None, "ky_2_28", 0, 10)["parameters_match"])
        self.assertEqual(cfg.inspect(source, True, 410, 18)["items"][-1]["register"], 427)
        self.assertEqual(cfg.inspect(source, True)["editable_fields"], [])
        self.assertTrue(export_spec(source)["matching_except_timestamps"])
        self.assertTrue(
            export_spec(_prepare(spec(serial_ports={"COM1": cfg.PRESETS["ky_2_28"]}))[1])[
                "matching_except_timestamps"
            ]
        )
        with self.assertRaises(ValueError):
            apply_edits(fixed, [dict(operation="serial", serial_ports={"COM1": {"baud_rate": 115200}})])

    def test_reject_bad_fields_unknown_models_and_conflicting_buffers(self):
        for port in (
            dict(station=True),
            dict(station=0),
            dict(baud_rate=9999),
            dict(raw=12),
            dict(rx_start=50),
            dict(protocol="Modbus RTU", data_bits=7),
            dict(protocol="general_purpose", rx_start=32764, rx_words=2),
            dict(protocol="general_purpose", rx_timeout_10us=-1),
            dict(stop_bits=3),
            dict(protocol="general_purpose", rx_words=0),
            dict(parity="parity"),
        ):
            with self.subTest(port=port), self.assertRaises(ValueError):
                cfg.configure(self.xh, self.data, {"COM1": port})
        line = dict(protocol="general_purpose", rx_start=1, rx_words=20)
        for bad in ({"COM4": line}, {"COM1": line, "COM2": line}, {}, None):
            with self.assertRaises(ValueError):
                cfg.configure(self.xh, self.data, bad)
        with self.assertRaises(ValueError):
            _prepare(spec(model="FP0R_C32CTT23", serial_ports={"COM1": line}))
        with self.assertRaises(ValueError):
            cfg.check_link(self.native, "COM1", {"baud_rate": 9600}, "ky_2_28", 0, 1)

    def test_text_and_four_mtrn_networks(self):
        rows = [
            op("F64", "H2", "DT100", "DT101"),
            op("F73", "DT100", "H2", "DT102"),
            op("F74", "DT102", "H4", "DT107"),
        ]
        rows += [op("F159", "DT100", "K0", f"K{i}") for i in range(4)]
        _, n, _ = _prepare(spec(*rows))
        self.assertTrue(export_spec(n)["matching_except_timestamps"])
        for port in cfg.PORTS:
            result = cfg.check_link(n, port, None, None, 0, 10)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["warnings"][0]["code"], "f159_mode")
            self.assertIsNone(result["parameters_match"])
        for bad in [
            op("F159", "DT100", "K1", "K1"),
            op("F159", "DT0", "K0", "K4"),
            op("F74", "DT1", "H3", "DT2"),
        ]:
            with self.assertRaises(ValueError):
                _prepare(spec(bad))
        with self.assertRaises(ValueError):
            _prepare(spec(rows[-1], model="FP0R16"))

    def test_indexed_f64_preserves_prefix_and_uses_runtime_index(self):
        n = _prepare(spec(op("F64", "H2", "I8DT99", "ICDT200")))[1]
        edit = dict(operation="operand", name="Main", number=1, offset=1, index=2, operand="I8DT100")
        patched, _ = apply_edits(n, [edit])
        self.assertTrue(export_spec(patched)["matching_except_timestamps"])
        for offset in (0, 1):
            result = trace_project(
                patched,
                bit_values=dict(X0=True),
                points=["R900B"],
                dt_values=dict(I8=offset, IC=2, DT100=0x41, DT101=0x42, DT202=0x42),
            )
            self.assertEqual(result["items"][0]["values"]["R900B"], bool(offset))
        for invalid in ("I9DT100", "ICDT100", "DT100"):
            with self.assertRaises(ValueError):
                apply_edits(n, [edit | dict(operand=invalid)])

    def test_f95_moves_destination_without_touching_literal_or_string_index(self):
        from fpwin_mcp.fpx_instructions import decode
        from tests.test_gr7_indexed23 import function

        raw = "F85F FD41 FD42 " + "FD20 " * 10 + "FA14 FB00"
        net = function(95, [(7, 11, 0), (20, 21, 0)], raw)
        block = Block.new(dict(name="Main"))
        block.records = [(net.words, net.image[12:], 0x200)]
        n = Native(_assemble(self.xh, [block], defaults(self.xh), _address_table({})))
        edit = dict(operation="operand", name="Main", number=1, offset=1, index=2, operand="DT120")
        result, _ = apply_edits(n, [edit])
        old, new = (p.select("Main", 1) for p in (n, result))
        self.assertEqual(old.words[:-4], new.words[:-4])
        self.assertEqual(old.image[:-20], new.image[:-20])
        parsed = decode(new)[-1]
        self.assertEqual(parsed["operands"], ["MAB" + " " * 10, "DT120"])
        self.assertEqual(parsed["string_index"], 7)
        for change in (dict(index=1), dict(operand="DT32760")):
            with self.assertRaises(ValueError):
                apply_edits(n, [edit | change])

    def test_fixed_operand_patches_round_trip_and_reject_invalid_controls(self):
        rows = [
            op("F64", "H2", "DT100", "DT101"),
            op("F73", "DT100", "H2", "DT102"),
            op("F74", "DT102", "H4", "DT107"),
            op("F159", "DT100", "K0", "K1"),
            op("F159", "DT100", "DT120", "K2"),
        ]
        n = _prepare(spec(*rows))[1]

        def patch(no, i, value):
            return dict(operation="operand", name="Main", number=no, offset=1, index=i, operand=value)

        edits = [
            patch(1, 1, "H3"),
            patch(2, 3, "DT210"),
            patch(3, 2, "H6"),
            patch(4, 3, "K3"),
            patch(5, 2, "DT121"),
        ]
        q, log = apply_edits(n, edits)
        self.assertEqual(log["changed_sections"], [3, 40])
        self.assertEqual(cfg.check_link(q, "COM3", None, None, 0, 5)["total"], 1)
        self.assertEqual(cfg.check_link(q, "COM1", None, None, 0, 5)["total"], 0)
        self.assertTrue(export_spec(q)["matching_except_timestamps"])
        for edit in [
            patch(1, 1, "H0"),
            patch(2, 2, "H5"),
            patch(3, 2, "H3"),
            patch(4, 2, "K1"),
            patch(4, 3, "K4"),
        ]:
            with self.assertRaises(ValueError):
                apply_edits(n, [edit])

    def test_hold_area_boundaries_and_export(self):
        retention = dict(timer_counter_start=1012, wr_start=480, dt_start=32000)
        new, audit = cfg.configure_retention(self.xh, self.data, retention)
        self.assertEqual(cfg.words(new)[5:9], [1008, 1012, 480, 32000])
        self.assertEqual(
            audit["affected"][0],
            dict(field="timer_counter_start", first=1008, last=1011, change="becomes_non_hold"),
        )
        self.assertEqual(audit["affected"][1]["change"], "becomes_hold")
        n, log = apply_edits(self.native, [dict(operation="retention", retention=retention)])
        self.assertEqual(cfg.payload(n), new)
        self.assertEqual(log["changed_sections"], [1])
        self.assertEqual(cfg.inspect(n, True)["editable_retention"], {})
        mixed = _prepare(spec(retention=retention, serial_ports={"COM1": dict(station=5)}))[1]
        self.assertEqual(export_spec(mixed)["spec"]["retention"], retention)
        self.assertEqual(cfg.inspect(mixed, False)["counter_start"], 1008)
        cfg.configure_retention(
            self.xh, self.data, dict(timer_counter_start=1024, wr_start=512, dt_start=32765)
        )
        for bad in (
            dict(wr_start=True),
            dict(timer_counter_start=1025),
            dict(wr_start=513),
            dict(dt_start=32766),
            dict(dt_start=-1),
            dict(counter_start=0),
            {},
        ):
            with self.assertRaises(ValueError):
                cfg.configure_retention(self.xh, self.data, bad)
        with self.assertRaises(ValueError):
            _prepare(spec(model="FP0R16", retention=retention))

    def test_subroutine_reference_and_executed_branches(self):
        n = sequence(
            [
                dict(stages=["R1", "R2"], call=5),
                dict(end_main=True),
                dict(sub=5),
                op("F159", "DT100", "K0", "K1"),
                {"return": True},
            ]
        )
        links = cfg.check_link(n, "COM1", None, None, 0, 1)
        self.assertEqual(links["items"][0]["subroutine"], "5")
        site = links["direct_callers"]["5"]["sites"][0]
        self.assertEqual([r["operands"] for r in site["condition"]], [["R1"], ["R2"]])
        for gate in (True, False):
            inp = dict(bit_values=dict(R1=gate, R2=True, X0=True), dt_values={}, offline_model="fp_xh")
            case = analyze(n, ["X0"], inp)["cases"][0]
            self.assertEqual(case["f159_powered"], int(gate))
            self.assertEqual(case["activity"][0]["first_powered_cycle"], 1 if gate else None)
            self.assertEqual(case["activity_sites"], 2 if gate else 1)

    def test_com0_com3_receive_ack(self):
        n = _prepare(spec(*[op("F159", "DT100", "K0", port) for port in ("K0", "K3")]))[1]
        result = trace_project(
            n,
            bit_values={"X0": True},
            dt_values={},
            offline_model="fp_xh",
            serial_inputs=[{"0": {"rx_hex": "4142"}, "3": {"rx_hex": "4344"}}],
            points=["DT4096", "DT4097", "DT6144", "DT6145", "R9132", "R903E", "R914A"],
        )
        self.assertEqual(
            result["items"][0]["values"],
            dict(
                DT4096=0, DT4097=0x4241, DT6144=0, DT6145=0x4443, R9132=False, R903E=False, R914A=False
            ),
        )


class Timing(unittest.TestCase):
    def test_arrival(self):
        n = _prepare(spec(dict(stages=["X1", "R1"], outputs=[dict(mode="SET", coil="R2")])))[1]
        inp = dict(bit_values={"R2": False}, scans=[{"X1": False}, {"X1": True}])
        before = deepcopy(inp)
        r = analyze(n, ["R2"], inp, pulse="R1", starts=[1, 2])
        self.assertEqual(inp, before)
        self.assertEqual(r["final_sensitive_points"], ["R2"])
        self.assertEqual(r["cases"][1]["first_difference"], {"R2": 2})
        self.assertFalse(r["cases"][0]["final"]["R2"])
        self.assertEqual(r["cases"][1]["pulse_high_contact_reads"], 1)
        self.assertFalse(r["hardware_access"])
        for bad in [
            dict(starts=[1, 1]),
            dict(starts=[2], width=2),
            dict(starts=[3]),
            dict(starts=[1], external_inputs=[{"R1": True}, {}]),
        ]:
            with self.assertRaises(ValueError):
                analyze(n, ["R2"], inp, pulse="R1", **bad)
        for frame in [{"Y1": True}, {"R9000": False}, {"R1": 1}, {"X1": True}, {"DT1": False}]:
            with self.assertRaises(ValueError):
                analyze(n, ["R2"], inp, external_inputs=[frame, {}])

    def test_overwritten_in_later_pb(self):
        n = sequence(*[[dict(stages=["X0"], outputs=[dict(mode=k, coil="R1")])] for k in ("SET", "RST")])
        r = analyze(
            n, ["R1", "DT5"], dict(bit_values={"X0": True}, dt_values={}), external_inputs=[{"DT5": 85}]
        )
        c = r["cases"][0]
        self.assertEqual(c["final"], {"R1": False, "DT5": 85})
        self.assertEqual(c["overwrite_count"], 1)
        self.assertEqual([c["overwrites"][0][k]["pb"] for k in ("earlier", "later")], [1, 2])

    def test_cross_block_and_missing_target(self):
        n = sequence(
            [dict(stages=["X0"], next_process=12), dict(process=12, coil="R12")],
            [dict(stages=["X1"], next_process=90), dict(end_processes=True)],
        )
        with self.assertRaises(ValueError):
            requirements(n)
        self.assertEqual(requirements(n, offline_model="fp_xh")["unresolved_steps"], [90])
        kw = dict(offline_model="fp_xh", points=["R12"])
        r = trace_project(n, bit_values=dict(X0=True, X1=False, R12=False), **kw)
        self.assertEqual(r["unresolved_steps"], [90])
        self.assertTrue(r["items"][0]["values"]["R12"])
        with self.assertRaisesRegex(ValueError, "NSTL 90"):
            trace_project(n, bit_values=dict(X0=True, X1=True, R12=False), **kw)

    def test_step_calls_subroutine_and_returns(self):
        n = sequence(
            [
                dict(stages=["X0"], next_process=12),
                dict(process=12, coil="R12"),
                dict(stages=["X1"], call=5),
                dict(contacts=["R5"], coil="R6"),
                dict(end_processes=True),
                dict(end_main=True),
                dict(sub=5),
                dict(stages=["X2"], outputs=[dict(coil="R5")]),
                {"return": True},
            ]
        )
        bits = dict(X0=True, X1=True, X2=True, R5=False, R6=False, R12=False)
        with self.assertRaises(ValueError):
            trace_project(n, bit_values=bits)
        result = trace_project(n, bit_values=bits, points=["R6"], offline_model="fp_xh")
        self.assertTrue(result["items"][0]["values"]["R6"])
