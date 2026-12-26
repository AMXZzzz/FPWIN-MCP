"""Pure offline round trips for structural edits, instructions and private profiles."""

import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp.fpx import CELL, Native, Network
from fpwin_mcp.fpx_instructions import assemble, decode, flow, matches
from fpwin_mcp.fpx_parallel import EMPTY, compile_parallel, recover
from fpwin_mcp.fpx_profile import load_profile, prepare
from fpwin_mcp.gr7 import Gr7File
from fpwin_mcp.workspace import Workspace
from tests.samples import plain_fpx

STAGES = ["R0", [["R1", "/R2"], ["R3", "R4"], ["R5"]], "R6", [["R7"], ["R8"]]]
OUTPUTS = [
    dict(coil="R10", contacts=["R9"]),
    dict(coil="R11", contacts=["/RA"]),
    dict(coil="R12", contacts=["RB"]),
]
LOC = dict(name="#1", number=1)


def network(words, grid):
    return Network(0, 0, words, struct.pack(">HIIH", 512, 0, len(words) // 2, len(grid) // 200) + grid)


def fields(k, items, size):
    cells = []
    for j, (value, mode, dev, flags) in enumerate(items):
        cells.append(
            CELL.pack(
                value,
                k,
                mode,
                dev,
                int(j == len(items) - 1),
                flags,
                (j + 1) << 12 | len(items) << 8 | 17,
                65535 if j else size,
                65535 if j else 0,
            )
        )
    return b"".join(cells) + CELL.pack(*EMPTY) * (10 - len(items))


def move():
    return bytes.fromhex("f800 fa0a fc00 fa02 fb00"), fields(
        9, [(0, 32, 31, 0), (10, 32, 40, 8192), (2, 32, 21, 0)], 5
    )


def synthetic(path, params):
    # Own synthetic AES parameter, unrelated to any vendor key.
    params.write_bytes(os.urandom(32))
    codec = load_profile(params)
    data = plain_fpx()
    path.write_bytes(data[:448] + codec.transform(data[448:], encode=True))
    return codec


class InstructionTests(unittest.TestCase):
    def test_all_4096_branch_input_combinations(self):
        net = network(*compile_parallel(STAGES, OUTPUTS))
        ops = decode(net)
        graph = flow(ops)
        by_offset = {r["offset"]: r for r in ops}
        for mask in range(1 << 12):
            bits = [bool(mask & (1 << i)) for i in range(12)]
            power = {}
            for node in graph["nodes"]:
                pos = node["offset"]
                op = by_offset[pos]
                values = [power[i] for i in node["inputs"]]
                if op["operands"]:
                    value = bits[int(op["operands"][0][1:], 16)]
                    values.append(not value if op["mnemonic"].endswith("/") else value)
                power[pos] = any(values) if node["join"] == "OR" else all(values)
            actual = {
                by_offset[o["offset"]]["operands"][0]: power[o["condition"]] for o in graph["outputs"]
            }
            a, b, c, d, e, f, g, h, i, j, k, lamp = bits
            common = a and ((b and not c) or (d and e) or f) and g and (h or i)
            self.assertEqual(
                actual, {"R10": common and j, "R11": common and not k, "R12": common and lamp}
            )

    def test_join_requires_two_conditions(self):
        with self.assertRaisesRegex(ValueError, "串并联"):
            flow([dict(mnemonic="ANS", offset=0)])
        with self.assertRaisesRegex(ValueError, "未闭合"):
            flow([dict(mnemonic="ST", offset=0), dict(mnemonic="PSHS", offset=1)])

    def test_nested_parallel_paths_early_join_and_edges(self):
        stages = [
            "T3",
            [
                ["R2", "R3", "R4"],
                ["R5", "R6", "R7"],
                [[["R8"], ["R9"]], "R10", "R11"],
                [[["R12"], ["R13"]], "R14", "↑R15", "/R16"],
            ],
        ]
        net = network(*compile_parallel(stages, [{"coil": "R20"}]))
        self.assertEqual(recover(net)["stages"], stages)
        self.assertEqual([r["links"] for r in net.rows() if r["column"] == 4], [9, 8, 3, 0, 1, 0])
        self.assertEqual([r["links"] for r in net.rows() if r["column"] == 5], [9, 2, 2, 2, 3, 0])
        self.assertIn("AN↑", [r["mnemonic"] for r in decode(net)])

    def test_nested_output_bus_across_banks(self):
        branches = [
            dict(
                contacts=["R2001"],
                branches=[
                    dict(
                        contacts=["↑R1"],
                        branches=[dict(coil="R2010", mode="SET"), dict(coil="R2011", mode="RST")],
                    ),
                    dict(
                        contacts=["↓R1"],
                        branches=[dict(coil="R2011", mode="SET"), dict(coil="R2010", mode="RST")],
                    ),
                ],
            ),
            dict(contacts=[[["R2"], ["R3"]]], coil="R10"),
            dict(contacts=["R4"], coil="R11"),
        ]
        net = network(*compile_parallel(["R0"], branches))
        graph = recover(net)
        self.assertEqual(compile_parallel(**graph), (net.words, net.image[12:]))
        self.assertEqual(graph["outputs"][0]["branches"][1]["contacts"], ["↓R1"])
        ops = decode(net)
        self.assertEqual(
            [r["mnemonic"] for r in ops if r["source"] == "inferred_stack"],
            ["PSHS", "PSHS", "POPS", "RDS", "ANS", "POPS"],
        )
        conditions = [s["condition"] for s in flow(ops)["outputs"]]
        self.assertEqual(len(conditions), 6)
        self.assertEqual(conditions[0], conditions[1])
        self.assertEqual(conditions[2], conditions[3])
        self.assertEqual(len(set(conditions)), 4)

    def test_recursive_path_and_output_limits(self):
        path = "R0"
        for _ in range(12):
            path = [[path, "R0"], ["R1"]]
        for stages, outputs in [
            ([path], [dict(coil="R1")]),
            ([[["R0"]] * 31 + [[[["R1"], ["R2"]], "R3"]]], [dict(coil="R4")]),
            (["R0"], [dict(contacts=["R1"], branches=[dict(coil="R2")]), dict(coil="R3")]),
            (["R0"], [dict(coil="R8000")]),
            (["T1024"], [dict(coil="R0")]),
        ]:
            with self.assertRaises(ValueError):
                compile_parallel(stages, outputs)

    def test_compound_executable_and_grid(self):
        net = network(*compile_parallel(STAGES, OUTPUTS))
        self.assertEqual(net.count, 21)
        self.assertEqual(
            net.words.hex(" ", 2),
            "a900 a901 4902 a903 6904 ff80 2905 ff88 6906 a907 2908 ff88 ff90 6909 c910 ff98 490a c911 ffa0 690b c912",
        )
        self.assertEqual(recover(net)["stages"], STAGES)
        self.assertEqual([x["coil"] for x in recover(net)["outputs"]], ["R10", "R11", "R12"])
        self.assertEqual([r["links"] for r in net.rows() if r["column"] == 5], [9, 11, 6])
        ops = decode(net)
        for r in ops:
            del r["words"]
        self.assertEqual(assemble(net.image, ops), net.words)
        self.assertEqual(
            [r["mnemonic"] for r in ops if r["source"] == "inferred_stack"],
            ["ORS", "ANS", "ANS", "PSHS", "RDS", "POPS"],
        )

    def test_nested_joins_and_latches(self):
        for stages in [[["bad"]], ["/R0", "X1"], [[["R1"], ["R2", "R3"]], [["R5"], ["R6"]]]]:
            if stages == [["bad"]]:
                with self.assertRaises(ValueError):
                    compile_parallel(stages, OUTPUTS)
                continue
            for outputs in [
                [{"coil": "R1"}],
                [{"coil": "R1", "mode": "SET"}, {"coil": "R2", "mode": "RST"}],
            ]:
                net = network(*compile_parallel(stages, outputs))
                self.assertEqual(recover(net)["stages"], stages)
                self.assertTrue(matches(net, decode(net)))

    def test_reject_invalid_topologies(self):
        for stages, outputs in [
            ([], OUTPUTS),
            ([[]], OUTPUTS),
            (["R0"] * 10, OUTPUTS),
            (["R0"], []),
            ([[["R0"], []]], OUTPUTS),
            (["R1"], [{"coil": "X0"}]),
            (["R1"], [{"coil": "R0", "mode": "bad"}]),
            (["R1"], [{"coil": "R0", "extra": 1}]),
            (["R1"] * 9, OUTPUTS),
        ]:
            with self.subTest(stages=stages), self.assertRaises(ValueError):
                compile_parallel(stages, outputs)

    def test_four_way_junction_and_three_parallel_rows(self):
        stages = [[["R1"], ["R2"], ["R3"]], [["R4"], ["R5"]]]
        net = network(*compile_parallel(stages, [{"coil": "R6"}]))
        self.assertEqual([r["links"] for r in net.rows() if r["column"] == 1], [9, 11, 3])
        self.assertEqual(recover(net)["stages"], stages)

    def test_unknown_field_keeps_whole_instruction_opaque(self):
        words, grid = move()
        altered = bytearray(grid)
        altered[20 + 10] = 73
        op = decode(network(words, bytes(altered)))[0]
        self.assertIsNone(op["mnemonic"])
        self.assertEqual(len(op["words"]), 5)

    def test_unknown_mode_or_flags_disable_reassembly(self):
        words, grid = move()
        for pos in (12, 29):
            changed = bytearray(grid)
            changed[pos] ^= 1
            net = network(words, changed)
            self.assertEqual(decode(net)[0]["source"], "raw")
        words, grid = compile_parallel(["R1"], [{"coil": "R2"}])
        changed = bytearray(grid)
        changed[13] = 1
        net = network(words, changed)
        self.assertIsNone(recover(net))
        self.assertFalse(list(net.rows())[0]["editable"])

    def test_bank_and_address_mismatch(self):
        net = network(bytes.fromhex("fff7 a950"), fields(1, [(14416, 0, 2, 0)], 2))
        self.assertEqual(decode(net)[0]["operands"], ["R9010"])
        bad = network(bytes.fromhex("fff7 a951"), net.image[12:])
        self.assertFalse(matches(bad, decode(bad)))

    def test_unknown_and_shared_spans(self):
        words, grid = move()
        modified = bytearray(grid)
        struct.pack_into(">HH", modified, 20 * 3 + 16, 1, 2)
        for net in (
            network(words, bytes(modified)),
            network(bytes.fromhex("f8ff") + words[2:], grid),
            network(words[:-2] + b"\x00\x00", grid),
        ):
            ops = decode(net)
            self.assertEqual(len(ops), 1)
            self.assertEqual(ops[0]["source"], "raw")
            self.assertFalse(matches(net, ops))
        stack = network(bytes.fromhex("ffa0"), CELL.pack(*EMPTY) * 10)
        self.assertFalse(matches(stack, decode(stack)))

    def test_timer_compare_f_and_control(self):
        for h, k, items, expected in [
            ("fffc dd21 fa1f fc00", 11, [(801, 0, 2, 3), (31, 0, 40, 8192)], ("TMX", ["T801", "K31"])),
            (
                "f8cc fa11 fb00 fa22 fb00",
                12,
                [(17, 0, 21, 0), (0, 16, 4, 0), (34, 0, 21, 0)],
                ("CMP", ["DT17", "DT34"]),
            ),
            (
                "f8ff fbc3 fa01 fd04 fa55 fb00 fa02 fc00 fa02 fc00",
                9,
                [
                    (385, 32, 31, 0),
                    (1025, 32, 42, 8192),
                    (85, 32, 21, 0),
                    (2, 32, 40, 8192),
                    (2, 32, 40, 8192),
                ],
                ("F385", ["H401", "DT85", "K2", "K2"]),
            ),
            ("f8f6 fa01", 10, [(1, 0, 24, 0)], ("CALL", ["1"])),
            ("f8fd", 10, [(0, 0, 30, 0)], ("RET", [])),
        ]:
            words = bytes.fromhex(h)
            net = network(words, fields(k, items, len(words) // 2))
            op = decode(net)[0]
            self.assertEqual((op["mnemonic"], op["operands"]), expected)
            if k == 12:
                self.assertEqual((op["operator"], op["bits"], op["logic"]), (">=", 16, "ST"))
            self.assertEqual(assemble(net.image, [op]), words)

    def test_orphan_word_is_not_silently_dropped(self):
        words, grid = move()
        ops = decode(network(words + bytes.fromhex("ff90 dead ffa0"), grid))
        self.assertEqual([r["source"] for r in ops], ["grid", "inferred_stack", "raw", "inferred_stack"])
        self.assertEqual(ops[2]["words"], ["DEAD"])


class PortableTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "input.fpx"
        self.params = self.root / "private.fpxparam"
        self.profile = self.root / "offline.fpxprofile"
        self.codec = synthetic(self.source, self.params)
        self.doc = Gr7File(self.source.read_bytes(), self.codec).native()
        self.enterContext(patch("fpwin_mcp.fpx_codec.paths", side_effect=AssertionError("vendor probe")))
        self.enterContext(
            patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError("vendor call"))
        )

    def test_owner_parameter_and_header_check(self):
        with self.assertRaises(ValueError):
            self.params.write_bytes(b"broken")
            load_profile(self.params)
        self.params.write_bytes(os.urandom(24))
        with self.assertRaises(ValueError):
            Gr7File(self.source.read_bytes(), load_profile(self.params)).native()
        b = bytearray(self.source.read_bytes())
        b[45] = 1
        with self.assertRaisesRegex(ValueError, "保护"):
            Native.open(bytes(b), self.codec)
        self.assertNotIn("key", json.dumps(self.codec.status()))

    def test_multirow_copy_and_operand_replacement(self):
        raw, edited, _ = self.doc.edit("parallel", **LOC, stages=STAGES, outputs=OUTPUTS)
        self.assertEqual(Native.open(raw, self.codec).select("#1", 2).start, 21)
        _, copied, _ = edited.edit("copy", name="#1", source_number=1, number=2)
        self.assertEqual(copied.summary()["reassembled_networks"], 2)
        with self.assertRaisesRegex(ValueError, "空行"):
            copied.edit("copy", name="#1", source_number=1, number=2)
        _, shorter, _ = copied.edit("parallel", **LOC, stages=["R1"], outputs=[{"coil": "R2"}])
        self.assertEqual(shorter.select("#1", 2).start, 2)
        self.assertEqual(shorter.select("#1", 2).words, copied.select("#1", 2).words)
        _, new = self.doc.edit_network("#1", 1, *move())
        for bad in [("K65536", 1), ("DT10", 1), ("K10", 1), ("K10", 2), ("K12", 0)]:
            with self.assertRaises(ValueError):
                new.edit("operand", **LOC, offset=0, index=bad[1], operand=bad[0])
        _, changed, _ = new.edit("operand", **LOC, offset=0, index=1, operand="K44")
        raw, last, _ = changed.edit("operand", **LOC, offset=0, index=2, operand="DT300")
        net = Native.open(raw, self.codec).select("#1", 1)
        self.assertEqual(net.words.hex(), "f800fa2cfc00fa2cfb01")
        self.assertEqual(last.summary()["instruction_counts"], {"F0": 1})

    def test_same_bank_extended_operands(self):
        for dev, flags, words, new in [
            (17, 0, "fa02 fa02", "WY12"),
            (18, 0, "fa02 fa01", "WR12"),
            (29, 0, "fa00 fa2f", "I3"),
            (21, 0x100, "fb02 fb00", "I0DT21"),
            (21, 0x150, "fd02 d900", "I5DT22"),
        ]:
            grid = fields(9, [(0, 32, 31, 0), (2, 32, dev, flags), (2, 32, 21, 0)], 5)
            _, doc = self.doc.edit_network("#1", 1, bytes.fromhex("f800 " + words + " fa02 fb00"), grid)
            raw, _, summary = doc.edit("operand", **LOC, offset=0, index=1, operand=new)
            net = Native.open(raw, self.codec).select("#1", 1)
            self.assertEqual(summary["after"], new)
            self.assertEqual(decode(net)[0]["operands"][0], new)
            self.assertTrue(matches(net, decode(net)))
            with self.assertRaises(ValueError):
                doc.edit("operand", **LOC, offset=0, index=1, operand="DT7")

    def test_private_record_combination(self):
        first = dict(operation="parallel", args=dict(**LOC, stages=STAGES, outputs=OUTPUTS))
        a = dict(operation="device", args=dict(**LOC, row=1, column=1, address="R40"))
        b = dict(operation="device", args=dict(**LOC, row=3, column=10, address="R20"))
        result = prepare(self.source, self.profile, [[first, a], [first, b]], self.codec)
        self.assertEqual(result["changes"], 4)
        ws = Workspace([self.root], self.root / "out", fpx_profile=self.profile)
        src = ws.load(self.source.name)
        for op in [first, a, b]:
            ws.stage_fpx(ws.opened.sha256, op["operation"], **op["args"])
        saved = ws.save("result", ws.preview()["diff_sha256"])
        self.assertTrue(ws.verify_saved(saved["path"])["same_program"])
        result = Gr7File(Path(saved["path"]).read_bytes(), self.codec).native()
        self.assertEqual(result.data, ws.fpx().data)
        self.assertEqual(src["sha256"], Gr7File(self.source.read_bytes()).sha256)
        with self.assertRaisesRegex(ValueError, "档案缺少"):
            ws.stage_fpx(ws.opened.sha256, "comment", address="R1", comment="不在离线档案中")
        self.assertFalse(ws.dirty)

    def test_profile_corruption_and_mismatch(self):
        prepare(self.source, self.profile, [], self.codec)
        with self.assertRaises(FileExistsError):
            prepare(self.source, self.profile, [], self.codec)
        prof = load_profile(self.profile)
        altered = bytearray(self.source.read_bytes())
        altered[365] = ord("7")
        with self.assertRaisesRegex(ValueError, "标识"):
            Native.open(bytes(altered), prof)
        altered = bytearray(self.profile.read_bytes())
        altered[70] ^= 1
        self.profile.write_bytes(altered)
        with self.assertRaisesRegex(ValueError, "校验"):
            load_profile(self.profile)
