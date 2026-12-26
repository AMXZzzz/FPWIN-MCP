"""Native creation, hardware groups and index allocation on synthetic projects."""

import random
import string
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import additions, hardware, model_change
from fpwin_mcp.catalog import Catalog
from fpwin_mcp.new_project import blank, plan
from fpwin_mcp.project import PRO775, VERSION, Project, uint
from fpwin_mcp.workspace import Workspace


def application(**extra):
    return dict(
        definitions=[
            dict(kind="DUT", name="CounterValue", variables=[dict(name="Position", type="INT")]),
            dict(
                kind="FUN",
                name="NextValue",
                return_type="INT",
                variables=[dict(name="ArgX", type="INT", scope="VAR_INPUT")],
                code="NextValue := ArgX + 1;",
            ),
            dict(
                kind="FB",
                name="CounterFB",
                variables=[
                    dict(name="StatePair", type="CounterValue"),
                    dict(name="ResultOut", type="INT", scope="VAR_OUTPUT"),
                ],
                code="StatePair.Position := NextValue(StatePair.Position);\nResultOut := StatePair.Position;",
            ),
            dict(
                kind="PRG",
                name="MainCycle",
                externals=["G_Demo"],
                variables=[dict(name="inst", type="CounterFB")],
                code="inst();\nG_Demo := inst.ResultOut;",
            ),
        ],
        global_variables=[dict(name="G_Demo", type="INT")],
        **extra,
    )


class NativeCreationTests(unittest.TestCase):
    def test_empty_directory_versions_and_models(self):
        for version in (PRO775, VERSION):
            for model in (model_change.T, model_change.ET):
                p = blank(version, model)
                self.assertEqual([v["name"] for v in p.entries.values()], ["GVL"])
                self.assertFalse(p.sources or p.tasks or p.libraries or p.decls or p.config.problems)
                self.assertEqual(p.content(7), bytes(4))
                self.assertNotIn("Program_1".encode("utf-16le"), p.content(3))
                self.assertFalse({39, 40, 41} & p.contents.keys())
                self.assertIsNone(p.cached_steps())
                self.assertEqual(Catalog(p.binary).finish(), p.binary)
                _, q = additions.plan(p, {}, programs=[dict(name="First", code="(* created *)")])
                self.assertEqual(q.sources[q.find("First")["id"]], "(* created *)")

    def test_recipe_deterministic_and_binding(self):
        spec = application(
            serial={"COM1": {"baud_rate": 9600, "station": 12}}, settings={"system:107": "30000"}
        )
        r, p = plan(spec)
        self.assertEqual(plan(spec)[0], r)
        self.assertFalse(r["compiled_by_mcp"])
        self.assertEqual(p.tasks, {"Programs": ["MainCycle"]})
        self.assertEqual(p.config.mirrors[107], 30000)
        self.assertEqual(p.config.rows[330].value, "12")
        self.assertEqual(plan(application(bindings=[]))[0]["unbound_new_programs"], ["MainCycle"])

    def test_reject(self):
        for spec in (
            {"model": "FP0"},
            {"version": "6.00.00"},
            {"definitions": "x"},
            {"serial": {"COM9": {"station": 2}}},
            {"serial": {"COM1": {"station": 2}}, "settings": {"system:330": "2"}},
            {"new": 1},
            {"bindings": [{"task": "Programs", "program": "Absent"}]},
            {"settings": {"system:172": "#3"}},
        ):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                plan(spec)

    def test_several_bodies_beyond_tail(self):
        rand = random.Random(17)
        for version in (VERSION, PRO775):
            _, p = plan(application(version=version))
            original = p.binary
            changes = {
                i: "(*" + "".join(rand.choices(string.ascii_letters, k=66000)) + "*)\r\n" + v
                for i, v in list(p.sources.items())[:2]
            }
            settings = {"system:572": "timesync.plc.example", "system:330": "22"}
            data = p.render(changes, settings=settings)
            self.assertGreater(len(data), len(original) + 65536)
            self.assertEqual(len(data) % 32768, 0)
            self.assertEqual(uint(data), len(data) - 1)
            self.assertEqual(p.binary, original)
            self.assertEqual(p.verify(data, changes, settings=settings), Project(data).sha256)
            self.assertEqual(Catalog(data).finish(), data)
            self.assertEqual(p.render(dict(reversed(changes.items())), settings=settings), data)

    def test_mixed_ladder_growth_and_bad_index(self):
        p = Project((Path(__file__).resolve().parents[1] / "demo" / "Mixed.pro").read_bytes())
        rand = random.Random(21)
        key = next(iter(p.sources))
        text = "(*" + "".join(rand.choices(string.ascii_letters, k=70000)) + "*)\r\n"
        src = p.sources[key]
        edit = {key: src.replace("DT100", text + "DT100", 1)}
        data = p.render(edit)
        self.assertGreater(len(data), len(p.binary))
        p.verify(data, edit)
        damaged = bytearray(p.binary)
        damaged[Catalog(p.binary).pages[7][0][0] + 36] ^= 1
        with self.assertRaises(ValueError):
            Project(bytes(damaged)).render(edit)

    def test_config_groups_and_unchanged_application(self):
        _, p = plan(application(model="T"))
        _, donor = plan(
            {
                "serial": {"COM1": {"station": 12}},
                "settings": {"system:556": "192.168.3.10", "system:558": "192.168.3.1"},
                "channels": {"0": True},
            }
        )
        r, q = hardware.plan(p, {}, donor, list(hardware.GROUPS), True)
        self.assertEqual(len(r["added_fields"]), 136)
        self.assertEqual(q.plc, donor.plc)
        self.assertEqual(q.config.rows[556].value, "192.168.3.10")
        self.assertEqual(q.config.rows[330].value, "12")
        self.assertEqual(q.config.pmx.raw, donor.config.pmx.raw)
        self.assertEqual(q.entries, p.entries)
        self.assertEqual(q.sources, p.sources)
        self.assertEqual(q.task_details, p.task_details)
        self.assertFalse(hardware.plan(q, {}, donor, ["motion"])[0]["can_save"])

    def test_hardware_whole_records_and_hash(self):
        p = blank()
        db = Catalog(p.binary)
        row = p.config.rows[172]
        db.replace_declaration(p.sysrows[row.key], row.patch("#1"))
        raw = bytearray(p.config.pmx.raw)
        raw[80] ^= 1
        model_change._content(db, 55, bytes(raw), p.contents[55])
        donor = Project(db.finish())
        r, q = hardware.plan(p, {}, donor, ["inputs"])
        self.assertEqual(q.config.rows[172].value, "#1")
        self.assertEqual(q.config.pmx.raw, p.config.pmx.raw)
        self.assertEqual([c["id"] for c in r["changes"]], [172])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            (folder / "src.pro").write_bytes(p.binary)
            (folder / "other.pro").write_bytes(donor.binary)
            w = Workspace([folder], folder / "out")
            w.load("src.pro")
            saved = w.save_hardware("Test", r["plan_sha256"], "other.pro", ["inputs"])
            self.assertTrue(w.verify_saved(saved["path"])["same_configuration"])
            (folder / "other.pro").write_bytes(q.binary)
            with self.assertRaises(ValueError):
                w.save_hardware("Test2", r["plan_sha256"], "other.pro", ["inputs"])
            self.assertFalse((folder / "out" / "Test2").exists())
            self.assertEqual(w.opened.binary, p.binary)

    def test_cross_profile_and_invalid_groups(self):
        p = blank()
        for donor, groups in (
            (blank(VERSION), ["inputs"]),
            (blank(model=model_change.T), ["serial"]),
            (p, ["bad"]),
            (p, []),
            (p, ["serial", "serial"]),
        ):
            with self.assertRaises(ValueError):
                hardware.plan(p, {}, donor, groups)
