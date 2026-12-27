"""Serial profiles measured with the Pro7 editor and recompiled synthetic projects."""

import hashlib
import json
import unittest
from pathlib import Path

from fpwin_mcp import model_change, new_project, pro7
from fpwin_mcp.catalog import Catalog
from fpwin_mcp.configuration import config_delta
from fpwin_mcp.project import PRO775, VERSION, Project
from tests.test_hardware18 import raw_copy

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PROFILES = json.loads((EXAMPLES / "serial.json").read_text(encoding="utf8"))
# SHA-256 of the concatenated uncompressed rows, sorted by numeric field ID.
# First two edited manually in 7.7.5, last three generated over stdio then saved by 7.7.5.
IDE_ROWS = {
    "FP0H_ET": "97aa9d4dfdf48d1089b310bfa36c23c70a0fbef537b991baefcf4149ea90272c",
    "FP0R_T32": "bbec20e588d32c3473b5fb458697edb66a9fae07c560d9b15e46870b8fd5a752",
    "FP0H_T": "11cfb1143a90c42c8c1a918b86a649f0d83ae5e4295c90857e8e78e33c48abbd",
    "FP0R16": "b35990e9f9890d11275fa59d9ba77a903c2bfb99aa3eb5a7a42c2edceff1b52a",
    "T": "ea8bc7cf7507f7e0f27ae29f07251562c5ed2895cf9531cd1720d9cbc6b30ff2",
}


class SerialProfiles(unittest.TestCase):
    def test_serial_examples_match_ide_rows_and_existing_file_edits(self):
        spec = json.loads((EXAMPLES / "sequence.json").read_text(encoding="utf8"))
        self.assertEqual(PROFILES.keys(), IDE_ROWS.keys())
        for model, serial in PROFILES.items():
            with self.subTest(model=model):
                base = spec | dict(model=model, version=PRO775)
                p = new_project.plan(base)[1]
                new = new_project.plan(base | dict(serial=serial))[1]
                changes = {
                    f"system:{code}": value
                    for port, fields in serial.items()
                    for code, value in p.config.serial_changes(port, **fields).items()
                }
                edited = p.render({}, settings=changes)
                p.verify(edited, {}, settings=changes)
                for q in (new, pro7.read_project(edited)):
                    rows = b"".join(row.raw for _, row in sorted(q.config.rows.items()))
                    self.assertEqual(hashlib.sha256(rows).hexdigest(), IDE_ROWS[model])
                    self.assertEqual((q.tasks, q.charts, q.sources), (p.tasks, p.charts, p.sources))
                    self.assertEqual(q.config.host, p.config.host)
                    ports = q.config.serial_ports(read_only=True)["ports"]
                    for port, fields in serial.items():
                        for key, value in fields.items():
                            self.assertEqual(ports[port][key]["value"], value)

    def test_all_families_both_file_versions_and_port_specific_modes(self):
        for model in model_change.MODELS:
            for version in (VERSION, PRO775):
                with self.subTest(model=model, version=version):
                    p = new_project.blank(version, model)
                    cfg = p.config
                    ports = cfg.serial_ports()["ports"]
                    speeds = [230400, 115200, 57600, 38400, 19200, 9600, 4800, 2400]
                    if cfg.fp0r:
                        speeds.pop(0)
                    serial = {}
                    for name, port in ports.items():
                        self.assertEqual(port["baud_rate"]["value"], 115200)
                        self.assertEqual(port["baud_rate"]["choices"], speeds)
                        self.assertEqual(port["data_bits"]["choices"], [8, 7])
                        self.assertEqual(port["parity"]["choices"], ["none", "odd", "even"])
                        self.assertEqual(port["stop_bits"]["choices"], [1, 2])
                        modes = ["MEWTOCOL-COM"] if name == "TOOL" else ["MEWTOCOL-COM", "Modbus RTU"]
                        self.assertEqual(port["protocol"]["choices"], modes)
                        for i, speed in enumerate(speeds):
                            self.assertEqual(
                                cfg.serial_changes(name, baud_rate=speed),
                                {str(port["baud_rate"]["id"]): f"#{i}"},
                            )
                        serial[name] = dict(
                            baud_rate=9600, parity="even", stop_bits=2, protocol=modes[-1]
                        )
                    saved = new_project.plan(dict(model=model, version=version, serial=serial))[1]
                    for name, port in saved.config.serial_ports(True)["ports"].items():
                        for key, value in serial[name].items():
                            self.assertEqual(port[key]["value"], value)
                            self.assertFalse(port[key]["editable"])
                            self.assertEqual(port[key]["choices"], [])

    def test_serial_capacity_excludes_new_index_page_bytes(self):
        src = new_project.plan(dict(model="FP0R16"))[1]
        r = src.config.rows[330]
        db = Catalog(src.binary)
        db.replace_declaration(src.sysrows[r.key], r.patch("11"))
        # Leave exactly enough contiguous space for the shorter compressed payload.
        data = bytearray(src.binary)
        data[db.end] = 0
        p = Project(bytes(data))
        self.assertTrue(p.config._fits(330, "11"))
        self.assertFalse(p.config._fits(330, "12"))
        saved = p.render({}, settings={"system:330": "11"})
        self.assertEqual(Project(saved).config.rows[330].value, "11")
        with self.assertRaises(ValueError):
            p.render({}, settings={"system:330": "12"})

    def test_identical_raw_rate_different_interpretation(self):
        a = new_project.plan(dict(model="FP0R_T32"))[1]
        b = new_project.plan(dict(model="FP0H_T", serial={"COM1": {"baud_rate": 230400}}))[1]
        a = raw_copy(a, {338: "#1"})
        a = raw_copy(a, {338: "#0"})
        self.assertEqual(a.config.rows[338].raw, b.config.rows[338].raw)
        diff = next(x for x in config_delta(a.config, b.config) if x["key"] == "system:338")
        self.assertEqual((diff["before_decoded"], diff["after_decoded"]), (115200, 230400))

    def test_unsupported_enums_and_unknown_fields(self):
        for fields in (
            dict(protocol="Modbus RTU"),
            dict(baud_rate=230400),
            dict(baud_rate=9600.0),
            dict(data_bits=True),
            dict(stop_bits=1.0),
            dict(stop_bits=0),
            dict(parity="unknown"),
            dict(data_bits=9),
            dict(seria1=2),
            dict(port=2),
            dict(self=1),
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                new_project.plan(dict(model="FP0R16", serial={"TOOL": fields}))
        for code, raw in [(311, "#1"), (318, "#7"), (314, "#4"), (315, "#2")]:
            with self.assertRaises(ValueError):
                new_project.plan(dict(model="FP0R16", settings={f"system:{code}": raw}))
        orig = new_project.plan(dict(model="FP0R_C32"))[1]
        unknown = raw_copy(orig, {338: "#7", 333: "#2", 334: "#3"})
        for code in (338, 333, 334):
            field = unknown.config.public(f"system:{code}")
            self.assertFalse(field["editable"])
            self.assertIsNone(field["decoded"])

    def test_final_protocol_and_data_bits_validated_together(self):
        for model in ("FP0R16", "FP0H_ET", "ET"):
            with self.subTest(model=model):
                spec = dict(model=model, serial={"COM1": {"data_bits": 7}})
                p = new_project.plan(spec)[1]
                with self.assertRaisesRegex(ValueError, "8 数据位"):
                    new_project.plan(spec | dict(settings={"system:331": "#3"}))
                with self.assertRaisesRegex(ValueError, "8 数据位"):
                    p.render({}, settings={"system:331": "#3"})
                switched = Project(p.render({}, settings={"system:331": "#3", "system:333": "#0"}))
                with self.assertRaisesRegex(ValueError, "8 数据位"):
                    switched.render({}, settings={"system:333": "#1"})
                back = Project(switched.render({}, settings={"system:331": "#0", "system:333": "#1"}))
                self.assertEqual(back.config.rows[331].flags, 8)
                self.assertEqual(back.config.rows[333].flags, 8)
                self.assertEqual(back.config.rows[330].flags, 0)
