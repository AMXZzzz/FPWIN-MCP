"""Migration plans describe configuration loss. Disk reviews keep field IDs only."""

import json
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import fp0r, model_change, new_project
from fpwin_mcp.catalog import Catalog
from fpwin_mcp.project import Project
from fpwin_mcp.workspace import Workspace


class ModelReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ws = Workspace([self.root], self.root / "copies")

    def migrate(self, spec, target, name):
        _, project = new_project.plan(spec)
        source = self.root / f"{name}_source.pro"
        source.write_bytes(project.binary)
        self.ws.load(source)
        plan, _ = self.ws.model_plan(target)
        self.assertTrue(plan["can_save"], plan["blockers"])
        saved = self.ws.save_model(name, plan["plan_sha256"], target)
        self.assertEqual(source.read_bytes(), project.binary)
        self.assertEqual(saved["affected_fields"], plan["affected_fields"])
        self.assertTrue(self.ws.verify_saved(saved["path"])["same_configuration"])
        text = Path(saved["path"]).with_name("review.json").read_text(encoding="utf-8")
        review = json.loads(text)
        self.assertEqual(review["plan_sha256"], plan["plan_sha256"])
        self.assertEqual(review["non_default_fields"], plan["non_default_fields"])
        self.assertEqual(review["affected_fields"], [row["id"] for row in plan["affected_fields"]])
        return text, {row["id"]: row for row in plan["affected_fields"]}

    def test_removed_network_values_stay_in_the_client_report(self):
        settings = {"system:556": "192.168.1.19", "system:572": "old-sntp.example"}
        for target, name in ((model_change.T, "ToT"), (fp0r.MODEL, "ToFP0R")):
            with self.subTest(target=target):
                text, rows = self.migrate({"settings": settings}, target, name)
                field = "value" if target == model_change.T else "before"
                for key, value in settings.items():
                    self.assertEqual(rows[int(key.split(":")[1])][field], value)
                    self.assertNotIn(value, text)

    def test_cross_family_defaults_and_old_station_stay_in_the_client_report(self):
        spec = {"model": "FP0R16", "serial": {"COM1": {"station": 12}}}
        text, rows = self.migrate(spec, model_change.ET, "ToET")
        self.assertEqual((rows[330]["before"], rows[330]["after"]), ("12", "1"))
        self.assertNotIn(rows[556]["after"], text)

    def test_sensitive_caption_hides_value_even_in_preview(self):
        project = new_project.blank()
        db = Catalog(project.binary)
        record = project.sysrows[project.config.rows[572].key]
        db.replace_declaration(record, model_change._system(572, "Password", "synthetic-redaction-test"))
        source = Project(db.finish())
        for target in (model_change.T, fp0r.MODEL):
            with self.subTest(target=target):
                preview, _ = model_change.plan(source, {}, target)
                self.assertNotIn("synthetic-redaction-test", json.dumps(preview))
