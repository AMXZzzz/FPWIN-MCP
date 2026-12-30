"""GR7 program assembly from instruction order and sparse cell metadata."""

import json
import struct
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp.fpx import CELL, Native
from fpwin_mcp.fpx_instructions import READ_FUNCTIONS, decode, instruction_page, matches
from fpwin_mcp.fpx_layout import compile_layout, describe_layout
from fpwin_mcp.fpx_parallel import compile_parallel, recover
from fpwin_mcp.fpx_program import inspect_body
from tests.samples import plain_fpx
from tests.test_gr7_18 import MIXED, OUTPUTS
from tests.test_gr7_native import fields, move, network

MIX = dict(stages=MIXED, outputs=OUTPUTS)
LADDER = dict(contacts=["R0", "/R1"], coil="R2")


class LayoutTests(unittest.TestCase):
    def test_208_steps_after_gr7_221_resave(self):
        # Synthetic encoding fixture only. No runtime assumptions about the input registers.
        demo = Path(__file__).resolve().parents[1] / "examples/process.json"
        spec = json.loads(demo.read_text(encoding="utf8"))[:-1]
        for i, (number, args) in enumerate(
            [
                (0, ["K12", "WR10"]),
                (11, ["K4", "DT100", "DT102"]),
                (11, ["K0", "WR11", "WR12"]),
                (30, ["DT100", "K3", "DT110"]),
                (31, ["DT110", "K2", "DT120"]),
                (33, ["DT120", "K2", "DT130"]),
                (39, ["DT130", "K3", "DT140"]),
                (326, ["DT130", "DT150"]),
                (326, ["DT110", "DT152"]),
                (311, ["DT150", "DT152", "DT160"]),
                (312, ["DT150", "DT152", "DT162"]),
                (313, ["DT152", "DT150", "DT164"]),
                (328, ["DT160", "DT170"]),
                (332, ["DT162", "DT172"]),
            ]
        ):
            spec.append(
                dict(
                    stages=[f"R{500 + i}", dict(edge="DF/" if i % 2 else "DF")],
                    outputs=[dict(function=f"F{number}", operands=args)],
                )
            )
        with patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError):
            before = inspect_body(networks=[*spec, {}], include_bytes=True)
            read = inspect_body(body=before["body"], view="layouts")
            after = inspect_body(layouts=[r["layout"] for r in read["items"]], include_bytes=True)
        self.assertEqual(before["body"], after["body"])
        self.assertEqual((read["total"], read["steps"], read["structural_networks"]), (17, 208, 0))
        self.assertEqual(
            after["code_sha256"], "60e319c91c87a0e5024d004865afebb8779e7a48036d44ce6c6d80db7d587236"
        )
        self.assertEqual(
            after["drawing_sha256"], "32c91c7659fcf1612c59f5e82bdd2f1abae53502c483bee2febce82e015b7ccb"
        )

    def test_structural_functions_lossless_but_not_editable(self):
        for f, (_, count) in (READ_FUNCTIONS | {89: ("EXT", 2), 97: ("DSRC", 4)}).items():
            for padding in (0, 3):
                with self.subTest(function=f, padding=padding):
                    prefix = [0xF800 + f] if f < 200 else [0xF8FF, 0xFA42 + f]
                    encoded = prefix + [0xFA02, 0xFB01] * count + [0xFD00] * padding
                    grid = fields(9, [(f, 32, 31, 0)] + [(258, 32, 21, 0)] * count, len(encoded))
                    raw = struct.pack(f">{len(encoded)}H", *encoded)
                    net = network(raw, grid)
                    layout = describe_layout(net)
                    self.assertEqual(
                        layout["instructions"],
                        [
                            dict(
                                mnemonic=f"F{f}",
                                row=1,
                                column=1,
                                structural_only=True,
                                padding_count=padding,
                            )
                        ],
                    )
                    self.assertEqual(compile_layout(layout), (raw, grid, 512))
                    self.assertFalse(matches(net, decode(net)))
                    self.assertIsNone(recover(net))
                    view = instruction_page(net, 0, 3, include_flow=True, editable=True)
                    self.assertIsNone(view["flow"])
                    self.assertEqual(view["items"][0]["editable_operands"], [])

    def test_structural_layout_boundary_and_invalid_padding(self):
        grid = fields(9, [(37, 32, 31, 0), (258, 32, 21, 0)], 4)
        raw = bytes.fromhex("f825 fa02 fb01 fd00")
        layout = describe_layout(network(raw, grid))
        first = inspect_body(layouts=[layout], include_bytes=True)
        second = inspect_body(body=first["body"], view="instructions", number=1, include_flow=True)
        self.assertEqual(first["structural_networks"], 1)
        self.assertTrue(first["reassembled"])
        self.assertIsNone(first["items"][0]["definition"])
        self.assertFalse(second["instructions_reassembled"])
        self.assertIsNone(second["flow"])
        for change in [
            dict(structural_only=1),
            dict(structural_only=False),
            dict(padding_count=-1),
            dict(padding_count=True),
            dict(padding_count=65534),
            dict(mnemonic="F38"),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                compile_layout(layout | dict(instructions=[layout["instructions"][0] | change]))
        self.assertIsNone(describe_layout(network(raw[:-1] + b"\x01", grid)))
        unknown = fields(9, [(99, 32, 31, 0), (258, 32, 21, 0)], 4)
        self.assertIsNone(describe_layout(network(bytes.fromhex("f863 fa02 fb01 fd00"), unknown)))
        with self.assertRaises(ValueError):
            compile_layout(layout | dict(instructions=[dict(mnemonic="PSHS"), *layout["instructions"]]))
        with self.assertRaises(ValueError):
            inspect_body(
                networks=[dict(stages=["R0"], outputs=[dict(function="F105", operands=["WR15"])])]
            )

    def test_sparse_json_without_words_or_active_spans(self):
        with patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError):
            pb = inspect_body(networks=[MIX, LADDER, {}], view="layouts", include_bytes=True)
            layouts = json.loads(json.dumps([row["layout"] for row in pb["items"]]))
            for spec in layouts:
                self.assertTrue(
                    all("words" not in op and "offset" not in op for op in spec["instructions"])
                )
                self.assertFalse(any("stored_offset" in cell for cell in spec["cells"]))
            recreated = inspect_body(layouts=layouts, include_bytes=True)
            self.assertEqual(recreated["body"], pb["body"])
            self.assertEqual(recreated["simple_networks"], 3)
            layouts[1]["cells"][0]["value"] = 3
            edited = inspect_body(layouts=layouts, include_bytes=True)
            self.assertEqual(edited["items"][1]["definition"]["contacts"], ["R3", "/R1"])
            self.assertNotEqual(recreated["code_sha256"], edited["code_sha256"])
            self.assertNotEqual(recreated["drawing_sha256"], edited["drawing_sha256"])
            self.assertEqual(recreated["items"][0], edited["items"][0])

    def test_noncanonical_placement_and_control_records(self):
        # An instruction on the left edge is not the builder's right-aligned form.
        words, drawing = move()
        flow = fields(10, [(0, 0, 27, 0)], 1)
        nets = [network(words, drawing), network(bytes.fromhex("F8FA"), flow)]
        for net, op in zip(nets, ["F0", "ED"], strict=True):
            self.assertIsNone(recover(net))
            layout = describe_layout(net)
            self.assertEqual(layout["instructions"], [dict(mnemonic=op, row=1, column=1)])
            self.assertEqual(compile_layout(layout), (net.words, net.image[12:], 512))
        out = inspect_body(layouts=[describe_layout(n) for n in nets], include_bytes=True)
        self.assertEqual(out["steps"], 6)
        self.assertEqual((out["simple_networks"], out["layout_networks"]), (0, 2))
        self.assertTrue(out["reassembled"])
        self.assertTrue(all(net["definition"] is None for net in out["items"]))
        readback = inspect_body(body=out["body"], number=2, view="instructions")
        self.assertEqual(readback["items"][0]["step"], 5)
        self.assertEqual(readback["items"][0]["mnemonic"], "ED")

    def test_retained_drawing_keeps_labels_but_has_no_executable_spans(self):
        for marker in (0x201, 0x100, 0x001):
            net = network(b"", move()[1])
            net = type(net)(0, 0, b"", struct.pack(">H", marker) + net.image[2:])
            spec = describe_layout(net)
            self.assertEqual(spec["instructions"], [])
            self.assertEqual(spec["cells"][0]["stored_length"], 5)
            pb = inspect_body(layouts=[spec], include_bytes=True)
            self.assertEqual(pb["steps"], 0)
            self.assertEqual(pb["drawing_only"], 1)
            self.assertIsNone(pb["items"][0]["definition"])
            self.assertTrue(pb["reassembled"])
            self.assertEqual(bytes.fromhex(pb["body"]["drawing_hex"])[42:], net.image)
            with self.assertRaises(ValueError):
                compile_layout(spec | dict(instructions=[dict(mnemonic="F0", row=1, column=1)]))
            with self.assertRaises(ValueError):
                compile_layout(spec | dict(type_code=2, flag=0))

    def test_reject_bad_layout_order_and_corrupt_drawing(self):
        spec = describe_layout(network(*move()))
        first = spec["cells"][0]
        op = spec["instructions"][0]
        bad = [
            None,
            spec | dict(instructions=[]),
            spec | dict(rows=True),
            spec | dict(rows=1025),
            spec | dict(type_code=3),
            spec | dict(instructions=[op, op]),
            spec | dict(instructions=[op | dict(column=10)]),
            spec | dict(instructions=[op | dict(mnemonic="F1")]),
            spec | dict(instructions=[op | dict(words=["0000"])]),
            spec | dict(instructions=[dict(mnemonic="PSHS"), op]),
            spec | dict(cells=[first, *spec["cells"]]),
        ]
        for change in [
            dict(value=-1),
            dict(value=1 << 64),
            dict(row=0),
            dict(column=True),
            dict(device_code=87),
            dict(links=253),
            dict(layout=0x1F11),
            dict(stored_length=1, stored_offset=65535),
        ]:
            bad.append(spec | dict(cells=[first | change, *spec["cells"][1:]]))
        for item in bad:
            with self.subTest(item=item), self.assertRaises(ValueError):
                inspect_body(layouts=[item])
        with self.assertRaises(ValueError):
            inspect_body(networks=[{}], layouts=[spec])
        data = inspect_body(layouts=[spec], include_bytes=True)["body"]
        view = inspect_body(body=data | dict(code_hex=data["code_hex"][:-4] + "0000"), view="layouts")
        self.assertIsNone(view["items"][0]["layout"])
        self.assertFalse(view["reassembled"])

    def test_layout_paging_and_size(self):
        blank = dict(type_code=2, flag=0, rows=1, cells=[], instructions=[])
        result = inspect_body(layouts=[blank] * 300, view="layouts", offset=298, limit=1)
        self.assertEqual(result["total"], 300)
        self.assertEqual(result["items"], [dict(number=299, layout=blank)])
        self.assertEqual(result["next_offset"], 299)
        with self.assertRaisesRegex(ValueError, "2 MiB"):
            inspect_body(layouts=[blank | dict(rows=1024)] * 11)

    def test_fixed_splice_preserves_special_drawing(self):
        with patch("fpwin_mcp.fpx_codec.transform", side_effect=lambda data, encode=False: data):
            blank = Native(plain_fpx())
            raw, original, _ = blank.edit(
                "splice", name="#1", number=1, remove_count=1, networks=[LADDER]
            )
            raw = bytearray(raw)
            at = original.networks[0][1].grid
            raw[at : at + 2] = b"\x02\x01"
            raw[at + 12 : at + 32] = CELL.pack(3, 1, 0, 2, 1, 0, 0x1111, 1, 0)
            doc = Native(bytes(raw))
            preserved = doc.select("#1", 2)
            self.assertTrue(inspect_body(native=doc, name="#1")["reassembled"])
            _, saved, details = doc.edit(
                "splice", name="#1", number=1, remove_count=1, networks=[LADDER | dict(coil="R3")]
            )
            self.assertTrue(details["fixed_positions"])
            self.assertEqual(saved.select("#1", 2), preserved)
            self.assertEqual(saved.select("#1", 1).series()["coil"], "R3")
            for number, remove, items in [
                (1, 0, [LADDER]),
                (1, 1, [dict(contacts=["R0"], coil="R3")]),
                (2, 1, [{}]),
                (1, 1, [dict(layout=describe_layout(preserved))]),
            ]:
                with self.assertRaises(ValueError):
                    doc.edit("splice", name="#1", number=number, remove_count=remove, networks=items)

    def test_operand_edits_respect_instruction_constraints(self):
        with patch("fpwin_mcp.fpx_codec.transform", side_effect=lambda data, encode=False: data):
            for func, args, index, bad, good in [
                ("F11", ["K2", "DT2", "DT20"], 2, "DT21", "DT3"),
                ("F11", ["K2", "WR5", "WR20"], 3, "WR4", "WR5"),
                ("F33", ["DT20", "K3", "DT30"], 2, "K0", "K1"),
            ]:
                rung = dict(stages=["R0"], outputs=[dict(function=func, operands=args)])
                _, doc, _ = Native(plain_fpx()).edit(
                    "splice", name="#1", number=1, remove_count=1, networks=[rung]
                )
                params = dict(name="#1", number=1, offset=1, index=index)
                with self.assertRaisesRegex(ValueError, func):
                    doc.edit("operand", operand=bad, **params)
                _, after, report = doc.edit("operand", operand=good, **params)
                self.assertEqual(report["after"], good)
                self.assertEqual(decode(after.select("#1", 1))[-1]["operands"][index - 1], good)

    def test_new_functions_edges_and_program_words(self):
        for function, args, size in [
            ("F0", ["K20", "WR2"], 5),
            ("F11", ["K1", "DT30", "DT35"], 7),
            ("F11", ["K0", "WR5", "WR9"], 7),
            ("F30", ["DT2", "K5", "DT10"], 7),
            ("F31", ["DT2", "K65536", "DT10"], 11),
            ("F33", ["DT2", "DT6", "DT10"], 11),
            ("F39", ["DT2", "K2", "DT10"], 11),
            *((f"F{k}", ["DT2", "DT6", "DT10"], 14) for k in (311, 312, 313)),
            *((f"F{k}", ["DT2", "DT6"], 8) for k in (326, 328, 332)),
        ]:
            for edge in ("DF", "DF/"):
                spec = dict(
                    stages=["R2", dict(edge=edge)], outputs=[dict(function=function, operands=args)]
                )
                before = deepcopy(spec)
                net = network(*compile_parallel(**spec))
                self.assertEqual(net.words[2:4].hex(), "ffb0" if edge == "DF" else "ffb8")
                self.assertEqual(net.count, size + 2)
                ops = decode(net)
                self.assertEqual([o["mnemonic"] for o in ops], ["ST", edge, function])
                self.assertEqual(ops[-1]["operands"], args)
                self.assertEqual(compile_parallel(**recover(net)), (net.words, net.image[12:]))
                self.assertEqual(spec, before)

    def test_reject_unsupported_function_operands(self):
        for fn, args in [
            ("F11", ["K1", "K20", "DT35"]),
            ("F11", ["K0", "WR7", "WR4"]),
            ("F11", ["K0", "WR2", "DT4"]),
            ("F11", ["K0", "WR2", "WR256"]),
            ("F33", ["DT2", "K0", "DT10"]),
            ("F30", ["DT1", "K65536", "DT2"]),
            ("F313", ["DT4", "K5", "DT8"]),
            ("F326", ["DT1", "K2"]),
            ("F380", ["H1", "K2", "K3"]),
        ]:
            with self.subTest(fn=fn), self.assertRaises(ValueError):
                compile_parallel(["R0"], [dict(function=fn, operands=args)])
        for stages in [[dict(edge="DF")], ["R0", dict(edge="bad")], ["R0", dict(edge="DF", bad=True)]]:
            with self.assertRaises(ValueError):
                compile_parallel(stages, [dict(coil="R3")])
