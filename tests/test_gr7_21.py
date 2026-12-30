"""Offline, synthetic GR7 settings and verified control references."""

import unittest
from unittest.mock import patch

from fpwin_mcp import fpx_control
from fpwin_mcp.fpx import Native
from fpwin_mcp.fpx_defaults import MODELS, defaults
from fpwin_mcp.fpx_instructions import decode
from fpwin_mcp.fpx_project import Block, _address_table, _assemble, export_spec, plan
from tests.test_gr7_native import fields, move


def control(id_, dev, opcode):
    data = bytes.fromhex(opcode)
    return data, fields(10, [(id_, 0, dev, 0)], len(data) // 2), 512


def sample(extra=None):
    main = Block.new(dict(name="Main"))
    sub = Block.new(dict(name="Run"))
    main.records = [
        control(2, 19, "f8f0 fa02"),
        control(1, 24, "f8f6 fa01"),
        control(2, 20, "f8f1 fa02"),
        control(0, 27, "f8fa"),
    ]
    sub.records = [control(1, 11, "ff01"), control(0, 30, "f8fd")]
    if extra:
        main.records.insert(2, extra)
    profile = MODELS["FP0R16"]
    return Native(_assemble(profile, [main, sub], defaults(profile), _address_table({})), None)


class Controls(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("fpwin_mcp.fpx_codec.transform", side_effect=lambda data, **kw: data))

    def test_new_models(self):
        for model, profile in zip(
            ["FP0R16", "FP0R_C32", "FP0R_T32", "FP0R_F32"], range(70, 74), strict=True
        ):
            spec = dict(
                model=model,
                programs=[
                    dict(name="Main", networks=[dict(stages=["X0", "/R2"], outputs=[dict(coil="Y1")])])
                ],
            )
            report, _ = plan(spec)
            self.assertEqual(report["profile_code"], f"00c800{profile:02x}")
            _, p = plan(spec, plan_sha256=report["plan_sha256"])
            doc = p.native()
            self.assertEqual(doc.data[doc.sections[1][0] + 33], 16 if model == "FP0R16" else 32)
            self.assertEqual(len(doc.sections), 17)
            self.assertEqual(doc.programs[0]["steps"], 3)

    def test_full_project_spec(self):
        from examples.verify_v020 import spec

        for model in MODELS:
            request = spec(model)
            _, p = plan(request, plan_sha256=plan(request)[0]["plan_sha256"])
            doc = p.native()
            result = export_spec(doc)
            _, copy = plan(result["spec"], plan_sha256=result["plan_sha256"])
            self.assertEqual(copy.native().data[416:], doc.data[416:])
            self.assertEqual(copy.native().data[:362], doc.data[:362])
            altered = bytearray(doc.data + bytes(16 - len(doc.data) % 16))
            altered[doc.sections[1][0] + 94] ^= 1
            with self.assertRaises(ValueError):
                export_spec(Native(bytes(altered), None))

    def test_all_sites_and_offsets(self):
        doc = sample(control(1, 24, "f8f6 fa01"))
        rows = fpx_control.groups(doc)
        self.assertTrue(all(g["can_renumber"] for g in rows["items"]))
        _, result, change = doc.edit(
            "linked_control", name="Main", number=2, offset=0, index=1, operand="12"
        )
        self.assertEqual(change["changed_networks"], 3)
        self.assertEqual(result.refs, doc.refs)
        for pb, n in (("Main", 2), ("Main", 3), ("Run", 1)):
            self.assertEqual(decode(result.select(pb, n))[0]["operands"], ["12"])
        _, end, change = result.edit(
            "linked_control", name="Main", number=4, offset=0, index=1, operand="3"
        )
        self.assertEqual(change["changed_networks"], 2)
        self.assertEqual(decode(end.select("Main", 1))[0]["operands"], ["3"])

    def test_mismatches_and_collisions(self):
        for doc, operand in [
            (sample(), "1"),
            (sample(), "256"),
            (sample(control(1, 11, "ff01")), "2"),
            (sample(control(4, 24, "f8f6 fa04")), "4"),
            (sample(control(4, 24, "ffff fa04")), "5"),
        ]:
            with self.assertRaises(ValueError):
                doc.edit("linked_control", name="Main", number=2, offset=0, index=1, operand=operand)

    def test_edit_disabled_drawing_without_changing_code(self):
        active = Block.new(dict(name="Main"))
        b = Block.new(dict(name="Other", enabled=False, networks=[dict(contacts=["R1"], coil="R2")]))
        b.records[0] = (b"", b.records[0][1], 0x201)
        profile = MODELS["FP0R16"]
        doc = Native(_assemble(profile, [active, b], defaults(profile), _address_table({})), None)
        opts = dict(name="Other", number=1, row=1, column=1, address="R4")
        self.assertRaises(ValueError, doc.edit, "device", **opts)
        _, other, info = doc.edit("drawing_device", **opts)
        self.assertFalse(info["executable_changed"])
        self.assertFalse(other.programs[1]["enabled"])
        self.assertEqual(other.snapshot()["3"], doc.snapshot()["3"])
        self.assertEqual(other.network("Other", 1, False)[1][0]["operand"], "R4")
        self.assertRaises(ValueError, other.edit, "drawing_device", **(opts | dict(address="Y0")))

    def test_retained_drawing_transfer_only(self):
        b = Block.new(dict(name="Main", networks=[{}, {}]))
        b.records[1] = (b"", move()[1], 0x201)
        profile = MODELS["FP0R_T32"]
        doc = Native(_assemble(profile, [b], defaults(profile), _address_table({})), None)
        args = dict(action="copy", name="Main", number=2, count=1, target="Main", position=1)
        with self.assertRaises(ValueError):
            doc.edit("transfer", **args)
        _, other, _ = doc.edit("transfer", **args, allow_relocation=True)
        self.assertEqual(other.select("Main", 1).image, doc.select("Main", 2).image)
        self.assertEqual(other.programs[0]["steps"], 0)
