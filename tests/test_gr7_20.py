"""No PLC or GR7 needed. Exercise the whole container using a test-only owner profile."""

import asyncio
import json
import os
import struct
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from examples.verify_v020 import EDITS, NETWORK, run, spec
from fpwin_mcp import fpx_codec
from fpwin_mcp.fpx import Native
from fpwin_mcp.fpx_layout import describe_layout
from fpwin_mcp.fpx_profile import load_profile, prepare
from fpwin_mcp.fpx_project import _blocks, _comment_table, _labels, _notes, plan, rebuild
from fpwin_mcp.gr7 import Gr7File
from fpwin_mcp.workspace import Workspace
from tests.samples import plain_fpx

HERE = Path(__file__).resolve().parents[1]
RUNG = {"contacts": ["R2", "/R3"], "coil": "R4"}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.params = self.folder / "private.fpxparam"
        self.params.write_bytes(os.urandom(32))
        self.provider = load_profile(self.params)
        self.enterContext(
            patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError("unexpected DLL"))
        )
        self.ws = Workspace([self.folder], self.folder / "copies", fpx_profile=self.params)

    def build(self, definition=None):
        if definition is None:
            definition = spec("FP_XH_T")
        report, _ = plan(definition)
        result, p = plan(definition, provider=self.provider, plan_sha256=report["plan_sha256"])
        self.assertEqual(result["sha256"], p.sha256)
        self.assertEqual(p.native().data, Native.open(p.binary, self.provider).data)
        return p.native()

    def change(self, doc, operation, **args):
        data, new, details = doc.edit(operation, **args)
        self.assertEqual(Native.open(data, self.provider).data, new.data)
        self.assertEqual(doc.comment_digest(), new.comment_digest())
        return new, details

    def test_empty_header_and_both_models(self):
        for model, code, n in (("FP0R_C32CTT23", "00c8004a", 17), ("FP_XH_T", "006400a5", 18)):
            doc = self.build({"model": model})
            self.assertEqual(doc.profile, code)
            self.assertEqual(len(doc.sections), n)
            self.assertEqual(len(doc.networks[0]), 1)
            self.assertEqual(doc.networks[0][0].count, 0)
            self.assertEqual(doc.comments, {})
            self.assertEqual(doc.programs[0]["names"], ["PB1"] * 3)
            self.assertEqual(doc.sections[1][1] - doc.sections[1][0], 1024)

    def test_empty_spec_is_deterministic_and_plan_bound(self):
        from datetime import datetime

        with patch("fpwin_mcp.fpx_project.datetime") as clock:
            clock.now.return_value = datetime(2025, 1, 1)
            token = plan({})[0]["plan_sha256"]
            clock.now.return_value = datetime(2026, 2, 2)
            self.assertEqual(plan({})[0]["plan_sha256"], token)
            report = self.ws.create_gr7("Test", token, {})
        self.assertEqual(
            self.ws.read(report["path"], gr7=True).header["timestamps"][0], "2026-02-02T00:00:00"
        )
        with self.assertRaisesRegex(ValueError, "计划"):
            self.ws.create_gr7("Different", token, {"io_comments": {"R1": "New"}})
        self.assertFalse((self.ws.output / "Different").exists())
        with self.assertRaisesRegex(ValueError, "已存在"):
            self.ws.create_gr7("Test", token, {})
        with self.assertRaises(ValueError):
            self.ws.create_gr7("../bad", token, {})
        with self.assertRaises(ValueError):
            Workspace([self.folder], read_only=True).create_gr7("Test", token, {})

    def test_bad_specs_stop_before_packing(self):
        bad = [
            None,
            [],
            {"template": "original.fpx"},
            {"model": "ET"},
            {"programs": []},
            {"io_comments": {"x0": "One", "X0": "Two"}},
            {"io_comments": {"X0": " "}},
            {"io_comments": {"R1000": "bad"}},
            {"programs": [{"name": "X"}, {"name": "x"}]},
        ]
        for block in (
            {"name": "#2"},
            {"name": ""},
            {"name": " A"},
            {"name": "X" * 33},
            {"name": "A", "networks": []},
            {"name": "A", "enabled": False},
            {"name": "A", "enabled": 1},
            {"name": "A", "networks": [{"comment": "\n"}]},
            {"name": "A", "networks": [{"raw": "00"}]},
            {"name": "A", "networks": [{}] * 257},
            {"name": "A", "networks": [{"contacts": ["Y0"], "coil": "Y1"}]},
        ):
            bad.append({"programs": [block]})
        for item in bad:
            with self.subTest(item=item), self.assertRaises(ValueError):
                plan(item)

    def test_edit_all_block_operations_preserves_unrelated_sections(self):
        initial = self.build()
        doc = initial
        for action, name, args in [
            ("add", "手动", dict(position=2, networks=[RUNG, {"comment": "尾行"}])),
            ("move", "#2", dict(position=1)),
            ("clone", "手动", dict(new_name="新块")),
            ("enable", "新块", dict(enabled=True)),
            ("rename", "新块", dict(new_name="自动")),
            ("delete", "自动", {}),
            ("delete", "手动", {}),
        ]:
            doc, info = self.change(doc, "program", action=action, name=name, **args)
            self.assertEqual(info["after"], doc.programs)
            for key in ("1", "201", "202", "203", "501", "40960"):
                self.assertEqual(initial.snapshot()[key], doc.snapshot()[key])
            if action == "clone":
                self.assertFalse(doc.programs[-1]["enabled"])
                self.assertEqual(doc.network("#4", 2, False)[0]["network_comments"][0], "尾行")
        self.assertEqual(initial.snapshot(), doc.snapshot())

    def test_block_restrictions_and_empty_changes(self):
        doc = self.build({})
        for action, args in [
            ("delete", {}),
            ("enable", dict(enabled=False)),
            ("rename", dict(new_name="PB1")),
            ("move", dict(position=True)),
            ("move", dict(position=1)),
            ("move", dict(position=2)),
            ("add", {}),
            ("clone", dict(new_name="pb1")),
            ("delete", dict(new_name="Bad")),
            ("unknown", {}),
            ("enable", dict(enabled=0)),
            ("rename", dict(new_name="#1")),
        ]:
            with self.subTest(action=action), self.assertRaises(ValueError):
                doc.edit("program", action=action, name="PB1", **args)
        self.assertTrue(doc.programs[0]["enabled"])

    def test_rename_keeps_translated_names_opaque_settings_and_labels(self):
        doc = Native(plain_fpx(), self.provider)
        renamed, _ = self.change(doc, "program", action="rename", name="#1", new_name="主程序")
        self.assertEqual(renamed.programs[0]["names"], ["主程序", "PB", "Demo"])
        self.assertEqual([k for k, v in doc.snapshot().items() if v != renamed.snapshot()[k]], ["2"])
        self.assertEqual(renamed.profile, "00c8004a")

    def test_labels_follow_insert_move_copy_and_delete(self):
        doc = self.build()
        blocks = _blocks(doc)
        blocks[0].local[62] = _comment_table({0: bytes(10) + _labels(["Sequence", "第二", "Drei"])})
        _, doc = rebuild(doc, blocks)

        def splice(d, start, remove, items):
            return self.change(
                d, "splice", name="Main", number=start, remove_count=remove, networks=items
            )[0]

        doc = splice(doc, 1, 1, [{"comment": "运行"}])
        doc = splice(doc, 1, 0, [RUNG, {}])
        labels = ["运行", "第二", "Drei"]
        self.assertEqual(doc.network("Main", 3, False)[0]["network_comments"], labels)
        doc, result = self.change(
            doc, "transfer", action="move", name="Main", number=3, count=2, target="Signals", position=2
        )
        self.assertEqual(result["moved_comments"], 1)
        self.assertEqual(doc.network("Signals", 2, False)[0]["network_comments"], labels)
        self.assertEqual(doc.network("Signals", 3, False)[0]["topology"]["stages"], NETWORK["stages"])
        doc, _ = self.change(
            doc, "transfer", action="copy", name="Signals", number=2, count=1, target="Main", position=1
        )
        self.assertEqual(doc.network("Main", 1, False)[0]["network_comments"], labels)
        doc = splice(doc, 1, 1, [])
        self.assertFalse(_notes(_blocks(doc)[0].local[62], _blocks(doc)[0].records))

    def test_same_block_post_removal_positions(self):
        doc = self.build()
        moved, _ = self.change(
            doc, "transfer", name="#1", number=1, count=2, target="#1", position=2, action="move"
        )
        self.assertEqual(moved.network("#1", 2, False)[0]["network_comments"][0], "Sequence")
        for count, pos, target in [(3, 1, "Signals"), (2, 3, "Main"), (0, 1, "Main"), (1, 0, "Signals")]:
            with self.assertRaises(ValueError):
                doc.edit(
                    "transfer",
                    name="Main",
                    number=1,
                    count=count,
                    target=target,
                    position=pos,
                    action="move",
                )

    def test_corrupt_note_link_rejects_relocation(self):
        doc = self.build()
        raw = bytearray(doc.data)
        raw.extend(bytes(16 - len(raw) % 16))
        at = doc.refs[doc.sections[62][0]]
        struct.pack_into(">I", raw, at + 32, 1)
        broken = Native(bytes(raw), self.provider)
        self.assertIsNone(broken.network("#1", 1, False)[0]["network_comments"])
        with self.assertRaisesRegex(ValueError, "注释"):
            broken.edit("splice", name="Main", number=1, remove_count=0, networks=[RUNG])

    def test_mixed_relocation_explicit_and_special_preserved(self):
        doc = self.build()
        blocks = _blocks(doc)
        w, g, _ = blocks[0].records[-1]
        blocks[0].records[-1] = (w, g, 0x201)
        _, doc = rebuild(doc, blocks)
        args = dict(name="Main", number=1, remove_count=0, networks=[RUNG])
        with self.assertRaisesRegex(ValueError, "混合"):
            doc.edit("splice", **args)
        changed, _ = self.change(doc, "splice", **args, allow_relocation=True)
        self.assertEqual(_blocks(changed)[0].records[-1], blocks[0].records[-1])
        self.assertEqual(changed.network("Main", 2, False)[0]["network_comments"][0], "Sequence")
        with self.assertRaisesRegex(ValueError, "特殊"):
            changed.edit(
                "splice", name="Main", number=4, remove_count=1, networks=[{}], allow_relocation=True
            )

    def test_edit_nested_branch_and_operands_together(self):
        doc = self.build()
        changes = deepcopy(EDITS)
        out, info = self.change(doc, "branches", name="Main", number=2, edits=changes)
        self.assertEqual(changes, EDITS)
        self.assertFalse(info["redrawn"])
        self.assertEqual(out.select("Main", 2).count, 41)
        tree = out.network("Main", 2, False)[0]["topology"]
        self.assertEqual(tree["outputs"][1]["branches"][1]["operands"][1], "K5")
        self.assertEqual(tree["stages"][1][2], ["R6", "R7"])
        self.assertEqual(tree["outputs"][3]["coil"], "R21")
        self.assertEqual(out.select("Main", 3).start, 41)
        self.assertEqual(_blocks(doc)[1], _blocks(out)[1])

    def test_partial_invalid_patch_leaves_session_untouched(self):
        definition = spec("FP_XH_T")
        created = self.ws.create_gr7("Base", plan(definition)[0]["plan_sha256"], definition)
        self.ws.load(created["path"])
        for change in [
            dict(index=0),
            dict(index=True),
            dict(path=["outputs", 0]),
            dict(path=["bad"]),
            dict(remove_count=-1),
            dict(items=[{"coil": "X0"}]),
            dict(path=["stages", 1]),
        ]:
            with self.assertRaises(ValueError):
                self.ws.stage_fpx(
                    created["sha256"],
                    "branches",
                    name="Main",
                    number=2,
                    edits=[EDITS[0], EDITS[-1] | change],
                )
            self.assertFalse(self.ws.dirty)
            self.assertEqual(self.ws.opened.sha256, created["sha256"])

    def test_native_layout_requires_both_image_and_word_equivalence(self):
        doc = self.build()
        layout = describe_layout(doc.select("Main", 2))
        out, _ = self.change(
            doc, "splice", name="Main", number=3, remove_count=1, networks=[{"layout": layout}]
        )
        self.assertEqual(_blocks(out)[0].records[1], _blocks(out)[0].records[2])
        layout["cells"][0]["links"] = 0
        with self.assertRaises(ValueError):
            doc.edit("splice", name="Main", number=3, remove_count=1, networks=[{"layout": layout}])
        with self.assertRaises(ValueError):
            doc.edit(
                "splice",
                name="Main",
                number=3,
                remove_count=1,
                networks=[{"layout": describe_layout(doc.select("Main", 1))}],
            )

    def test_noncanonical_redraw_requires_explicit_permission(self):
        doc = self.build()
        blocks = _blocks(doc)
        words, grid, marker = blocks[0].records[1]
        blocks[0].records[1] = (words, grid + blocks[0].records[-1][1], marker)
        _, doc = rebuild(doc, blocks)
        meta, _ = doc.network("Main", 2, False)
        self.assertIsNone(meta["topology"])
        self.assertEqual(meta["redraw_topology"]["stages"], NETWORK["stages"])
        args = dict(name="Main", number=2, edits=EDITS, allow_relocation=True)
        with self.assertRaisesRegex(ValueError, "redraw"):
            doc.edit("branches", **args)
        out, report = self.change(doc, "branches", **args, redraw=True)
        self.assertTrue(report["redrawn"])
        self.assertTrue(out.network("Main", 2, False)[0]["topology"])

    def test_creation_isolated_from_staged_work_and_disk_integrity(self):
        token = plan({})[0]["plan_sha256"]
        saved = self.ws.create_gr7("Base", token, {})
        self.ws.load(saved["path"])
        changed = self.ws.stage_fpx(saved["sha256"], "program", action="add", name="Other")
        second = self.ws.create_gr7("Independent", token, {})
        self.assertTrue(self.ws.dirty)
        self.assertEqual(self.ws.opened.sha256, changed["sha256"])
        with self.assertRaises(ValueError):
            self.ws.stage_fpx(saved["sha256"], "program", action="delete", name="Other")
        self.assertTrue(self.ws.verify_saved(second["path"])["same_program"])
        file = Path(second["path"])
        report = json.loads(file.with_name("review.json").read_text(encoding="utf8"))
        self.assertEqual(report["manifest_version"], 4)
        self.assertNotIn(str(self.params), str(report))
        file.write_bytes(self.ws.opened.binary)
        check = self.ws.verify_saved(file)
        self.assertFalse(check["same_binary"])
        self.assertFalse(check["same_program"])

    def test_profile_can_replay_pb_plan_without_vendor(self):
        out = self.ws.create_gr7("Plan", plan({})[0]["plan_sha256"], {})
        file = Path(out["path"])
        profile = self.folder / "test.fpxprofile"
        args = dict(action="add", name="Second", networks=[RUNG, {}])
        prepare(file, profile, [[dict(operation="program", args=args)]], self.provider)
        decoder = load_profile(profile)
        doc = Gr7File(file.read_bytes(), decoder).native()
        raw, second, _ = doc.edit("program", **args)
        self.assertEqual(Gr7File(raw, decoder).native().data, second.data)
        definition = spec("FP_XH_T")
        with self.assertRaises(ValueError):
            plan(definition, provider=decoder, plan_sha256=plan(definition)[0]["plan_sha256"])

    def test_real_stdio_workflow_with_test_provider(self):
        result = asyncio.run(run(self.folder / "stdio", "FP_XH_T", True, self.params))
        self.assertTrue(result["verified"])
        self.assertEqual((result["steps"], result["networks"]), (45, 8))


@unittest.skipUnless(fpx_codec.status()["available"], "GR7 local backend unavailable")
class Gr7DemoTests(unittest.TestCase):
    def test_public_branch_fixture(self):
        data = (HERE / "demo" / "Branch20.fpx").read_bytes()
        doc = Native.open(data)
        self.assertEqual([p["steps"] for p in doc.programs], [2, 41, 2])
        self.assertEqual([p["name"] for p in doc.programs], ["Inputs", "Main", "Signals"])
        self.assertEqual(doc.network("Inputs", 1, False)[0]["network_comments"][0], "Enable")
        self.assertEqual(set(k for k in doc.comments), {(2, 0), (2, 8), (2, 33)})
        self.assertEqual(doc.network("Main", 2, False)[0]["topology"]["outputs"][3]["coil"], "R21")
