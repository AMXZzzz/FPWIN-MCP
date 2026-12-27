"""Synthetic native FP0R files and loss-aware cross-family conversion."""

import struct
import tempfile
import unittest
from pathlib import Path

from examples.verify_v018 import SPEC
from fpwin_mcp import fp0r, model_change, new_project, variable_edits
from fpwin_mcp.analysis import address_issues, word_count
from fpwin_mcp.catalog import Catalog
from fpwin_mcp.model_change import ET, T, plan
from fpwin_mcp.project import PRO775, VERSION, Project
from fpwin_mcp.slots import PAGE
from fpwin_mcp.workspace import Workspace
from tests.test_native_edit import DEMO
from tests.test_new_project import application

F = fp0r.MODEL


def location(typ, start, name="Measured"):
    family = "MD" if typ in ("DINT", "TIME") else "MW"
    return dict(name=name, type=typ, address=f"%{family}5.{start}")


class CompactTests(unittest.TestCase):
    def test_cpu_and_partition_layouts(self):
        for version in (PRO775, VERSION):
            p = new_project.blank(version, F)
            self.assertEqual(new_project.plan(dict(model="FP0R16", version=version))[1].binary, p.binary)
            self.assertEqual((p.plc, p.version), (F, version))
            self.assertTrue(p.config.fp0r)
            self.assertFalse(p.config.profile or p.config.problems or p.tasks or p.sources)
            self.assertEqual(set(p.config.rows), fp0r.CODES)
            self.assertEqual(len(p.config.rows), 79)
            self.assertEqual(p.config.mirrors[107], 12000)
            self.assertEqual(len(p.content(42)), 3514)
            self.assertFalse(any(x[2] in {25, 31} for x in p.objects.values()))
            self.assertIsNone(p.cached_steps())
            self.assertEqual(Catalog(p.binary).finish(), p.binary)
        for name in ("FP0R", "FP0R32", "C32"):
            with self.assertRaises(ValueError):
                new_project.plan(dict(model=name))

    def test_require_matching_cpu_before_writing(self):
        p = new_project.blank(model=F)
        for at in (22, 34, 38, 362):
            raw = bytearray(p.content(37))
            raw[at] ^= 1
            db = Catalog(p.binary)
            model_change._content(db, 37, bytes(raw), p.contents[37])
            src = Project(db.finish())
            self.assertFalse(src.config.fp0r)
            with self.assertRaises(ValueError):
                src.config.serial_changes("COM1", station=3)
            self.assertFalse(plan(src, {}, ET)[0]["can_save"])

    def test_station_edits_preserve_other_serial_fields(self):
        orig = new_project.blank(model=F)
        _, p = new_project.plan(dict(model=F, serial={"TOOL": {"station": 2}, "COM1": {"station": 12}}))
        ports = p.config.serial_ports(False)["ports"]
        self.assertEqual(set(ports), {"TOOL", "COM1"})
        self.assertEqual(
            {i for i, r in p.config.rows.items() if r.raw != orig.config.rows[i].raw}, {310, 330}
        )
        for port, n in (("TOOL", 2), ("COM1", 12)):
            self.assertEqual(ports[port]["station"]["value"], n)
            self.assertTrue(ports[port]["station"]["editable"])
            self.assertFalse(p.config.serial_ports(True)["ports"][port]["station"]["editable"])
            for field in ("baud_rate", "protocol"):
                self.assertTrue(ports[port][field]["editable"])
                self.assertIn(ports[port][field]["value"], ports[port][field]["choices"])
            for args in (
                dict(station=0),
                dict(station=100),
                dict(station=True),
                dict(baud_rate=230400),
                dict(protocol="PLC_link"),
            ):
                with self.assertRaises(ValueError):
                    p.config.serial_changes(port, **args)
        for extra in (
            dict(channels={"0": True}),
            dict(serial={"COM0": {"station": 12}}),
            dict(settings={"system:338": "#7"}),
        ):
            with self.assertRaises(ValueError):
                new_project.plan(dict(model=F, **extra))

    def test_dt_range_new_edit_and_conversion(self):
        for typ, span in (("WORD", 1), ("TIME", 2), ("DINT", 2), ("ARRAY [1..16] OF WORD", 16)):
            with self.subTest(typ=typ):
                start = 12315 - span
                _, p = new_project.plan(dict(model=F, global_variables=[location(typ, start)]))
                self.assertFalse([x for x in address_issues(p) if x["level"] == "error"])
                bad = location(typ, start + 1)
                with self.assertRaisesRegex(ValueError, "DT12314"):
                    new_project.plan(dict(model=F, global_variables=[bad]))
                if span <= 2:
                    with self.assertRaisesRegex(ValueError, "DT12314"):
                        variable_edits.plan(p, {}, "GVL", changes=[bad])
                _, large = new_project.plan(dict(global_variables=[bad]))
                report, candidate = plan(large, {}, F)
                self.assertIsNone(candidate)
                self.assertIn("DT12314", report["blockers"][0])

    def test_time_collision_in_both_declaration_orders(self):
        self.assertEqual(word_count("ARRAY[0..1] OF TIME", {}), 4)
        pair = [location("TIME", 100), location("ARRAY [0..3] OF WORD", 101, "BytesRx")]
        for rows in (pair, pair[::-1]):
            with self.assertRaisesRegex(ValueError, "重叠"):
                new_project.plan(dict(model=F, global_variables=rows))

    def test_repeated_switches_redistribute_live_rows(self):
        for v in (PRO775, VERSION):
            for count in (0, 100):
                _, p = new_project.plan(
                    dict(
                        model=F,
                        version=v,
                        global_variables=[
                            dict(name=f"DemoSignal_{i}", type="WORD") for i in range(count)
                        ],
                    )
                )
                origin = p
                for t in (ET, F, T, ET, F, ET, T, F):
                    report, p = plan(p, {}, t)
                    self.assertTrue(report["can_save"], report["blockers"])
                    self.assertEqual(p.plc, t)
                    self.assertEqual(p.entries, origin.entries)
                    catalog = Catalog(p.binary)
                    for page, upper in catalog.pages[5]:
                        self.assertGreater(struct.unpack_from("<H", p.binary, page + 26)[0], 0)
                        marker = page + 36 + ((PAGE - 36) // 8 - 1) * 8 + 4
                        self.assertEqual(p.binary[marker : marker + 4], upper)

    def test_tasks_and_application_retained(self):
        for spec in (application(model=F), SPEC):
            _, original = new_project.plan(spec)
            for t in (ET, T):
                report, p = plan(original, {}, t)
                self.assertTrue(report["can_save"], report["blockers"])
                self.assertEqual(report["field_action"], "reset_controller_defaults")
                self.assertFalse(report["uses_template"] or report["compiled_by_mcp"])
                self.assertTrue(report["requires_full_compile"])
                self.assertEqual(
                    p.config.rows[330].value, new_project.blank(model=t).config.rows[330].value
                )
                for q in (p, plan(p, {}, F)[1]):
                    self.assertEqual(q.sources, original.sources)
                    self.assertEqual(q.entries, original.entries)
                    self.assertEqual(q.task_details, original.task_details)
                    self.assertEqual(getattr(q, "charts", {}), getattr(original, "charts", {}))
                    self.assertEqual(q.content(54), original.content(54))

    def test_exposes_retention_and_config_loss(self):
        _, p = new_project.plan(
            dict(model=F, serial={"COM1": {"station": 12}}, global_variables=[location("WORD", 12001)])
        )
        report, q = plan(p, {}, ET)
        self.assertEqual(report["non_default_fields"], [330])
        self.assertEqual(report["retention_impact_counts"], {"becomes_non_hold": 1})
        self.assertEqual(
            next(row for row in report["affected_fields"] if row["id"] == 330)["before"], "12"
        )
        self.assertNotEqual(q.config.mirrors[107], p.config.mirrors[107])
        self.assertFalse(plan(p, {})[0]["can_save"])
        self.assertEqual(set(plan(p, {})[0]["available_targets"]), set(model_change.MODELS) - {F})

    def test_reject_custom_motion_or_ethernet_and_unavailable_task(self):
        _, p = new_project.plan(dict(channels={"0": True}))
        self.assertIn("PMX", plan(p, {}, F)[0]["blockers"][0])
        p = new_project.blank(model=ET)
        db = Catalog(p.binary)
        model_change._content(db, 56, p.content(56)[:-1] + b"x", p.contents[56])
        self.assertIn("EtherNet/IP", plan(Project(db.finish()), {}, F)[0]["blockers"][0])
        _, p = new_project.plan(
            application(model=F, bindings=[dict(task="Interrupt 8", program="MainCycle")])
        )
        self.assertIn("Interrupt 8", plan(p, {}, ET)[0]["blockers"][0])

    def test_compiled_cache_is_not_used_for_target(self):
        for file in ("Mixed.pro", "Legacy.pro"):
            p = Project((DEMO / file).read_bytes())
            self.assertEqual(p.cached_steps(), 35)
            report, q = plan(p, {}, F)
            self.assertEqual(report["compiled_cache_cleared"], [50])
            self.assertIsNone(q.cached_steps())
            self.assertEqual(q.sources, p.sources)
            self.assertEqual(q.content(50), new_project.blank(model=F).content(50))

    def test_only_approved_target_writes_and_reopens(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        w = Workspace([root], root / "copies")
        path = root / "FromFP0R.pro"
        _, src = new_project.plan(SPEC)
        path.write_bytes(src.binary)
        w.load(path)
        r, _ = w.model_plan(ET)
        with self.assertRaisesRegex(ValueError, "计划"):
            w.save_model("Wrong", r["plan_sha256"], T)
        self.assertFalse((root / "copies" / "Wrong").exists())
        result = w.save_model("Cycle", r["plan_sha256"], ET)
        self.assertTrue(w.verify_saved(result["path"])["same_objects"])
        self.assertEqual(path.read_bytes(), src.binary)
        w.load(result["path"])
        self.assertEqual(w.current.charts, src.charts)
        self.assertEqual(w.current.plc, ET)
