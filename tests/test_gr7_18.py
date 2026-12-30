"""Offline GR7 instruction/grid tests with synthetic program words and drawings."""

import struct
import unittest
from unittest.mock import patch

from fpwin_mcp import gr7_ladder
from fpwin_mcp.fpx import CELL, Native
from fpwin_mcp.fpx_instructions import READ_FUNCTIONS, assemble, decode, flow, matches
from fpwin_mcp.fpx_parallel import WIRE, compile_parallel, recover
from fpwin_mcp.project import Project
from tests.samples import GR_BODY, native, plain_fpx
from tests.test_gr7_native import LOC, fields, move, network

CMP = dict(compare=">=", bits=16, left="DT17", right="DT34")
CMP32 = dict(compare="<", bits=32, left="DT2", right="K65537")
TIMER = dict(mode="TMX", timer="T801", preset="K31")
MOVE = dict(function="F0", operands=["K10", "DT2"])
ADD = dict(function="F22", operands=["DT10", "K2", "DT12"])
MIXED = ["R0", [[CMP], ["R1", "/R2"], [CMP32]]]
OUTPUTS = [
    dict(TIMER, contacts=[[["R3"], ["R4"]]]),
    dict(contacts=["R5"], branches=[MOVE, ADD]),
    dict(coil="R20", mode="SET"),
]


class BranchTests(unittest.TestCase):
    def assert_recovered(self, stages, outputs):
        words, grid = compile_parallel(stages, outputs)
        net = network(words, grid)
        tree = recover(net)
        self.assertEqual(tree["stages"], stages)
        self.assertEqual(compile_parallel(**tree), (words, grid))
        ops = decode(net)
        for item in ops:
            del item["words"]
        self.assertEqual(assemble(net.image, ops), words)
        return net

    def test_known_comparison_move_and_timer_layouts(self):
        words, grid = compile_parallel([CMP], [MOVE])
        first = fields(12, [(17, 0, 21, 0), (0, 16, 4, 0), (34, 0, 21, 0)], 5)
        second = bytearray(move()[1][:60])
        struct.pack_into(">H", second, 18, 5)
        self.assertEqual(words, bytes.fromhex("f8cc fa11 fb00 fa22 fb00") + move()[0])
        self.assertEqual(grid, first[:60] + CELL.pack(*WIRE) * 4 + second)
        net = self.assert_recovered(["R0"], [TIMER])
        self.assertEqual(net.words.hex(" ", 2), "a900 fffc dd21 fa1f fc00")
        self.assertEqual([r["column"] for r in net.rows(False)], [1, 9, 10])

    def test_all_compare_modes(self):
        for bits in (16, 32):
            for i, symbol in enumerate(("=", "<>", ">", ">=", "<", "<=")):
                stage = dict(CMP, bits=bits, compare=symbol)
                base = 0xF8C9 + i + (6 if bits == 32 else 0)
                for logic, prefix, stages in [
                    ("ST", base, [stage]),
                    ("AN", base + 12, ["R1", stage]),
                    ("OR", base + 24, [[["R1"], [stage]]]),
                ]:
                    with self.subTest(bits=bits, symbol=symbol, logic=logic):
                        net = self.assert_recovered(stages, [MOVE])
                        item = next(op for op in decode(net) if op["mnemonic"] == "CMP")
                        self.assertEqual((item["logic"], item["words"][0]), (logic, f"{prefix:04X}"))
                        self.assertEqual(len(item["words"]), 5 if bits == 16 else 9)

    def test_mixed_nested_branch_power(self):
        net = self.assert_recovered(MIXED, OUTPUTS)
        ops = decode(net)
        graph = flow(ops)
        by_offset = {item["offset"]: item for item in ops}
        self.assertEqual(
            [by_offset[o["offset"]]["mnemonic"] for o in graph["outputs"]],
            ["TMX", "F0", "F22", "SET"],
        )
        self.assertEqual(
            [op["mnemonic"] for op in ops if op["source"] == "inferred_stack"],
            ["ORS", "ANS", "PSHS", "ANS", "RDS", "POPS"],
        )
        # Treat the two comparisons as independent truth values.
        for mask in range(256):
            bits = [bool(mask & (1 << i)) for i in range(8)]
            power = {}
            for node in graph["nodes"]:
                pos = node["offset"]
                values = [power[i] for i in node["inputs"]]
                item = by_offset[pos]
                if item["mnemonic"] == "CMP":
                    values.append(bits[6 if item["bits"] == 16 else 7])
                elif item["operands"]:
                    bit = bits[int(item["operands"][0][1:])]
                    values.append(not bit if item["mnemonic"].endswith("/") else bit)
                power[pos] = any(values) if node["join"] == "OR" else all(values)
            a, b, c, d, e, f, g, h = bits
            common = a and (g or (b and not c) or h)
            self.assertEqual(
                [power[o["condition"]] for o in graph["outputs"]],
                [common and (d or e), common and f, common and f, common],
            )

    def test_function_destinations_and_widths(self):
        for name, args, size in [
            ("F0", ["HFF", "DT1"], 5),
            ("F1", ["H1234ABCD", "DT1"], 7),
            ("F20", ["DT1", "DT2"], 5),
            ("F22", ["K20", "DT2", "DT3"], 7),
            ("F23", ["K65536", "DT2", "DT3"], 11),
            ("F25", ["K17", "DT1"], 5),
            ("F27", ["DT1", "DT2", "DT3"], 7),
            ("F28", ["DT1", "H12345678", "DT3"], 11),
            ("F35", ["DT5"], 3),
            ("F36", ["DT6"], 3),
        ]:
            with self.subTest(name=name):
                net = self.assert_recovered(["R0"], [dict(function=name, operands=args)])
                op = decode(net)[1]
                self.assertEqual((op["mnemonic"], op["operands"]), (name, args))
                self.assertEqual((len(op["words"]), op["column"]), (size, 10 - len(args)))
        for mode, base in [("TMX", 100), ("TMY", 1000), ("TMR", 10)]:
            timer = dict(timer="T3", mode=mode, preset="DT1")
            net = self.assert_recovered(["R0"], [timer])
            self.assertEqual(decode(net)[1]["time_base_ms"], base)

    def test_invalid_mixed_layouts(self):
        for stages, outputs in [
            ([dict(CMP, compare="!=")], [MOVE]),
            ([dict(CMP, bits=8)], [MOVE]),
            ([dict(CMP, left="K65536")], [MOVE]),
            ([dict(CMP32, right="H100000000")], [MOVE]),
            ([dict(CMP, typo=True)], [MOVE]),
            ([CMP, CMP32, CMP], [TIMER]),
            ([CMP, CMP32, "R0"], [ADD]),
            (["R0"], [dict(MOVE, operands=["K12", "K13"])]),
            (["R0"], [dict(MOVE, operands=["K1"])]),
            (["R0"], [dict(function="F57", operands=["K1"])]),
            (["R0"], [dict(function="F105", operands=["K1"])]),
            (["R0"], [dict(TIMER, timer="T1024")]),
            (["R0"], [dict(TIMER, mode="unknown")]),
            (["R0"], [dict(TIMER, preset="H2")]),
            (["R0"], [dict(TIMER, coil="R0")]),
        ]:
            with self.subTest(stages=stages, outputs=outputs), self.assertRaises(ValueError):
                compile_parallel(stages, outputs)


class LocalEditTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch("fpwin_mcp.fpx_codec.transform", side_effect=lambda data, encode=False: data)
        )
        self.blank = Native(plain_fpx())

    def staged(self, stages, outputs):
        _, doc, _ = self.blank.edit("parallel", **LOC, stages=stages, outputs=outputs)
        return doc

    def test_relocate_multiline_program_and_preserve_following_network(self):
        doc = self.staged(MIXED, OUTPUTS)
        _, original, _ = doc.edit("copy", name="#1", source_number=1, number=2)
        before = original.select("#1", 1)
        raw, _, _ = original.set_device("#1", 1, 1, 1, "R2001")
        grown = Native.open(raw)
        changed = grown.select("#1", 1)
        self.assertEqual(recover(changed)["stages"][0], "R2001")
        self.assertEqual(grown.select("#1", 2).start, before.count + 1)
        self.assertEqual(grown.select("#1", 2).words, before.words)
        self.assertEqual(grown.select("#1", 2).image[6:], before.image[6:])
        self.assertEqual(
            [r["offset"] + 1 for r in decode(before)[1:]], [r["offset"] for r in decode(changed)[1:]]
        )
        raw, _, _ = grown.set_device("#1", 1, 1, 1, "R0")
        self.assertEqual(Native.open(raw).snapshot(), original.snapshot())

    def test_edge_latch_timer_and_link_replacements(self):
        for stages, output, col, replacement in [
            (["↑R1"], dict(coil="R1"), 1, "R999F"),
            (["↓R2001"], dict(coil="R1"), 1, "R1"),
            (["T3"], dict(coil="R1"), 1, "T801"),
            (["L1"], dict(coil="L0"), 1, "L40"),
            (["L1"], dict(coil="L0"), 10, "L2"),
            (["R1"], dict(coil="Y2", mode="SET"), 10, "Y5"),
            (["R1"], dict(coil="R3", mode="RST"), 10, "R511F"),
            (["R1"], dict(coil="R3"), 10, "R511F"),
        ]:
            with self.subTest(stages=stages, output=output, col=col):
                doc = self.staged(stages, [output])
                self.assertTrue(all(r["editable"] for r in doc.network("#1", 1, False)[1]))
                raw, _, result = doc.set_device("#1", 1, 1, col, replacement)
                saved = Native.open(raw)
                net = saved.select("#1", 1)
                self.assertIsNotNone(recover(net))
                self.assertEqual(result["after"], replacement)
                self.assertEqual(decode(net)[int(col == 10)]["operands"], [replacement])
        with self.assertRaises(ValueError):
            doc.set_device("#1", 1, 1, 10, "R5120")

    def test_overlap_in_middle_of_latch_and_opcode_mismatch(self):
        words, grid = compile_parallel(["R1"], [dict(coil="R2", mode="SET")])
        damaged = bytearray(grid)
        struct.pack_into(">HH", damaged, CELL.size + 16, 1, 2)
        for code, cells in [(words, damaged), (words[:-1] + b"\x00", grid)]:
            _, doc = self.blank.edit_network("#1", 1, code, bytes(cells))
            self.assertFalse(doc.network("#1", 1, False)[1][-1]["editable"])
            with self.assertRaises(ValueError):
                doc.set_device("#1", 1, 1, 10, "R3")

    def test_unknown_instruction_preserved_only_during_fixed_width_device_change(self):
        words, grid = compile_parallel(["R1"], [MOVE])
        unknown = words[:2] + bytes.fromhex("dead") + words[4:]
        _, doc = self.blank.edit_network("#1", 1, unknown, grid)
        raw, _, _ = doc.set_device("#1", 1, 1, 1, "R3")
        net = Native.open(raw).select("#1", 1)
        self.assertEqual(net.words[2:], unknown[2:])
        self.assertEqual(net.image[12 + CELL.size :], grid[CELL.size :])
        self.assertEqual(decode(net)[1]["source"], "raw")
        self.assertIsNone(recover(net))
        with self.assertRaises(ValueError):
            doc.set_device("#1", 1, 1, 1, "R2001")
        with self.assertRaises(ValueError):
            doc.edit("parallel", **LOC, stages=["R2"], outputs=[TIMER])
        with self.assertRaises(ValueError):
            doc.edit("operand", **LOC, offset=1, index=1, operand="K9")

    def test_timer_number_and_preset(self):
        doc = self.staged(["R0"], [TIMER])
        op = decode(doc.select("#1", 1))[1]
        self.assertEqual([p["index"] for p in op["fields"]], [1, 2])
        for bad in ("T1", "T1024", "DT2", "T801"):
            with self.assertRaises(ValueError):
                doc.edit("operand", **LOC, offset=1, index=1, operand=bad)
        _, changed, _ = doc.edit("operand", **LOC, offset=1, index=1, operand="T300")
        raw, _, _ = changed.edit("operand", **LOC, offset=1, index=2, operand="K45")
        saved = Native.open(raw)
        net = saved.select("#1", 1)
        self.assertEqual(net.words.hex(" ", 2), "a900 fffe dd2c fa2d fc00")
        self.assertEqual(decode(net)[1]["operands"], ["T300", "K45"])
        self.assertEqual(saved.devices("T300", "argument")[0]["reference"]["column"], 9)
        self.assertFalse(saved.devices("T801", "argument"))

    def test_float_bit_pattern_is_not_decimal_conversion(self):
        grid = fields(
            9, [(311, 32, 31, 0), (0x3F800000, 32, 45, 0x4000), (2, 32, 21, 0), (4, 32, 21, 0)], 14
        )
        words = bytes.fromhex("f8ff fb79 fd00 fb00 fd80 fb3f fa02 fb00 fa04 fb00 fd00 fd00 fd00 fd00")
        _, doc = self.blank.edit_network("#1", 1, words, grid)
        for bad in ("K12", "1.0", "float_bits:100000000"):
            with self.assertRaises(ValueError):
                doc.edit("operand", **LOC, offset=0, index=1, operand=bad)
        raw, _, result = doc.edit("operand", **LOC, offset=0, index=1, operand="float_bits:C0200000")
        net = Native.open(raw).select("#1", 1)
        self.assertEqual(result["after"], "float_bits:C0200000")
        self.assertEqual(net.words, words[:4] + bytes.fromhex("fd00 fb00 fd20 fbc0") + words[12:])
        self.assertTrue(matches(net, decode(net)))


class ReadOnlyTests(unittest.TestCase):
    def test_extended_names_require_matching_arity_and_encoding(self):
        for code, (alias, count) in (READ_FUNCTIONS | {89: ("EXT", 2), 97: ("DSRC", 4)}).items():
            with self.subTest(code=code):
                prefix = [0xF800 + code] if code < 200 else [0xF8FF, 0xFA42 + code]
                items = [(code, 32, 31, 0)] + [(1, 32, 21, 0)] * count
                data = prefix + [0xFA01, 0xFB00] * count
                words = struct.pack(f">{len(data)}H", *data)
                grid = fields(9, items, len(data))
                net = network(words, grid)
                (op,) = decode(net)
                self.assertEqual(op["source"], "structural")
                self.assertEqual(op["function"], f"F{code}_{alias}")
                self.assertNotIn("fields", op)
                self.assertFalse(matches(net, [op]))
                bad = network(words[:-1] + b"\x01", grid)
                self.assertEqual(decode(bad)[0]["source"], "raw")
                # F97 has both a three-input wrapper and a four-field manual entry.
                extra = fields(9, [*items, items[-1], items[-1]], len(data) + 4)
                bad = network(words + bytes.fromhex("fa01 fb00") * 2, extra)
                self.assertEqual(decode(bad)[0]["source"], "raw")

    def test_imported_ld_gr_retains_pin_names_unknown_lines_and_reference_rect(self):
        project = Project(native(hardware={"gr_body": GR_BODY}))
        self.assertEqual(gr7_ladder.program(project)["function_counts"], {"F385": 1})
        decorated = GR_BODY.replace("F385_POS_WRITE_DATA!", "@E_F385_POS_WRITE_DATA-2!")
        item = next(row for row in gr7_ladder.scan(decorated) if row["kind"] == "B_F")
        self.assertEqual(item["mnemonic"], "F385")
        self.assertEqual(item["pins"][1], {"code": "D", "name": "s1_ChannelAndArea"})
        self.assertEqual(item["pins"][-1], {"code": "A", "name": "ENO"})
        self.assertEqual(
            gr7_ladder.devices(project, "DT1", "input")[0]["reference"]["rect"], [11, 3, 13, 5]
        )
        raw = "B(B_UNKNOWN,,x,1,2,3,4,?X);"
        (row,) = gr7_ladder.scan(f"NETWORK_BODY\n{raw}\nEND_NETWORK_BODY")
        self.assertEqual(row["raw"], raw)
