"""Round trips and rejection paths for the native FP-XH ET/T pair."""

import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import model_change
from fpwin_mcp.catalog import Catalog
from fpwin_mcp.model_change import ET, T, plan
from fpwin_mcp.project import Project
from fpwin_mcp.workspace import Workspace
from tests.test_native_edit import DEMO, sample


class ModelTests(unittest.TestCase):
    def test_two_directions_preserve_code_and_metadata(self):
        for path in ("Mixed.pro", "Legacy.pro"):
            p = Project((DEMO / path).read_bytes())
            report, q = plan(p, {}, T)
            self.assertTrue(report["can_save"], report)
            self.assertFalse(report["uses_template"])
            self.assertFalse(report["compiled_by_mcp"])
            self.assertEqual(len(report["affected_fields"]), 136)
            self.assertEqual(report["non_default_fields"], [])
            self.assertEqual(q.plc, T)
            self.assertEqual(q.version, p.version)
            self.assertEqual(len(q.config.rows), 148)
            self.assertFalse(any(t == 31 for _, _, t in q.objects.values()))
            self.assertEqual(q.entries, p.entries)
            self.assertEqual(q.sources, p.sources)
            self.assertEqual(q.tasks, p.tasks)
            self.assertEqual(q.config.pmx.raw, p.config.pmx.raw)
            self.assertTrue(q.config.profile)
            self.assertEqual(len(Catalog(q.binary).rows[4]), 136)
            report, r = plan(q, {}, ET)
            self.assertTrue(report["can_save"], report)
            self.assertEqual(report["field_action"], "add_defaults")
            self.assertEqual(r.config.stamp["fields"], p.config.stamp["fields"])
            self.assertEqual(r.content(r.config.memory_key), p.content(p.config.memory_key))
            self.assertEqual(r.sources, p.sources)
            self.assertEqual(len(Catalog(r.binary).rows[4]), 0)
            self.assertTrue(plan(r, {}, T)[0]["can_save"])
            self.assertEqual(p.binary, (DEMO / path).read_bytes())

    def test_legacy_726_both_directions(self):
        import struct

        p = Project((DEMO / "Legacy.pro").read_bytes())
        k = p.config.memory_key
        for src, dst in [(0x834, 0x836), (0xC14, 0xC14)]:
            memory = bytearray(p.content(k))
            del memory[378:382]
            struct.pack_into("<I", memory, 22, 0xFFFFFFFE)
            struct.pack_into("<I", memory, 362, src)
            db = Catalog(p.binary)
            model_change._content(db, k, bytes(memory), p.contents[k])
            original = Project(db.finish())
            r, q = plan(original, {}, T)
            self.assertTrue(r["can_save"], r)
            self.assertEqual(r["record_bytes"], 726)
            self.assertEqual(q.config.model_code, dst)
            self.assertEqual(plan(q, {}, ET)[1].content(k), memory)

    def test_preserves_custom_program_and_marks_nondefault_config(self):
        p = sample(Project((DEMO / "Mixed.pro").read_bytes()))
        p = Project(p.render({}, settings={"system:556": "192.168.1.19", "system:330": "12"}))
        report, q = plan(p, {}, T)
        self.assertEqual(report["non_default_fields"], [556])
        self.assertTrue(
            any(r["id"] == 556 and r["value"] == "192.168.1.19" for r in report["affected_fields"])
        )
        self.assertEqual(q.config.rows[330].value, "12")
        self.assertEqual(p.entries, q.entries)
        self.assertEqual(p.sources, q.sources)
        self.assertEqual(p.tasks, q.tasks)
        self.assertEqual(p.config.host, q.config.host)
        self.assertEqual(p.config.mirrors, q.config.mirrors)

    def test_unknown_layout_and_ethernet_customization_block(self):
        p = Project((DEMO / "Mixed.pro").read_bytes())
        for target in ("FP0", ET):
            r, q = plan(p, {}, target)
            self.assertIsNone(q)
            self.assertTrue(r["blockers"])
        original = p.content(56)
        changed = Catalog(p.binary)
        model_change._content(changed, 56, original[:-1] + b"x", p.contents[56])
        r, q = plan(Project(changed.finish()), {}, T)
        self.assertFalse(r["can_save"])
        self.assertIn("自定义", r["blockers"][0])
        self.assertIsNone(q)
        self.assertEqual(original, model_change.EMPTY_NETWORK)

    def test_saved_manifest_and_confined_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            p = Workspace([DEMO], root)
            p.load("Mixed.pro")
            report, candidate = p.model_plan()
            with self.assertRaisesRegex(ValueError, "计划"):
                p.save_model("a", "0" * 64, T)
            saved = p.save_model("a", report["plan_sha256"], T)
            self.assertEqual(candidate.binary, Path(saved["path"]).read_bytes())
            self.assertEqual(p.current.plc, ET)
            self.assertTrue(p.verify_saved(saved["path"])["same_configuration"])
            ro = Workspace([DEMO], read_only=True)
            ro.load("Mixed.pro")
            with self.assertRaisesRegex(ValueError, "只读"):
                ro.save_model("b", report["plan_sha256"], T)
