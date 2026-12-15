"""Regression checks for hardware configuration. All project bytes are artificial."""

import json
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp.configuration import config_delta, retention_changes
from fpwin_mcp.project import Project, uint
from fpwin_mcp.workspace import Workspace, sha
from tests.samples import asc, native


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.out = base / "copies"
        self.root = base / "input"
        self.root.mkdir()
        self.ws = Workspace([self.root], self.out)
        self.src = self.root / "a.pro"
        self.target = self.root / "b.pro"
        self.src.write_bytes(native(hardware={}))
        self.target.write_bytes(
            native(hardware={"ethernet": True, "source": "a := 9;\r\n", "dt": 26000})
        )
        self.ws.load(self.src)

    def modify(self, scope, **changes):
        return self.ws.set_settings(scope, changes, self.ws.current.config.sha256)

    def migrate(self):
        plan = self.ws.migration_plan(self.target, self.ws.read(self.target))[0]
        self.assertTrue(plan["template_compatible"], plan)
        return self.ws.stage_migration(self.target, plan["migration_sha256"])

    def save(self):
        return Path(self.ws.save("new", self.ws.preview()["diff_sha256"])["path"])

    def test_read_real_sections_without_fixed_record_numbers(self):
        c = self.ws.current.config
        self.assertEqual(c.summary()["memory_start"], {"WR": 480, "DT": 25500})
        self.assertEqual(c.summary()["model_code"], 0x836)
        self.assertEqual(c.public("system:330")["group"], "COM1")
        self.assertEqual(c.public("connection:SerialBaudRate")["value"], "115200")
        self.assertTrue(c.public("system:330")["editable"])
        self.assertTrue(c.public("system:338")["editable"])
        self.assertEqual(c.public("system:338")["decoded"], 115200)
        self.assertIsNone(c.public("system:900")["value"])
        self.assertNotIn("mock-secret", json.dumps(c.snapshot()))

    def test_configuration_pairs_by_field_not_row(self):
        other = Project(native(hardware={"first": 455}))
        self.assertEqual(config_delta(self.ws.current.config, other.config), [])
        self.assertEqual(other.config.sha256, self.ws.current.config.sha256)

    def test_all_port_encodings_and_profile_guards(self):
        for ethernet in (True, False):
            cfg = Project(native(hardware={"ethernet": ethernet, "full_serial": True})).config
            for port, mode, speed in [
                ("COM0", 522, 532),
                ("COM1", 331, 338),
                ("COM2", 351, 359),
                ("COM3", 604, 611),
            ]:
                self.assertEqual(
                    cfg.serial_changes(port, protocol="Modbus RTU"),
                    {str(mode): "#3" if mode in (522, 331) else "#2"},
                )
                self.assertEqual(cfg.serial_changes(port, protocol="MEWTOCOL-COM"), {str(mode): "#0"})
                for i, baud in enumerate((230400, 115200, 57600, 38400, 19200, 9600, 4800, 2400)):
                    self.assertEqual(cfg.serial_changes(port, baud_rate=baud), {str(speed): f"#{i}"})
                for args in (
                    {},
                    {"station": 0},
                    {"station": 100},
                    {"baud_rate": 1234},
                    {"protocol": "PLC_link"},
                    {"protocol": "general_purpose"},
                    {"protocol": "#3"},
                ):
                    self.assertRaises(ValueError, cfg.serial_changes, port, **args)
            self.assertRaises(ValueError, cfg.serial_changes, "COM4", station=2)
        unknown = Project(native(hardware={"code": 999})).config
        self.assertRaises(ValueError, unknown.serial_ports)
        self.assertNotIn("decoded", unknown.public("system:338"))
        unknown = Project(native(hardware={"baud": "#999"})).config
        self.assertFalse(unknown.public("system:338")["editable"])
        self.assertIsNone(unknown.serial_ports()["ports"]["COM1"]["baud_rate"]["value"])

    def test_serial_capacity_matches_actual_write(self):
        self.src.write_bytes(native(hardware={"tight": True}))
        self.ws.load(self.src)
        cfg = self.ws.current.config
        ranges = cfg.serial_ports()["ports"]["COM1"]["station"]["writable_ranges"]
        self.assertTrue(any(lo <= 1 <= hi for lo, hi in ranges))
        self.assertFalse(any(lo <= 12 <= hi for lo, hi in ranges))
        with self.assertRaisesRegex(ValueError, "压缩后"):
            self.ws.set_settings(
                "system", cfg.serial_changes("COM1", station=12, baud_rate=9600), cfg.sha256
            )
        self.assertFalse(self.ws.dirty)

    def test_review_copy_and_type_time_diagnostic(self):
        self.src.write_bytes(native(hardware={"type_time": 1700000000}))
        digest = self.ws.load(self.src)["sha256"]
        copy = self.ws.review_copy("baseline", digest)
        path = Path(copy["path"])
        self.assertEqual(self.ws.path, self.src)
        self.assertTrue(self.ws.verify_saved(path)["same_binary"])
        path.write_bytes(native(hardware={"type_time": 1700000001}))
        info = self.ws.verify_saved(path)
        self.assertFalse(info["same_configuration"])
        self.assertTrue(info["type_block_time_only"])
        self.assertEqual(info["changed_blocks"], ["21"])
        path.write_bytes(native(hardware={"type_time": 1700000001, "dt": 27000}))
        self.assertFalse(self.ws.verify_saved(path)["type_block_time_only"])
        self.modify("system", **{"330": "2"})
        self.assertRaises(ValueError, self.ws.review_copy, "dirty", digest)

    def test_configuration_and_code_with_two_sides(self):
        original = self.src.read_bytes()
        c = self.ws.current.config
        r = self.modify("connection", SerialComPortNumber="3", SerialBaudRate="9600")
        self.assertEqual(r["automatic_settings"], ["SerialAutoBaudRate"])
        with self.assertRaisesRegex(ValueError, "摘要"):
            self.ws.set_settings("system", {"330": "3"}, c.sha256)
        self.modify("system", **{"330": "2", "331": "#3"})
        self.modify("connection", SerialAutoBaudRate="0")
        self.ws.set_st("Main", "a := 3;\n", sha(self.ws.source("Main")[1]))
        self.modify("task", Programs=["Next", "Main"])
        pr = self.ws.preview()
        self.assertIn("SerialBaudRate", pr["diff"])
        self.assertIn("system:330", pr["changed"])
        self.assertIn("task:Programs", pr["changed"])
        saved = self.save()
        self.assertEqual(self.src.read_bytes(), original)
        self.assertEqual(len(saved.read_bytes()), len(original))
        project = Project(saved.read_bytes())
        self.assertEqual(project.config.rows[331].flags, 8)
        self.assertEqual(project.config.rows[330].value, "2")
        self.assertEqual(project.config.host["SerialBaudRate"][1], "9600")
        self.assertEqual(project.tasks["Programs"], ["Next", "Main"])
        self.assertEqual(project.sources[3], "a := 3;\r\n")
        self.assertEqual(project.content(23), self.ws.read(self.src).content(23))
        self.assertTrue(self.ws.verify_saved(saved)["same_configuration"])
        self.assertFalse(self.ws.dirty)

    def test_invalid_batch_preserves_previous_draft(self):
        self.modify("system", **{"330": "3"})
        prior = self.ws.preview()
        for scope, changes in (
            ("system", {"330": "2", "338": "#8"}),
            ("system", {"330": "0"}),
            ("system", {"330": "100"}),
            ("system", {"330": "2\r\nStationNumber=4"}),
            ("system", {"unknown": "1"}),
            ("system", {"331": "#8"}),
            ("connection", {"SerialComPortNumber": "2", "SerialAutoBaudRate": "3"}),
            ("connection", {"EthernetDestinationIPAddress": "10.0.0.256"}),
            ("connection", {"SerialBaudRate": "9600\r\n"}),
            ("connection", {"CommunicationType": "1"}),
            ("task", {"Programs": ["Main", "Main"]}),
            ("task", {"Programs": ["Next"]}),
            ("task", {"Programs": ["Main", "Missing"]}),
        ):
            with self.subTest(scope=scope, changes=changes), self.assertRaises(ValueError):
                self.modify(scope, **changes)
            self.assertEqual(self.ws.preview(), prior)
        self.modify("system", **{"330": "1"})
        self.assertFalse(self.ws.dirty)

    def test_hold_boundaries_mirrored_and_range_impact(self):
        src = self.ws.original
        src.entries[3]["variables"] = [
            dict(name="flag", id=3, address="%MX0.481.5", type="BOOL"),
            dict(name="double", id=4, address="%MD5.25498", type="DINT"),
            dict(name="outside", id=5, address="%MW5.500", type="INT"),
        ]
        dst = self.ws.read(self.target)
        dst.config.mirrors = {106: 485, 107: 25499}
        impact = retention_changes(src, dst)
        self.assertEqual(
            [(r["name"], r["change"]) for r in impact],
            [("flag", "becomes_non_hold"), ("double", "becomes_hold")],
        )
        self.ws.load(self.src)
        self.modify("system", **{"106": "490", "107": "25000"})
        saved = self.save()
        p = Project(saved.read_bytes())
        self.assertEqual(uint(p.content(21), 82), 490)
        self.assertEqual(uint(p.content(21), 118), 25000)
        self.assertEqual(p.config.rows[107].value, "25000")
        self.assertEqual(p.config.rows[106].value, "490")
        self.assertFalse(p.config.problems)

    def test_ethernet_and_mask(self):
        self.ws.load(self.target)
        with self.assertRaisesRegex(ValueError, "掩码"):
            self.modify("system", **{"557": "255.0.255.0"})
        self.modify("system", **{"556": "192.0.2.29", "557": "255.255.254.0", "1624": "1100"})
        saved = self.save()
        p = Project(saved.read_bytes())
        self.assertEqual(p.config.rows[556].value, "192.0.2.29")
        self.assertEqual(p.config.public("system:1624")["group"], "ethernet.user1")
        self.assertNotIn("192.0.2.29", saved.with_name("review.json").read_text(encoding="utf-8"))

    def test_unknown_layout_mirror_drift_and_duplicate(self):
        for fixture in ({"mirror": 400}, {"code": 999}, {"bad_host": True}, {"duplicate": True}):
            self.src.write_bytes(native(hardware=fixture))
            self.ws.load(self.src)
            with self.subTest(fixture=fixture), self.assertRaises(ValueError):
                self.modify("system", **{"330": "2"})
            self.assertFalse(self.ws.dirty)
            self.assertFalse(self.ws.current.config.public("system:330")["editable"])

    def test_short_record_and_no_partial_staging(self):
        self.src.write_bytes(native(hardware={"tight": True}))
        self.ws.load(self.src)
        with self.assertRaisesRegex(ValueError, "压缩后"):
            self.modify("system", **{"330": "12"})
        self.assertFalse(self.ws.dirty)
        self.assertFalse(self.out.exists())

    def test_configuration_only_review_and_legacy(self):
        self.modify("system", **{"330": "2"})
        saved = self.save()
        changed = saved.read_bytes()
        saved.write_bytes(self.src.read_bytes())
        report = self.ws.verify_saved(saved)
        self.assertTrue(report["same_objects"])
        self.assertTrue(report["same_metadata"])
        self.assertFalse(report["same_configuration"])
        self.assertEqual(report["changed_settings"], ["system:330"])
        saved.write_bytes(changed)
        manifest = saved.with_name("review.json")
        info = json.loads(manifest.read_bytes())
        del info["snapshot"]["configuration"]
        manifest.write_text(json.dumps(info), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.ws.verify_saved(saved)
        info["manifest_version"] = 1
        manifest.write_text(json.dumps(info), encoding="utf-8")
        self.assertIsNone(self.ws.verify_saved(saved)["same_configuration"])

    def test_template_preserves_target_settings_source_code_and_originals(self):
        app = self.src.read_bytes()
        template = self.target.read_bytes()
        result = self.migrate()
        self.assertFalse(result["saved"])
        self.assertTrue(result["migration"])
        self.assertIn("plc_template", self.ws.preview()["changed"])
        self.assertIn("C40ET", self.ws.preview()["diff"])
        self.assertFalse(self.ws.compare(self.src)["differences"])
        self.assertTrue(self.ws.compare(self.target)["same_configuration"])
        saved = self.save()
        new = Project(saved.read_bytes())
        self.assertEqual(new.sources, Project(app).sources)
        self.assertEqual(new.config.sha256, Project(template).config.sha256)
        self.assertEqual(self.src.read_bytes(), app)
        self.assertEqual(self.target.read_bytes(), template)
        self.assertFalse(self.ws.status()["migration"])
        self.assertTrue(self.ws.verify_saved(saved)["same_configuration"])

    def test_cancel_template_and_source_drift(self):
        self.migrate()
        self.ws.discard()
        self.assertEqual(self.ws.path, self.src)
        self.assertEqual(self.ws.current.plc, Project(self.src.read_bytes()).plc)
        self.migrate()
        self.src.write_bytes(self.src.read_bytes() + b"!")
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.save()
        self.assertFalse(self.out.exists())

    def test_no_template_switch_without_matching_plan(self):
        with self.assertRaisesRegex(ValueError, "重新"):
            self.ws.stage_migration(self.target, "0" * 64)
        self.target.write_bytes(native(hardware={"ethernet": True}, lib=r".\lib\absent.sul"))
        with self.assertRaisesRegex(ValueError, "配套库"):
            self.ws.stage_migration(self.target, "0" * 64)
        self.target.write_bytes(
            native(hardware={"ethernet": True}).replace(
                "Next".encode("utf-16le"), "Test".encode("utf-16le")
            )
        )
        with self.assertRaisesRegex(ValueError, "对象集合"):
            self.ws.stage_migration(self.target, "0" * 64)
        self.assertEqual(self.ws.path, self.src)

    def test_read_only_and_non_native(self):
        self.ws = Workspace([self.root], read_only=True)
        self.ws.load(self.src)
        with self.assertRaisesRegex(ValueError, "只读"):
            self.modify("system", **{"330": "3"})
        with self.assertRaisesRegex(ValueError, "只读"):
            self.migrate()
        file = self.root / "source.asc"
        file.write_bytes(asc())
        self.ws = Workspace([self.root], self.out)
        self.ws.load(file)
        with self.assertRaisesRegex(ValueError, ".pro"):
            self.ws.set_settings("system", {"330": "1"}, "")
