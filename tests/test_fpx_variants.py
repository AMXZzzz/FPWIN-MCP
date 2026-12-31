"""Synthetic GR7 container and read-only ladder variants. No production project required."""

import asyncio
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp.fpx import Native, integer
from fpwin_mcp.fpx_batch import stage
from fpwin_mcp.fpx_defaults import defaults
from fpwin_mcp.fpx_instructions import decode, field, instruction_page, matches
from fpwin_mcp.fpx_layout import compile_layout, describe_layout
from fpwin_mcp.fpx_program import inspect_body
from fpwin_mcp.fpx_project import Block, _assemble, _labels, _prepare, edit_block, export_spec
from fpwin_mcp.fpx_trace import requirements
from fpwin_mcp.gr7 import Gr7File
from fpwin_mcp.gr7_simulator import Controller
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace
from tests.test_gr7_native import fields, network

RUNG = dict(contacts=["R0"], coil="R1")


def tagged_project(entries):
    header = struct.pack(">I28x", len(entries))
    records = b"".join(
        struct.pack(">HHI", tag, device, value) + _labels([text, "B", ""])
        for tag, device, value, text in entries
    )
    blocks = [Block.new(dict(name="Example", networks=[RUNG]))]
    return _assemble("006400a5", blocks, defaults("006400a5"), header + records)


class FileVariants(unittest.TestCase):
    def setUp(self):
        self.codec = self.enterContext(
            patch("fpwin_mcp.fpx_codec.transform", side_effect=lambda data, encode=False: data)
        )
        _, native, self.full = _prepare(
            dict(model="FP_XH_T", programs=[dict(name="TestMain", networks=[RUNG])])
        )
        self.aligned = native.data
        self.assertEqual(len(self.full) - len(self.aligned), 16)

    def test_aligned_no_padding_and_full_padding_survive_all_edit_paths(self):
        for data, pad in ((self.aligned, 0), (self.full, 16)):
            with self.subTest(padding=pad):
                doc = Gr7File(data).native()
                self.assertEqual(doc.padded_data(), data)
                self.assertEqual(doc.summary()["padding_bytes"], pad)
                self.assertTrue(doc.editable)
                edit = dict(name="#1", number=1, contacts=["R2"], coil="R3")
                for raw, fresh, _ in (
                    doc.set_rung(**edit),
                    edit_block(doc, "rename", "#1", new_name="NewBlock"),
                    stage(doc, [dict(operation="rung", **edit)], source_sha256="test"),
                ):
                    self.assertEqual(len(raw), len(data))
                    self.assertEqual(fresh.padding_bytes, pad)
                    self.assertEqual(Native.open(raw).padded_data(), raw)
                raw, fresh, _ = doc.set_rung("#1", 1, ["R2", "R4"], "R3")
                self.assertEqual(fresh.padding_bytes, 14)
                self.assertEqual(Native.open(raw).padded_data(), raw)

    def test_invalid_lengths_and_nonzero_trailer_remain_invalid(self):
        for data in (self.aligned[:-16], self.aligned + b"\0", self.full + bytes(16)):
            with self.subTest(length=len(data)):
                for reader in (Gr7File, Native.open, Native):
                    with self.assertRaises(ValueError):
                        reader(data)
        self.codec.assert_not_called()
        with self.assertRaisesRegex(ValueError, "填充"):
            Native.open(self.full[:-1] + b"\x01")
        bad_pointer = bytearray(self.aligned)
        struct.pack_into(">Q", bad_pointer, 451, len(bad_pointer))
        with self.assertRaisesRegex(ValueError, "指针"):
            Native.open(bytes(bad_pointer))

    def test_noncanonical_flag_is_visible_but_cannot_be_normalized(self):
        _, original, data = _prepare(
            dict(model="FP_XH_T", programs=[dict(name="Notes"), dict(name="Run", networks=[RUNG])])
        )
        pos = original.sections[2][0] + 41
        end = integer(data, pos + 8, 8)
        variant = bytearray(data)
        variant[end - 19] = 0
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        path = folder / "test.fpx"
        path.write_bytes(variant)
        ws = Workspace([folder], folder / "copies")
        ws.load(path.name)
        doc = ws.fpx()
        self.assertEqual(doc.programs[0]["enable_flags"], [1, 0])
        self.assertIsNone(doc.programs[0]["enabled"])
        self.assertTrue(doc.programs[1]["enabled"])
        self.assertFalse(ws.status()["editable"])
        self.assertTrue(ws.status()["read_only_reason"])
        self.assertFalse(any(r["editable"] for r in doc.network("#2", 1, False)[1]))
        self.assertTrue(inspect_body(native=doc, name="Run")["reassembled"])
        for attempt in (
            lambda: ws.stage_fpx(ws.opened.sha256, "comment", address="R0", comment="Hello"),
            lambda: ws.inspect_fpx_batch([dict(operation="program", action="delete", name="Notes")]),
            lambda: doc.set_comment("R2", "X"),
            lambda: edit_block(doc, "rename", "#2", new_name="More"),
            lambda: export_spec(doc),
            lambda: requirements(doc),
            lambda: Controller().call(ws, "load"),
        ):
            with self.assertRaisesRegex(ValueError, "启用状态未确认"):
                attempt()
        self.assertFalse(ws.dirty)
        self.assertEqual(path.read_bytes(), variant)

        async def verify():
            server = create_server(ws)
            _, result = await server.call_tool("get_gr7_program", {"include_control": True})
            self.assertFalse(result["editable"])
            self.assertEqual(result["steps"], 2)
            self.assertIsNone(result["programs"][0]["enabled"])
            _, page = await server.call_tool("get_gr7_instructions", dict(name="#2", number=1))
            self.assertTrue(all(not op["editable_operands"] for op in page["items"]))

        asyncio.run(verify())

    def test_audit_uses_staged_gr7_content_and_never_edits_source(self):
        _, _, data = _prepare(dict(model="FP_XH_T", programs=[dict(name="A", networks=[RUNG, RUNG])]))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = folder / "duplicate.fpx"
        source.write_bytes(data)
        ws = Workspace([folder], folder / "copies")
        ws.load(source.name)

        async def read():
            server = create_server(ws)
            _, result = await server.call_tool("get_gr7_program", {"audit_timers": ["T3"]})
            self.assertEqual(result["definition_audit"]["duplicate_groups"]["coil"], 1)
            ws.stage_fpx(ws.opened.sha256, "rung", name="#1", number=2, contacts=["R0"], coil="R2")
            self.assertFalse(ws.preview()["definition_audit"]["hold_for_review"])
            _, result = await server.call_tool("get_gr7_program", {"include_audit": True})
            self.assertEqual(result["definition_audit"]["duplicate_groups"]["coil"], 0)

        asyncio.run(read())
        self.assertEqual(source.read_bytes(), data)

    def test_reject_invalid_flags_reserved_bytes_and_order(self):
        end = Native(self.aligned).sections[2][1]
        for distance, value in ((23, 0), (23, 2), (21, 2), (20, 0), (19, 2), (1, 1)):
            bad = bytearray(self.aligned)
            bad[end - distance] = value
            with self.subTest(distance=distance), self.assertRaisesRegex(ValueError, "PB"):
                Native.open(bytes(bad))

    def test_tagged_comments_keep_identity_search_digest_and_ordinary_edits(self):
        rows = [
            (65535, 2, 1, "Relay"),
            (0x0216, 65535, 1, "Label A"),
            (0x0229, 65535, 1, "Label B"),
            (0x0218, 65535, 1, "Label C"),
            (0x0216, 65535, 10, "Label D"),
        ]
        doc = Native(tagged_project(rows))
        info = doc.summary()
        self.assertEqual(
            (info["address_comments"], info["special_comments"], info["comment_records"]), (1, 4, 5)
        )
        self.assertEqual(doc.comment_digest(), Native(tagged_project(rows[::-1])).comment_digest())
        other = Native(tagged_project(rows[:-1] + [(0x0216, 65535, 10, "Other")]))
        self.assertNotEqual(doc.comment_digest(), other.comment_digest())
        found = doc.devices("label", "")
        self.assertEqual(len(found), 4)
        self.assertEqual(len(doc.devices("#534/65535/1", "")), 1)
        self.assertEqual(found[0]["comment_key"], [534, 65535, 1])
        self.assertEqual(found[0]["comments"], ["Label A", "B", ""])
        self.assertEqual(doc.devices("label", "unreferenced"), [])
        self.assertEqual(doc.network("#1", 1, False)[1][-1]["comments"][0], "Relay")
        _, changed, _ = doc.set_comment("R1", "Longer")
        _, updated, _ = changed.set_comment("R2", "Other")
        self.assertEqual(updated.devices("label", ""), found)
        self.assertEqual(updated.summary()["comment_records"], 6)
        with self.assertRaises(ValueError):
            export_spec(doc)

    def test_tag_020b_has_own_identity_and_survives_comment_edits(self):
        rows = [(0x020B, 65535, 31, "Program"), (0x0216, 65535, 31, "Other")]
        doc = Native(tagged_project(rows))
        self.assertEqual(doc.devices("#523/65535/31", "")[0]["comments"][0], "Program")
        _, fresh, _ = doc.set_comment("R1", "Edited")
        self.assertEqual(
            {key: labels for key, (_, labels) in doc.special_comments.items()},
            {key: labels for key, (_, labels) in fresh.special_comments.items()},
        )
        with self.assertRaisesRegex(ValueError, "注释"):
            Native(tagged_project([(0x020B, 2, 31, "Invalid")]))

    def test_malformed_special_comments(self):
        good = (0x0218, 65535, 1, "Test")
        for bad in (good, (0x0218, 2, 1, "A"), (0x1234, 65535, 1, "B"), (65535, 65535, 1, "C")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "注释"):
                Native(tagged_project([good, bad]))


class LadderVariants(unittest.TestCase):
    def test_fixed_structures_rebuild_without_native_edit_or_flow(self):
        layouts = []
        for kind, parts, words, mnemonic, args in [
            (16, [(299, 0, 22, 0)], "f8f3 fa2b fc01", "SSTP", ["299"]),
            (17, [(399, 0, 41, 0)], "f8f4 fa8f fc01", "NSTL", ["399"]),
            (9, [(0, 0, 29, 0)], "f8fc", "STPE", []),
            (7, [(0, 0, 127, 0)], "ffa8", "NOT", []),
            (2, [(257, 8, 2, 0)], "f8ed fd01 fa41", "ALT", ["R161"]),
            (
                9,
                [(0, 0, 24, 0), (2, 0, 40, 8192), (270, 0, 40, 8192)],
                "f8c0 fa02 fc00 fa0e fc01",
                "SCLR",
                ["K2", "K270"],
            ),
        ]:
            with self.subTest(name=mnemonic):
                code = bytes.fromhex(words)
                grid = fields(kind, parts, len(code) // 2)
                net = network(code, grid)
                page = instruction_page(net, 0, 1, include_flow=True, editable=True)
                op = page["items"][0]
                self.assertEqual((op["mnemonic"], op["operands"]), (mnemonic, args))
                self.assertTrue(op["structural_only"])
                self.assertEqual(op["editable_operands"], [])
                self.assertIsNone(page["flow"])
                self.assertFalse(matches(net, decode(net)))
                layout = describe_layout(net)
                self.assertEqual(compile_layout(layout), (code, grid, 512))
                layouts.append(layout)
                for bad in (dict(structural_only=False), dict(mnemonic="F99"), dict(padding_count=0)):
                    with self.assertRaises(ValueError):
                        compile_layout(layout | dict(instructions=[layout["instructions"][0] | bad]))
                broken = network(code[:-1] + bytes([code[-1] ^ 1]), grid)
                self.assertEqual(decode(broken)[0]["source"], "raw")
                self.assertIsNone(describe_layout(broken))
        result = inspect_body(layouts=layouts)
        self.assertEqual(result["structural_networks"], len(layouts))
        self.assertTrue(result["reassembled"])

    def test_indexed_dt_and_signed_literal(self):
        for index, pair in [
            (1, "fc02 fb01"),
            (2, "fa02 d901"),
            (3, "fb02 d901"),
            (6, "d802 fb01"),
            (7, "d802 d901"),
            (8, "d902 fb01"),
        ]:
            with self.subTest(index=index):
                grid = fields(
                    9,
                    [(0, 32, 31, 0), (2**64 - 2, 32, 40, 0x2000), (258, 32, 21, 0x100 + 16 * index)],
                    5,
                )
                code = bytes.fromhex("f800 fafe fcff " + pair)
                net = network(code, grid)
                op = decode(net)[0]
                self.assertEqual(op["operands"], ["K-2", f"I{index}DT258"])
                self.assertEqual(op["fields"], [])
                self.assertEqual(compile_layout(describe_layout(net)), (code, grid, 512))
        self.assertEqual(field(2**64 - 32768, 40, 8192), "K-32768")
        self.assertEqual(field(2**64 - 32769, 40, 8192), "")
        self.assertEqual(field(65535, 40, 8192), "K65535")
        self.assertEqual(field(2**64 - 1, 42, 8192), "")
        self.assertEqual(field(1, 21, 0x140), "I4DT1")
        self.assertEqual(field(1, 21, 0x1E0), "")
