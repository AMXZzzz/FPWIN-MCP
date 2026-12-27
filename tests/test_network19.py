"""Named multi-connection edits and selective settings imports."""

import json
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import hardware, pro7
from fpwin_mcp.new_project import blank, plan
from fpwin_mcp.project import PRO775, VERSION, Project
from fpwin_mcp.workspace import Workspace
from tests.test_hardware18 import network, raw_copy


class HardwareGroups(unittest.TestCase):
    def test_clock_socket_and_input_demo_matches_ide_samples(self):
        spec = json.loads(
            (Path(__file__).resolve().parents[1] / "examples/ethernet.json").read_text(encoding="utf8")
        )
        for model, size in [("FP0H_ET", 256), ("ET", 284)]:
            for ver in (VERSION, PRO775):
                with self.subTest(model=model, version=ver):
                    result, p = plan(spec | dict(model=model, version=ver))
                    cfg = pro7.read_project(p.binary).config
                    self.assertEqual(len(result["settings"]), 40)
                    self.assertEqual(len(cfg.rows), size)
                    self.assertFalse(result["interrupt_warnings"])
                    self.assertEqual(cfg.input_assignments()[3]["raw"]["pulse_catch"], "#1")
                    for group, fields in spec["ethernet"].items():
                        net = cfg.ethernet(group)
                        self.assertEqual(net["advisories"] + net["warnings"], [])
                        self.assertEqual({k: net["settings"][k]["value"] for k in fields}, fields)
                        self.assertTrue(all(net["settings"][k]["editable"] for k in fields))
                        self.assertFalse(
                            any(x["editable"] for x in cfg.ethernet(group, True)["settings"].values())
                        )
                    self.assertEqual(cfg.ethernet("user9")["buffer"]["last"], 329)
                    self.assertTrue(cfg.ethernet("user9")["matching_globals"])

    def test_clock_bounds_and_failed_mixed_transaction(self):
        _, p = plan(dict(model="FP0H_ET"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        src = root / "Clock.pro"
        src.write_bytes(p.binary)
        ws = Workspace([root], root / "out")
        ws.load(src)
        for clock in [
            {546: "#0", 573: "-12:00", 635: "3.0", 636: "0", 637: "0"},
            {546: "#6", 573: "+14:00", 635: "30.0", 636: "3", 637: "86400"},
            {546: "#2", 573: "+05:45", 635: "4.5", 636: "1", 637: "90"},
        ]:
            ws.set_settings("system", {str(k): v for k, v in clock.items()}, ws.current.config.sha256)
            self.assertEqual({k: ws.current.config.rows[k].value for k in clock}, clock)
        prior = ws.current
        for code, bad in [
            (546, "#7"),
            (573, "-12:15"),
            (573, "+14:15"),
            (573, "+00:60"),
            (573, "+08:07"),
            (573, "08:00"),
            (635, "3"),
            (635, "3.00"),
            (635, "2.9"),
            (635, "30.1"),
            (636, "4"),
            (637, "86410"),
            (637, "13"),
            (1160, "3600"),
            (1536, "#2"),
            (1720, "0"),
            (545, "#1"),
            (578, "test"),
        ]:
            with self.subTest(code=code, value=bad), self.assertRaises(ValueError):
                ws.set_settings("system", {"1096": "12345", str(code): bad}, prior.config.sha256)
            self.assertIs(ws.current, prior)
        self.assertEqual(src.read_bytes(), p.binary)

    def test_interrupt_and_pulse_are_mutually_exclusive_in_final_state(self):
        for model in ("ET", "T", "FP0H_T", "FP0H_ET", "FP0R_T32", "FP0R_C32", "FP0R_F32", "FP0R16"):
            with self.subTest(model=model):
                _, p = plan(dict(model=model, settings={"system:210": "#1"}))
                with self.assertRaisesRegex(ValueError, "X0"):
                    p.render({}, settings={"system:240": "#1"})
                switched = Project(p.render({}, settings={"system:240": "#1", "system:210": "#0"}))
                self.assertFalse(switched.config.input_assignments()[0]["conflict"])
                self.assertEqual(switched.config.rows[240].value, "#1")
                conflict = raw_copy(switched, {210: "#1"})
                self.assertTrue(conflict.config.input_assignments()[0]["conflict"])
                with self.assertRaisesRegex(ValueError, "X0"):
                    switched.render({}, settings={"system:240": "#1", "system:210": "#1"})
                if p.config.profile:
                    with self.assertRaisesRegex(ValueError, "X0"):
                        hardware.plan(p, {}, conflict, ["inputs"])
                    cleared = Project(p.render({}, settings={"system:172": "#1", "system:210": "#0"}))
                    self.assertFalse(cleared.config.input_assignments()[0]["conflict"])
                else:
                    occupied = raw_copy(p, {172: "#1"})
                    with self.assertRaisesRegex(ValueError, "高速计数"):
                        occupied.render({}, settings={"system:247": "#1"})

    def test_fp0h_et_selective_copy_preserves_private_fields_and_all_other_objects(self):
        _, orig = plan(dict(model="FP0H_ET"))
        _, donor = plan(dict(model="FP0H_ET", settings=network() | {"system:573": "+08:00"}))
        donor = raw_copy(donor, {577: "private"})
        with self.assertRaisesRegex(ValueError, "超出用户连接数量"):
            hardware.plan(orig, {}, donor, ["ethernet.user9"])
        report, q = hardware.plan(
            orig, {}, donor, ["ethernet.connection_count", "ethernet.user9", "ethernet.clock"]
        )
        self.assertEqual(q.config.rows[578].raw, orig.config.rows[578].raw)
        self.assertEqual(q.config.rows[577].raw, orig.config.rows[577].raw)
        self.assertNotIn("private", str(report))
        self.assertEqual(q.config.rows[573].value, "+08:00")
        self.assertEqual(q.config.rows[1400].value, "#0")
        self.assertEqual(q.config.rows[1408].value, "#1")
        self.assertFalse(report["blocks"])
        for grp in ("inputs", "motion", "ethernet", "ethernet.tcp", "serial.COM1"):
            with self.assertRaises(ValueError):
                hardware.plan(orig, {}, donor, [grp])
        with self.assertRaises(ValueError):
            hardware.plan(orig, {}, blank(), ["ethernet.address"], True)
        with self.assertRaises(ValueError):
            hardware.plan(orig, {}, raw_copy(donor, {1064: "#1"}), ["ethernet.system1"])

    def test_selective_port_and_clock_keep_other_settings(self):
        src = raw_copy(
            blank(),
            {330: "23", 350: "19", 572: "ntp.example", 573: "+08:00", 556: "192.168.1.44", 636: "2"},
        )
        dest = blank()
        report, out = hardware.plan(dest, {}, src, ["serial.COM1", "ethernet.clock"])
        self.assertEqual({entry["id"] for entry in report["changes"]}, {330, 572, 573, 636})
        self.assertEqual(out.config.rows[350].value, dest.config.rows[350].value)
        self.assertEqual(out.config.rows[556].value, dest.config.rows[556].value)
        self.assertEqual(report["blocks"], [])
        self.assertEqual(out.config.rows[573].value, "+08:00")
        with self.assertRaises(ValueError):
            hardware.plan(dest, {}, src, ["serial", "serial.COM1"])

    def test_merge_checks_destination_occupancy(self):
        _, src = plan(dict(settings=network()))
        with self.assertRaisesRegex(ValueError, "超出用户连接数量"):
            hardware.plan(blank(), {}, src, ["ethernet.user9"])
        _, dest = plan(dict(settings={"system:596": "9"}))
        _, copied = hardware.plan(dest, {}, src, ["ethernet.user9"])
        self.assertEqual(copied.config.ethernet("user9")["buffer"]["start"], 21200)
        conflict = raw_copy(copied, {3784: "21000"})
        with self.assertRaisesRegex(ValueError, "接收缓冲区重叠"):
            hardware.plan(conflict, {}, src, ["ethernet.user1"])

    def test_named_groups_build_transaction(self):
        groups = dict(
            network=dict(user_connection_count="9"),
            user9=dict(
                enabled="#1", mode="#2", source_port="12109", buffer_capacity="25", buffer_start="1000"
            ),
        )
        _, p = plan(dict(ethernet=groups))
        self.assertTrue(p.config.ethernet("user9")["within_configured_count"])
        self.assertEqual(p.config.ethernet("user9")["buffer"]["last"], 1024)
        for bad in [
            dict(model="T", ethernet=groups),
            dict(ethernet=groups, settings={"system:596": "5"}),
            dict(ethernet={"user1": {"bogus": "0"}}),
            dict(ethernet={"network": "bad"}),
        ]:
            with self.assertRaises(ValueError):
                plan(bad)
