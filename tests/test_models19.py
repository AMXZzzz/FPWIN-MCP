"""CPU definitions, IDE reference fingerprints, new projects and conversions."""

import hashlib
import itertools
import json
import unittest
from pathlib import Path

from fpwin_mcp import fp0h, fp0r, model_change, new_project, pro7
from fpwin_mcp.catalog import Catalog
from fpwin_mcp.project import PRO775, VERSION, Project
from tests.test_fp0r18 import location
from tests.test_hardware18 import raw_copy

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / "examples/sequence.json").read_text(encoding="utf8"))
# Raw system rows in field ID order, CPU flags through the fixed metadata prefix,
# then Used_Memory. Measured in five blank projects made by the 7.7.4.0 wizard.
REFERENCES = {
    "FP0R_C32": (87, "0a2474c9eaaf838a78e6a665b437bc90ddba0c851817e0ab6c5c9c56125bc2a8"),
    "FP0R_T32": (94, "88b5ba3ea71a3fda7cdc0ea540d130066d58ab04c34cc459873b8c65824a69db"),
    "FP0R_F32": (94, "38a3d6f0d5ababacec4173f79406149f0b45c4692680c473dd36439fd931b522"),
    "FP0H_T": (114, "991bd2e23dcb3452bb25e949e78ee7dc8b4842d0e9acddfd10f1fe2b896def2b"),
    "FP0H_ET": (256, "39585f3844cdf458d07290fa228082ed3810cf61f5ec1c46b6476602a36a735e"),
}


def short_record(p):
    db = Catalog(p.binary)
    b = p.content(37)
    old = b[:22] + b"\xfe\xff\xff\xff" + b[26:378] + b[382:]
    model_change._content(db, 37, old, p.contents[37])
    return pro7.read_project(db.finish())


class NewModels(unittest.TestCase):
    def test_ide_signatures_and_cpu_mismatch(self):
        for alias, (count, expected) in REFERENCES.items():
            for version in (VERSION, PRO775):
                with self.subTest(model=alias, version=version):
                    _, p = new_project.plan(dict(model=alias, version=version))
                    for q in (p, short_record(p)):
                        self.assertTrue(q.config.known_layout)
                        self.assertFalse(q.config.problems)
                        self.assertEqual(len(q.config.rows), count)
                        rows = b"".join(v.raw for k, v in sorted(q.config.rows.items()))
                        data = rows + q.content(37)[26:378] + q.content(42)
                        self.assertEqual(hashlib.sha256(data).hexdigest(), expected)
                    db = Catalog(p.binary)
                    raw = bytearray(p.content(37))
                    raw[34] ^= 1
                    model_change._content(db, 37, raw, p.contents[37])
                    wrong = Project(db.finish())
                    self.assertFalse(wrong.config.known_layout)
                    self.assertFalse(model_change.plan(wrong, {}, model_change.ET)[0]["can_save"])

    def test_sequence_demo_and_all_directed_pairs(self):
        info, p = new_project.plan(SPEC)
        fixture = pro7.read_project((ROOT / "demo/Sequence.pro").read_bytes())
        self.assertEqual(p.version, fixture.version)
        self.assertTrue(pro7.check_contents(p, fixture)["same_configuration"])
        self.assertFalse(p.libraries or p.cached_steps())
        self.assertEqual(info["charts"][0]["resolved_conditions"], 7)
        self.assertEqual(p.tasks["Programs"], ["TraceCycle", "InspectCycle"])
        for version in (VERSION, PRO775):
            originals = {
                model: new_project.plan(SPEC | dict(model=model, version=version))[1]
                for model in model_change.MODELS
            }
            for first, target in itertools.permutations(originals, 2):
                with self.subTest(version=version, source=first, target=target):
                    src = originals[first]
                    report, copy = model_change.plan(src, {}, target)
                    self.assertTrue(report["can_save"], report["blockers"])
                    other = pro7.read_project(copy.binary)
                    self.assertEqual((other.plc, other.version), (target, version))
                    self.assertEqual(other.sources, src.sources)
                    self.assertEqual(other.charts, src.charts)
                    self.assertEqual(other.tasks, src.tasks)
                    self.assertIsNone(other.cached_steps())
                    self.assertFalse(other.config.problems)
                    self.assertEqual(Catalog(copy.binary).finish(), copy.binary)

    def test_short_records_keep_short_version(self):
        p = short_record(new_project.plan(SPEC)[1])
        for target in (fp0r.C32, model_change.ET, fp0h.ET, fp0h.T, fp0r.F32):
            report, p = model_change.plan(p, {}, target)
            self.assertTrue(report["can_save"], report["blockers"])
            self.assertEqual(len(p.content(37)), 726)
            self.assertTrue(p.config.known_layout)

    def test_bounds_and_hold_areas(self):
        for alias in REFERENCES:
            with self.assertRaisesRegex(ValueError, "DT32764"):
                new_project.plan(dict(model=alias, global_variables=[location("DINT", 32764)]))
            _, p = new_project.plan(dict(model=alias, global_variables=[location("WORD", 32764)]))
            self.assertIn("DT12314", model_change.plan(p, {}, fp0r.MODEL)[0]["blockers"][0])
        _, p = new_project.plan(dict(model=fp0r.C32, global_variables=[location("WORD", 25000)]))
        report, q = model_change.plan(p, {}, fp0r.F32)
        self.assertEqual(q.config.mirrors[107], 24574)
        self.assertEqual(report["retention_impact_counts"], {"becomes_hold": 1})

    def test_fp0h_interrupt_bindings_require_separate_enabling(self):
        names = ["CycleTest", "TimerTick", "EventZero", "EventSeven"]
        tasks = ["Programs", "Timer Interrupt", "Interrupt 0", "Interrupt 7"]
        spec = dict(
            version=VERSION,
            model="FP0H_T",
            definitions=[
                dict(
                    kind="PRG",
                    name=n,
                    variables=[dict(name="SampleBit", type="BOOL")],
                    code="SampleBit := NOT SampleBit;",
                )
                for n in names
            ],
            bindings=[dict(task=t, program=p) for t, p in zip(tasks, names, strict=True)],
        )
        off, p = new_project.plan(spec)
        self.assertEqual([w["system_id"] for w in off["interrupt_warnings"]], [240, 247])
        on, q = new_project.plan(spec | dict(settings={"system:240": "#1", "system:247": "#1"}))
        self.assertEqual(on["interrupt_warnings"], [])
        self.assertEqual(p.tasks, q.tasks)
        self.assertEqual(p.sources, q.sources)
        switched, _ = model_change.plan(q, {}, fp0h.ET)
        self.assertEqual(switched["interrupt_warnings"], off["interrupt_warnings"])
        for settings in ({210: "#1"}, {172: "#2"}, {240: "#9"}):
            blocked = raw_copy(new_project.blank(model=fp0h.T), settings)
            with self.assertRaises(ValueError):
                blocked.render({}, settings={"system:240": "#1"})
        spec["bindings"][-1]["task"] = "Interrupt 8"
        with self.assertRaisesRegex(ValueError, "任务槽"):
            new_project.plan(spec)

    def test_fp0h_ports_and_credentials(self):
        _, p = new_project.plan(
            dict(
                model="FP0H_ET",
                serial={"COM1": {"station": 9}},
                ethernet={"network": {"address": "192.168.1.72"}},
            )
        )
        self.assertEqual(set(p.config.serial_ports()["ports"]), {"COM0", "COM1", "COM2"})
        self.assertEqual(p.config.rows[330].value, "9")
        self.assertEqual(p.config.ethernet()["settings"]["address"]["value"], "192.168.1.72")
        for field in (577, 578):
            self.assertIsNone(p.config.public("system:" + str(field))["value"])
        for args in (
            dict(channels={"0": True}),
            dict(serial={"COM3": {"station": 9}}),
            dict(serial={"COM1": {"baud_rate": 1200}}),
            dict(settings={"system:578": "other"}),
            dict(ethernet={"system1": {"transport": "#1"}}),
        ):
            with self.assertRaises(ValueError):
                new_project.plan(dict(model="FP0H_ET", **args))
        copy = raw_copy(new_project.blank(model=fp0h.ET), {577: "private"})
        result, blocked = model_change.plan(copy, {}, fp0r.C32)
        self.assertIsNone(blocked)
        self.assertNotIn("private", str(result))
        self.assertIn("FTP", result["blockers"][0])
