import struct
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import variable_csv
from fpwin_mcp.additions import plan
from fpwin_mcp.catalog import Catalog
from fpwin_mcp.project import Project, ids, string, uint
from fpwin_mcp.workspace import Workspace

DEMO = Path(__file__).resolve().parents[1] / "demo"
REQUEST = dict(
    programs=[dict(name="DemoStep", code="G_Demo := 7;\n", externals=["G_Demo"])],
    global_variables=[dict(name="G_Demo", type="INT", initial="0", comment="测试")],
    bindings=[dict(task="Programs", program="DemoStep")],
)


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.raw = (DEMO / "Mixed.pro").read_bytes()
        self.p = Project(self.raw)

    def test_repeatable_two_versions_and_native_references(self):
        for file in ["Mixed.pro", "Legacy.pro"]:
            with self.subTest(file=file):
                p = Project((DEMO / file).read_bytes())
                report, v = plan(p, {}, **REQUEST)
                again, other = plan(p, {}, **REQUEST)
                self.assertEqual(report, again)
                self.assertEqual(v.binary, other.binary)
                self.assertEqual(p.version, v.version)
                self.assertEqual(p.sources[57], v.sources[57])
                self.assertEqual(v.sources[60], "G_Demo := 7;\r\n")
                self.assertEqual(v.tasks, {"Programs": ["Program_1", "DemoStep"]})
                self.assertEqual(ids(v.content(7)), (57, 60))
                self.assertEqual(ids(v.content(5), 4), (288,))
                self.assertEqual(ids(v.content(61), 4), (289,))
                self.assertEqual(v.entries[60]["variables"][0]["scope"], "VAR_EXTERNAL")
                self.assertEqual(v.entries[5]["variables"][0]["comment"], "测试")
                for key in (288, 289, 290):
                    raw = v.decls[key].unpack(18)
                    self.assertEqual(uint(raw, string(raw)[1]), 0xFFFFFFFE)
                self.assertFalse(report["compiled_by_mcp"])
                self.assertTrue(report["requires_full_compile"])
                self.assertFalse(report["unbound_new_programs"])
                self.assertEqual(Catalog(v.binary).high(4), 290)

    def test_add_then_bind_to_previously_empty_task(self):
        r, a = plan(
            self.p, {}, programs=REQUEST["programs"], global_variables=REQUEST["global_variables"]
        )
        self.assertEqual(r["unbound_new_programs"], ["DemoStep"])
        target = "Programs 2"
        _, b = plan(a, {}, bindings=[dict(program="demostep", task=target)])
        self.assertEqual(b.tasks[target], ["DemoStep"])
        self.assertEqual(a.sources, b.sources)
        with self.assertRaisesRegex(ValueError, "已绑定"):
            plan(b, {}, bindings=REQUEST["bindings"])

    def test_csv_and_tail_growth(self):
        text = (
            '\ufeffname,type,initial,address,comment,scope\r\nG_Demo,INT,0,,"单元,测试",VAR_GLOBAL\r\n'
        )
        text += "".join(f"备用值{i},INT,{i},%MW5.{200 + i},变量{i},VAR_GLOBAL\r\n" for i in range(32))
        _, v = plan(
            self.p, {}, variables_csv=text, programs=REQUEST["programs"], bindings=REQUEST["bindings"]
        )
        self.assertGreater(len(v.binary), len(self.raw))
        self.assertEqual(len(v.binary) % 32768, 0)
        self.assertEqual(uint(v.binary), len(v.binary) - 1)
        self.assertEqual(variable_csv.export(v, "GVL")["csv_text"], text[1:])
        part = variable_csv.export(v, "GVL", 1, 3)
        self.assertEqual((part["count"], part["total"]), (3, 33))
        self.assertEqual(variable_csv.read(part["csv_text"])[0]["name"], "备用值0")
        self.assertEqual(v.entries[60]["variables"][0]["comment"], "单元,测试")
        self.assertEqual(v.entries[5]["variables"][-1]["fp"], "DT231")
        self.assertEqual(self.raw, (DEMO / "Mixed.pro").read_bytes())

    def test_csv_quotes_and_unsafe_prefixes(self):
        for comment in ("=2+3", "-f(x)", "@use", "'hello", '+foo,\n"a"'):
            row = dict(name="G_test", type="INT", comment=comment, initial="-4")
            _, v = plan(self.p, {}, global_variables=[row])
            text = variable_csv.export(v, "GVL")["csv_text"]
            self.assertIn("G_test,INT,-4,", text)
            self.assertIn("'" + comment.split(",")[0], text)
            self.assertEqual(variable_csv.read(text)[0]["comment"], comment)

    def test_decline_malformed_or_overlapping_inputs(self):
        header = "name,type,initial,address,comment,scope\n"
        for invalid in (
            {},
            dict(global_variables=[dict(name="PROGRAM_1", type="BOOL")]),
            dict(programs=[dict(name="Bad", code="")]),
            dict(programs=REQUEST["programs"]),
            dict(programs=[dict(name="Test", code="x;", external=["a"])]),
            dict(global_variables=[dict(name="Foo", type="REAL", address="%MX0.5.1")]),
            dict(
                global_variables=[
                    dict(name="a", type="DINT", address="%MD5.50"),
                    dict(name="b", type="INT", address="%MW5.51"),
                ]
            ),
            dict(global_variables=REQUEST["global_variables"] * 2),
            dict(bindings=[dict(task="unknown", program="none")]),
            dict(variables_csv="oops"),
            dict(variables_csv=header + 'X,"INT,,,,VAR_GLOBAL'),
            dict(variables_csv=header + "x,BOOL,0,,,VAR_EXTERNAL\n"),
            dict(variables_csv=header + "x,BOOL,0,,,VAR_GLOBAL,extra\n"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                plan(self.p, {}, **invalid)

    def test_corrupt_page_or_chain_cannot_be_appended_to(self):
        catalog = Catalog(self.raw)
        for offset in (
            8,
            catalog.meta[2] + 16,
            catalog.meta[7] + 24,
            catalog.meta[5] + 72,
            catalog.pages[3][0][0] + 36,
            catalog.pages[6][0][0] + 36,
            catalog.pages[5][1][0] + 22,
            catalog.pages[7][0][0] + 40,
        ):
            data = bytearray(self.raw)
            struct.pack_into("<I", data, offset, 0)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                Catalog(data)
        data = bytearray(self.raw)
        data[catalog.end] = 1
        with self.assertRaises(ValueError):
            plan(Project(bytes(data)), {}, **REQUEST)

    def test_declaration_index_split_reopens_and_preserves_order(self):
        p = self.p
        for n in range(3):
            _, p = plan(
                p,
                {},
                global_variables=[dict(name=f"Value{100 * n + i}", type="INT") for i in range(100)],
            )
        self.assertGreater(len(Catalog(p.binary).pages[5]), 2)
        self.assertEqual(
            [v["name"] for v in Project(p.binary).find("GVL")["variables"]],
            [f"Value{i}" for i in range(300)],
        )
        self.assertEqual(p.tasks, self.p.tasks)

    def test_append_externals_without_changing_existing_code(self):
        args = REQUEST | dict(external_variables={"Program_1": ["G_Demo"]})
        report, v = plan(self.p, {}, **args)
        self.assertEqual(report["updated_programs"][0]["program"], "Program_1")
        self.assertEqual(v.sources[57], self.p.sources[57])
        self.assertEqual(v.entries[57]["variables"][0]["scope"], "VAR_EXTERNAL")
        for bad in (
            {"Program_1": ["g_demo"]},
            {"Program_1": ["missing"]},
            {"GVL": ["G_Demo"]},
            {"DemoStep": []},
            {"Program_1": ["G_Demo"], "#57": ["G_Demo"]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(v, {}, external_variables=bad)

    def test_manifest_stale_plan_source_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = root / "input.pro"
            path.write_bytes(self.raw)
            ro = Workspace([root], read_only=True)
            ro.load(path)
            report, _ = ro.additions_plan(**REQUEST)
            key = report["plan_sha256"]
            with self.assertRaisesRegex(ValueError, "只读"):
                ro.save_additions("a", key, **REQUEST)
            ws = Workspace([root], root / "out")
            ws.load(path)
            with self.assertRaisesRegex(ValueError, "计划"):
                ws.save_additions("a", key, **(REQUEST | dict(bindings=[])))
            self.assertFalse((root / "out").exists())
            saved = ws.save_additions("a", key, **REQUEST)
            self.assertEqual(ws.current.binary, self.raw)
            verified = ws.verify_saved(saved["path"])
            for field in (
                "same_binary",
                "same_objects",
                "same_libraries",
                "same_configuration",
                "same_metadata",
            ):
                self.assertTrue(verified[field])
            with self.assertRaisesRegex(ValueError, "已存在"):
                ws.save_additions("a", key, **REQUEST)
            path.write_bytes(self.raw + b"!")
            with self.assertRaisesRegex(ValueError, "源文件已变化"):
                ws.save_additions("b", key, **REQUEST)

    def test_730_byte_layout_combined_edits(self):
        cfg = self.p.config
        self.assertTrue(cfg.profile)
        self.assertEqual(cfg.model_code, 0xC14)
        self.assertEqual(cfg.pmx.mask, 0)
        settings = cfg.serial_changes("COM1", station=12, baud_rate=57600, protocol="Modbus RTU")
        self.assertEqual(settings, {"330": "12", "331": "#3", "338": "#2"})
        settings.update({"106": "503", "107": "32400", "556": "192.168.1.19"})
        updates = {"system:" + key: v for key, v in settings.items()}
        data = self.p.render({}, settings=updates)
        self.p.verify(data, {}, settings=updates)
        self.assertGreater(Catalog(data).end, Catalog(self.raw).end)
        self.assertEqual(len(data), len(self.raw))
        new = Project(data)
        self.assertEqual(new.config.mirrors, {106: 503, 107: 32400})
        self.assertEqual(new.config.public("system:338")["decoded"], 57600)
        self.assertEqual(new.config.pmx.raw, cfg.pmx.raw)
        self.assertEqual(new.sources, self.p.sources)

    def test_730_byte_conflicting_capabilities_stay_read_only(self):
        from fpwin_mcp.configuration import rewrite

        key = self.p.config.memory_key
        raw = bytearray(self.p.content(key))
        struct.pack_into("<II", raw, 34, 0x800000, 0)
        out = bytearray(self.raw)
        rewrite(out, self.p.contents[key], bytes(raw), "test flags")
        cfg = Project(bytes(out)).config
        self.assertFalse(cfg.profile)
        self.assertEqual(cfg.model_code, self.p.config.model_code)
        self.assertIsNone(cfg.pmx)
        with self.assertRaises(ValueError):
            cfg.serial_changes("COM1", station=2)

    def test_730_enabled_axis_and_position_table(self):
        from fpwin_mcp.configuration import rewrite

        out = bytearray(self.raw)
        pm = self.p.config.pmx
        row = self.p.config.rows[454]
        raw = bytearray(pm.raw)
        struct.pack_into("<H", raw, 14, 1)
        struct.pack_into("<I", raw, 82, 99)
        rewrite(out, self.p.contents[pm.key], bytes(raw), "test axis")
        rewrite(out, self.p.sysrows[row.key], row.patch("#1"), "test channel", row=True)
        p = Project(bytes(out))
        changes = {
            "pmx:CH0.axis.startup_speed": 98,
            "pmx:CH0.table1.target_speed": 950,
            "pmx:CH0.table1.accel_ms": 120,
            "pmx:CH0.table1.decel_ms": 120,
            "pmx:CH0.table1.movement": 100,
        }
        data = p.render({}, settings=changes)
        p.verify(data, {}, settings=changes)
        altered = Project(data).config.pmx
        self.assertEqual(altered.values(0)["startup_speed"], 98)
        self.assertEqual(altered.values(0, 1)["target_speed"], 950)
        self.assertEqual(altered.values(0, 1)["movement"], 100)
        self.assertEqual(altered.raw[506:], pm.raw[506:])

    def test_different_names_in_parallel_copies_have_distinct_guids(self):
        _, a = plan(self.p, {}, programs=[dict(name="FirstCopy", code="DT100 := 1;")])
        _, b = plan(self.p, {}, programs=[dict(name="SecondCopy", code="DT100 := 1;")])
        self.assertNotEqual(string(a.content(60), 4)[0], string(b.content(60), 4)[0])
