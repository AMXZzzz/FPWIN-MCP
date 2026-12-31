"""Synthetic FP-XH instruction, drawing, execution and SUB regressions."""

import struct
import unittest
from dataclasses import replace

from fpwin_mcp.fpx import CELL
from fpwin_mcp.fpx_instructions import decode, field, matches, operand_code
from fpwin_mcp.fpx_layout import compile_layout, describe_layout
from fpwin_mcp.fpx_parallel import WIRE
from fpwin_mcp.fpx_trace import blockers, requirements, trace_project
from fpwin_mcp.fpx_words import resolve_relay
from tests.test_gr7_inline_timers import native
from tests.test_gr7_native import fields, network


def function(code, args, stream):
    raw = bytes.fromhex(stream)
    cells = [(code, 32, 31, 0), *((v, 32, d, f) for v, d, f in args)]
    grid = bytearray(fields(9, cells, len(raw) // 2)[: len(cells) * CELL.size])
    struct.pack_into(">H", grid, 18, 1)
    return network(
        bytes.fromhex("B800") + raw,
        CELL.pack(0, 1, 0, 0, 1, 0, 0x1111, 1, 0) + CELL.pack(*WIRE) * (9 - len(cells)) + grid,
    )


def sample(*nets):
    obj = native(dict(contacts=["R1"], coil="R0"))
    obj.networks = [list(nets)]
    return obj


class IndexedBlocks(unittest.TestCase):
    def exact(self, net):
        ops = decode(net)
        self.assertTrue(matches(net, ops))
        self.assertEqual(compile_layout(describe_layout(net))[:2], (net.words, net.image[12:]))
        return ops[-1]

    def test_register_grammar_and_indexed_prefixes(self):
        for i, pair in enumerate(
            (
                "FBFB",
                "FCFB",
                "FAD9",
                "FBD9",
                "FCD9",
                "FDD9",
                "D8FB",
                "D8D9",
                "D9FB",
                "D9D9",
                "DAFB",
                "DAD9",
                "DBFB",
                "DBD9",
            )
        ):
            name = f"I{i:X}"
            self.assertEqual(field(i, 29, 0), name)
            self.assertEqual(operand_code(i, 29, 0), [0xFA00, 0xFA0F + (i << 4)])
            self.assertEqual(
                operand_code(258, 21, 256 + i * 16), [int(pair[:2] + "02", 16), int(pair[2:] + "01", 16)]
            )
            obj = native(
                dict(stages=["X0"], outputs=[dict(function="F0", operands=["K5", name + "DT10"])])
            )
            out = trace_project(obj, {"X0": True}, dt_values={name: -2})
            self.assertEqual(out["final_dt"]["DT8"], 5)
        self.assertIsNone(operand_code(14, 29, 0))
        self.assertIsNone(operand_code(2, 21, 0x1E0))

    def test_indexed_high_byte_comparison_and_byte_preservation(self):
        compare = function(
            64, [(0x1001, 42, 8192), (2, 21, 0), (5, 21, 0x1C0)], "F840 FA01 FD10 FA02 FB00 DB05 FB00"
        )
        convert = function(
            74, [(2, 21, 0), (2, 42, 8192), (4, 21, 0)], "F84A FA02 FB00 FA02 FD00 FA04 FB00"
        )
        args = dict(IC=1, DT2=0x3231, DT4=0x5400, DT6=0x3100)
        a = trace_project(sample(compare), dict(X0=True), dt_values=args, points=["R900B"])
        self.assertTrue(a["items"][0]["values"]["R900B"])
        b = trace_project(sample(convert), dict(X0=True), dt_values=args)
        self.assertEqual(b["final_dt"]["DT4"], 0x5412)

    def test_digit_overrun_is_visible_but_not_simulated(self):
        net = function(
            6, [(1, 21, 0), (0x22, 42, 8192), (3, 21, 0)], "F806 FA01 FB00 FA22 FD00 FA03 FB00"
        )
        op = self.exact(net)
        self.assertTrue(op["execution_limit"])
        self.assertFalse(op["fields"])
        with self.assertRaisesRegex(ValueError, "F6"):
            trace_project(sample(net), dict(X0=True), dt_values=dict(DT1=4, DT3=0))

    def test_ascending_and_descending_overlap_copy_from_original_buffer(self):
        for start, dest in ((1, 0), (0, 1)):
            args = [(n, 21, 0) for n in (start, start + 2, dest)]
            f = function(10, args, "F80A " + " ".join(f"FA{n:02X} FB00" for n, _, _ in args))
            self.exact(f)
            dt = {f"DT{i}": i + 42 for i in range(4)}
            out = trace_project(sample(f), dict(X0=True), dt_values=dt)
            self.assertEqual(
                [out["final_dt"][f"DT{dest + i}"] for i in range(3)], [42 + start + i for i in range(3)]
            )

    def test_index_contacts_and_set_never_become_direct(self):
        contact = network(
            bytes.fromhex("E8CF A91F C901"),
            CELL.pack(31, 1, 0, 2, 1, 0x1C0, 0x1111, 2, 0)
            + CELL.pack(*WIRE) * 8
            + CELL.pack(1, 3, 0, 2, 1, 0, 0x1111, 1, 2),
        )
        self.exact(contact)
        self.assertEqual(decode(contact)[0]["operands"], ["ICR1F"])
        result = trace_project(sample(contact), dict(R20=True), dt_values=dict(IC=1))
        self.assertTrue(result["final_bits"]["R1"])
        corrupted = replace(contact, words=bytes.fromhex("E8DF") + contact.words[2:])
        self.assertIsNone(decode(corrupted)[0]["mnemonic"])
        output = network(
            bytes.fromhex("B800 F8EE D810 FC40"),
            CELL.pack(0, 1, 0, 0, 1, 0, 0x1111, 1, 0)
            + CELL.pack(*WIRE) * 8
            + CELL.pack(16, 2, 0, 2, 1, 0x160, 0x1111, 3, 1),
        )
        self.assertEqual(self.exact(output)["operands"], ["I6R10"])
        self.assertEqual(
            trace_project(sample(output), dict(X0=True), dt_values=dict(I6=-1))["final_bits"]["RF"], True
        )
        with self.assertRaises(ValueError):
            resolve_relay("ICR0", {"IC": -1})

    def test_negative_double_and_indexed_block_transfer(self):
        minus = function(1, [(2**64 - 1, 40, 0x4000), (60, 21, 0)], "F801 FAFF FCFF FAFF FCFF FA3C FB00")
        self.assertEqual(self.exact(minus)["operands"][0], "K-1")
        move = function(
            10, [(0, 21, 0x1C0), (2, 21, 0x1C0), (3, 21, 0)], "F80A DB00 FB00 DB02 FB00 FA03 FB00"
        )
        self.exact(move)
        result = trace_project(
            sample(minus, move), dict(X0=True), dt_values=dict(IC=2, DT2=5, DT3=6, DT4=7)
        )
        self.assertEqual([result["final_dt"][f"DT{i}"] for i in (3, 4, 5, 60, 61)], [5, 6, 7, -1, -1])

    def test_indexed_fill_and_conversion(self):
        fill = function(
            11, [(3, 40, 8192), (10, 21, 0x1D0), (11, 21, 0x1D0)], "F80B FA03 FC00 DB0A D900 DB0B D900"
        )
        to_index = function(81, [(2, 21, 0), (13, 29, 0)], "F851 FA02 FB00 FA00 FADF")
        self.exact(fill)
        self.exact(to_index)
        out = trace_project(sample(to_index, fill), dict(X0=True), dt_values=dict(DT2=0x14))
        self.assertEqual([out["final_dt"][name] for name in ("ID", "DT24", "DT25")], [14, 3, 3])

    def test_literal_has_exact_twelve_bytes_and_independent_grid_index(self):
        raw = "F85F FD41 FD42 " + "FD20 " * 10 + "FA14 FB00"
        net = function(95, [(7, 11, 0), (20, 21, 0)], raw)
        op = self.exact(net)
        self.assertEqual((op["string_index"], op["ascii_literal"]), (7, "AB" + " " * 10))
        out = trace_project(sample(net), dict(X0=True), dt_values={})
        self.assertEqual([out["final_dt"][f"DT{i}"] for i in range(20, 26)], [0x4241] + [0x2020] * 5)
        for bad in ("FC41", "FD80"):
            self.assertEqual(
                decode(function(95, [(7, 11, 0), (20, 21, 0)], raw.replace("FD41", bad)))[-1]["source"],
                "raw",
            )

    def test_decimal_ascii_and_comparison_flag(self):
        a = function(73, [(0, 21, 0), (2, 42, 8192), (2, 21, 0)], "F849 FA00 FB00 FA02 FD00 FA02 FB00")
        b = function(74, [(2, 21, 0), (4, 42, 8192), (4, 21, 0)], "F84A FA02 FB00 FA04 FD00 FA04 FB00")
        c = function(
            64, [(2, 42, 8192), (0, 21, 0), (4, 21, 0x1C0)], "F840 FA02 FD00 FA00 FB00 DB04 FB00"
        )
        for net in (a, b, c):
            self.exact(net)
        obj = sample(a, b, c)
        out = trace_project(
            obj, dict(X0=True), dt_values=dict(IC=0, DT0=0x1234), points=["DT2", "DT3", "DT4", "R900B"]
        )
        self.assertEqual(list(out["items"][0]["values"].values()), [0x3433, 0x3231, 0x1234, True])
        with self.assertRaisesRegex(ValueError, "BCD"):
            trace_project(obj, dict(X0=True), dt_values=dict(IC=0, DT0=0x1A34))

    def test_communication_instruction_rebuilds_without_fake_response(self):
        net = function(
            159, [(0, 21, 0), (1, 21, 0), (2, 40, 8192)], "F89F FA00 FB00 FA01 FB00 FA02 FC00"
        )
        self.assertEqual(self.exact(net)["port"], 2)
        self.assertEqual(blockers(sample(net))["items"][0]["mnemonic"], "F159")
        with self.assertRaisesRegex(ValueError, "F159"):
            trace_project(sample(net), dict(X0=True), dt_values=dict(DT0=1, DT1=0))

    def test_nested_subroutine_entry_and_original_coordinates(self):
        obj = native(
            dict(stages=["X0"], call=2),
            dict(end_main=True),
            dict(sub=1),
            dict(stages=["X1"], outputs=[dict(coil="R1")]),
            {"return": True},
            dict(sub=2),
            dict(stages=["X2"], call=1),
            dict(stages=["X3"], outputs=[dict(coil="R2")]),
            {"return": True},
        )
        obj.networks[0] = obj.networks[0][2:]
        kw = dict(programs=["#1"], subroutine=2)
        self.assertEqual(requirements(obj, **kw)["subroutine"], 2)
        for call in (False, True):
            out = trace_project(obj, dict(X1=True, X2=call, X3=True, R1=False), **kw)
            self.assertEqual(out["final_bits"]["R1"], call)
            self.assertTrue(out["final_bits"]["R2"])
            self.assertTrue(out["items"][-1]["isolated_return"])
            self.assertEqual(out["items"][-1]["network"], 7)
        with self.assertRaisesRegex(ValueError, "ED"):
            requirements(obj)
