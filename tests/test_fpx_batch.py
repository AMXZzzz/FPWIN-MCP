import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp import fpx_batch, fpx_codec, fpx_project
from fpwin_mcp.fpx_defaults import MODELS
from fpwin_mcp.fpx_program import inspect_body
from fpwin_mcp.workspace import Workspace
from tests.test_gr7_21 import control, sample

EDITS = [
    dict(operation="program", name="PB1", action="rename", new_name="Main"),
    dict(operation="program", name="Aux", action="add"),
    dict(
        operation="splice",
        name="Main",
        number=1,
        remove_count=1,
        networks=[
            dict(comment="测试"),
            dict(stages=["X0", [["R0"], ["R1", "/R2"]]], outputs=[dict(coil="Y1")]),
        ],
    ),
    dict(
        operation="branches",
        name="Main",
        number=2,
        edits=[dict(path=["stages", 2], index=3, remove_count=0, items=[["R3"]])],
    ),
    dict(operation="transfer", name="Main", number=2, count=1, target="Aux", position=1, action="copy"),
    dict(operation="device", name="Aux", number=1, row=1, column=10, address="Y2"),
    dict(operation="rung", name="Aux", number=2, contacts=["R0"], coil="R4"),
    dict(operation="comment", address="X0", comment="运行"),
    dict(operation="comment", address="Y2", comment="输出"),
]


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.object(fpx_codec, "transform", side_effect=AssertionError("unexpected DLL"))
        )

    def test_no_backend_for_all_profiles(self):
        before = deepcopy(EDITS)
        for model in MODELS:
            with self.subTest(model=model):
                spec = dict(model=model)
                preview = fpx_batch.preview(spec, EDITS, "Aux")
                self.assertEqual(spec, dict(model=model))
                self.assertEqual(EDITS, before)
                self.assertEqual(preview["batch"]["count"], len(EDITS))
                self.assertEqual(preview["source_plan_sha256"], fpx_project.plan(spec)[0]["plan_sha256"])
                self.assertEqual(
                    preview["plan_sha256"], fpx_project.plan(preview["spec"])[0]["plan_sha256"]
                )
                self.assertTrue(preview["matching_except_timestamps"])
                self.assertTrue(preview["reassembled"])
                self.assertFalse(preview["saved"])
                body = inspect_body(body=preview["body"])
                self.assertEqual(body["drawing_sha256"], preview["drawing_sha256"])
                self.assertEqual(body["items"][0]["definition"]["outputs"][0]["coil"], "Y2")
                self.assertEqual(body["items"][1]["definition"]["coil"], "R4")
                self.assertEqual(preview["spec"]["io_comments"], {"X0": "运行", "Y2": "输出"})

    def test_can_continue_from_previous_definition(self):
        spec = fpx_batch.preview({}, EDITS)["spec"]
        plain = fpx_batch.preview(spec)
        self.assertEqual(plain["spec"], spec)
        self.assertIsNot(plain["spec"]["programs"], spec["programs"])
        self.assertEqual(plain["plan_sha256"], fpx_project.plan(plain["spec"])[0]["plan_sha256"])
        preview = fpx_batch.preview(
            spec,
            [
                dict(operation="program", action="clone", name="Main", new_name="Spare"),
                dict(operation="program", action="move", name="Aux", position=1),
                dict(operation="program", action="delete", name="Main"),
                dict(operation="program", action="enable", name="Spare", enabled=True),
            ],
        )
        self.assertEqual([p["name"] for p in preview["spec"]["programs"]], ["Aux", "Spare"])
        self.assertEqual(preview["spec"]["programs"][1]["networks"][0], dict(comment="测试"))
        self.assertTrue(preview["spec"]["programs"][1]["enabled"])

    def test_linked_controls(self):
        doc = sample()
        other, _ = fpx_batch.apply_edits(
            doc,
            [
                dict(operation="linked_control", name="Main", number=1, offset=0, index=1, operand="8"),
                dict(operation="linked_control", name="Main", number=2, offset=0, index=1, operand="9"),
            ],
        )
        self.assertTrue(other.defer_encoding)
        self.assertFalse(doc.defer_encoding)
        self.assertEqual(other.refs, doc.refs)
        self.assertEqual(other.select("Run", 1).words.hex(), "ff09")

    def test_swap_control_numbers_without_temporary_id(self):
        from fpwin_mcp.fpx import Native
        from fpwin_mcp.fpx_control import groups
        from fpwin_mcp.fpx_defaults import defaults

        source = sample()
        blocks = fpx_project._blocks(source)
        blocks[0].records.insert(2, control(2, 24, "f8f6 fa02"))
        blocks[1].records.extend([control(2, 11, "ff02"), control(0, 30, "f8fd")])
        original = Native(
            fpx_project._assemble(
                source.profile, blocks, defaults(source.profile), fpx_project._address_table({})
            )
        )
        a = dict(family="subroutine", before=1, after=2)
        b = dict(family="subroutine", before=2, after=1)
        master = dict(family="master", before=2, after=1)

        def apply(mapping):
            return fpx_batch.apply_edits(original, [dict(operation="control_map", mapping=mapping)])

        after, log = apply([a, b, master])
        self.assertEqual(log["operations"][0]["change"]["changed_networks"], 6)
        self.assertEqual(after.select("Main", 2).words.hex(), "f8f6fa02")
        self.assertEqual(after.select("Main", 3).words.hex(), "f8f6fa01")
        self.assertEqual(after.select("Main", 4).words.hex(), "f8f1fa01")
        self.assertEqual(after.select("Run", 1).words.hex(), "ff02")
        self.assertEqual(after.select("Run", 3).words.hex(), "ff01")
        self.assertTrue(all(g["can_renumber"] for g in groups(after)["items"]))
        self.assertEqual(after.refs, original.refs)
        for bad in [
            [a],
            [a, a],
            [a | dict(after=3), b | dict(after=3)],
            [b | dict(before=True)],
            [a | dict(family="unknown")],
            [master | dict(after=-1)],
            [],
        ]:
            self.assertRaises(ValueError, apply, bad)
        self.assertEqual(original.select("Run", 1).words.hex(), "ff01")

    def test_invalid_edits_and_cancelled_out(self):
        for bad in [
            [],
            [EDITS[0]] * 65,
            [dict(operation="batch", edits=[])],
            [dict(operation="device", name="PB1", number=True)],
            [EDITS[0], dict(operation="program", action="rename", name="Main", new_name="PB1")],
            [EDITS[0], dict(operation="program", action="rename", name="PB1", new_name="Other")],
            [EDITS[0], dict(operation="program", action="delete", name="Main")],
            [dict(operation="program", action="delete", name="PB1", extra=True)],
        ]:
            with self.subTest(bad=bad[:2]):
                self.assertRaises(ValueError, fpx_batch.preview, {}, bad)
        self.assertRaises(ValueError, fpx_batch.preview, {}, None, "Unknown")

    def test_only_commit_when_every_step_succeeds(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        profile = root / "test.fpxparam"
        profile.write_bytes(os.urandom(32))
        ws = Workspace([root], root / "copies", fpx_profile=profile)
        base = ws.create_gr7("Start", fpx_project.plan({})[0]["plan_sha256"], {})
        path = Path(base["path"])
        raw = path.read_bytes()
        ws.load(path)
        with patch.object(fpx_project, "_encode", wraps=fpx_project._encode) as encode:
            staged = ws.stage_fpx(base["sha256"], "batch", edits=EDITS)
            self.assertEqual(encode.call_count, 1)
            self.assertFalse(ws.fpx().defer_encoding)
            previous = ws.preview()
            snapshot = ws.opened
            invalid = [dict(operation="program", action="delete", name="Main")] * 2
            with self.assertRaisesRegex(ValueError, "第 2 项"):
                ws.stage_fpx(staged["sha256"], "batch", edits=invalid)
            self.assertIs(ws.opened, snapshot)
            self.assertEqual(ws.preview(), previous)
            self.assertEqual(encode.call_count, 1)
            self.assertRaises(ValueError, ws.stage_fpx, base["sha256"], "batch", edits=EDITS)
        saved = ws.save("Revised", previous["diff_sha256"])
        self.assertTrue(ws.verify_saved(saved["path"])["same_program"])
        ws.load(saved["path"])
        self.assertEqual(fpx_project.export_spec(ws.fpx())["spec"], fpx_batch.preview({}, EDITS)["spec"])
        self.assertEqual(path.read_bytes(), raw)

    def test_before_and_after_diff_and_pagination(self):
        from tests.test_gr7_scans import bit

        spec = dict(programs=[dict(name="Main", networks=[bit("X0", "R0")])])
        edits = [
            dict(
                operation="splice",
                name="Main",
                number=1,
                remove_count=1,
                networks=[bit("/X0", "R0"), bit("X1", "R0")],
            )
        ]
        args = dict(points=["R0"], bit_values={"X0": True, "X1": True}, scans=[{}, {"X1": False}])
        initial = deepcopy((spec, edits, args))
        w = Workspace([Path("demo").resolve()], read_only=True)
        preview = w.inspect_fpx_batch(edits, spec, **args, limit=1)
        summary = preview["comparison"]
        self.assertEqual((summary["first_difference"], summary["next_offset"]), (1, 1))
        self.assertEqual(summary["items"], [dict(cycle=1, writes={"R0": {"before": 1, "after": 2}})])
        self.assertEqual((summary["value_change_cycles"], summary["write_change_cycles"]), (1, 2))
        self.assertEqual(preview["after"]["networks"], 2)
        page = w.inspect_fpx_batch(edits, spec, **args, offset=1)
        self.assertEqual(page["batch_sha256"], preview["batch_sha256"])
        self.assertEqual(
            page["comparison"]["items"][0]["values"]["R0"], {"before": True, "after": False}
        )
        self.assertFalse(preview["staged"] or preview["hardware_access"] or preview["saved"])
        self.assertEqual(initial, (spec, edits, args))
        self.assertIsNone(w.project)
        self.assertRaises(ValueError, w.inspect_fpx_batch, edits, spec, bit_values={})

    def test_compare_edge_history_is_explicit_per_layout(self):
        edge = dict(stages=["X0", dict(edge="DF")], outputs=[dict(coil="R0")])
        spec = dict(programs=[dict(name="Main", networks=[edge])])
        edits = [
            dict(operation="splice", name="Main", number=1, remove_count=0, networks=[dict(comment="A")])
        ]
        args = dict(points=["R0"], bit_values={}, scans=[{"X0": True}, {}], edge_memory={"1/1/1": False})
        w = Workspace([Path("demo").resolve()], read_only=True)
        with self.assertRaisesRegex(ValueError, "修改后扫描失败"):
            w.inspect_fpx_batch(edits, spec, **args)
        result = w.inspect_fpx_batch(edits, spec, after_edge_memory={"1/2/1": False}, **args)
        self.assertEqual(result["comparison"]["total"], 0)
        self.assertIsNone(result["comparison"]["first_difference"])

    def test_preview_is_not_a_write_and_binds_edits(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        profile = root / "test.fpxparam"
        profile.write_bytes(os.urandom(32))
        out = root / "copies"
        w = Workspace([root], out, fpx_profile=profile)
        source = w.create_gr7("Start", fpx_project.plan({})[0]["plan_sha256"], {})
        path = Path(source["path"])
        readonly = Workspace([root], read_only=True, fpx_profile=profile)
        readonly.load(path)
        w.load(path)
        raw = path.read_bytes()
        with patch.object(fpx_project, "_encode", wraps=fpx_project._encode) as encode:
            token = readonly.inspect_fpx_batch(EDITS)["batch_sha256"]
            self.assertFalse(readonly.dirty)
            self.assertEqual(token, w.inspect_fpx_batch(EDITS)["batch_sha256"])
            self.assertNotEqual(token, w.inspect_fpx_batch(EDITS, spec={})["batch_sha256"])
            with self.assertRaisesRegex(ValueError, "批次摘要"):
                w.stage_fpx(source["sha256"], "batch", edits=EDITS[:-1], batch_sha256=token)
            self.assertFalse(w.dirty)
            encode.assert_not_called()
            result = w.stage_fpx(source["sha256"], "batch", edits=EDITS, batch_sha256=token)
            self.assertEqual(result["change"]["batch_sha256"], token)
            self.assertEqual(encode.call_count, 1)
            self.assertEqual(raw, path.read_bytes())
            path.write_bytes(raw + b"changed")
            self.assertRaisesRegex(ValueError, "源文件已变化", readonly.inspect_fpx_batch, EDITS)
