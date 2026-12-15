"""Artificial FP-XH blocks and static call sites. No PLC or vendor IDE needed."""

import json
import struct
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp.asc import AscProject
from fpwin_mcp.configuration import config_delta
from fpwin_mcp.pmx import AXIS, TABLE, require_pmx
from fpwin_mcp.pmx_usage import runtime_impact, runtime_writes
from fpwin_mcp.project import Project
from fpwin_mcp.workspace import Workspace
from tests.samples import LD, ST, asc, native, positioning


class PmxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "test.pro"
        self.ws = Workspace([self.root], self.root / "copies")
        self.load()

    def load(self, **options):
        self.original = native(hardware={"pmx_room": 160, "pmx": positioning(), **options})
        self.path.write_bytes(self.original)
        self.ws.load(self.path)

    def update(self, edits):
        return self.ws.set_settings("pmx", edits, self.ws.current.config.sha256)

    def test_decode_and_preserve_every_untouched_byte(self):
        cfg = self.ws.current.config
        pmx = require_pmx(cfg)
        self.assertEqual(pmx.key, 23)
        self.assertEqual(pmx.axis(5, True)["settings"]["home_coordinate"], -5)
        self.assertEqual(pmx.axis(5, True)["repeat_count"], 6)
        self.assertEqual(pmx.axis(1, True)["pulse_output"], "CW/CCW")
        self.assertEqual(pmx.table(5, 20)["settings"]["movement"], -19)
        self.assertEqual(pmx.table(0, 1)["mode"], "absolute")
        self.assertEqual(pmx.table(5, 20)["pattern"], "E")
        edits = {
            "CH0.axis.startup_speed": 99999,
            "CH1.axis.home_coordinate": -1060000000,
            "CH1.axis.jog_speed": 1,
            "CH0.table1.dwell_ms": 32767,
            "CH5.table20.movement": -1073741824,
            "CH5.table20.target_speed": 100000,
        }
        self.update(edits)
        raw = bytearray(positioning())
        for offset, fmt, value in [
            (82, "I", 99999),
            (164, "i", -1060000000),
            (172, "I", 1),
            (502, "H", 32767),
            (3378, "i", -1073741824),
            (3374, "I", 100000),
        ]:
            struct.pack_into("<" + fmt, raw, offset, value)
        actual = self.ws.current
        self.assertEqual(actual.content(23), raw)
        self.assertEqual(len(actual.binary), len(self.original))
        self.assertEqual(
            {row["key"] for row in config_delta(cfg, actual.config)}, {"pmx:" + k for k in edits}
        )
        block = actual.contents[23]
        end = block.offset + block.capacity
        self.assertEqual(actual.binary[: block.offset], self.original[: block.offset])
        self.assertEqual(actual.binary[end:], self.original[end:])
        self.assertIn("pps", self.ws.preview()["diff"])
        self.ws.discard()
        self.assertEqual(self.ws.current.binary, self.original)

    def test_all_writable_bounds_and_read_only_fields(self):
        pmx = self.ws.current.config.pmx
        for group, fields in (("axis", AXIS), ("table7", TABLE)):
            for field, spec in fields.items():
                key = f"CH2.{group}.{field}"
                if not spec.bounds:
                    with self.assertRaisesRegex(ValueError, "只读"):
                        pmx.patch({key: 1})
                    continue
                lo, hi = spec.bounds
                for val in (lo, hi):
                    self.assertEqual(len(pmx.patch({key: val})), 3486)
                for val in (lo - 1, hi + 1, "1", True, 1.0):
                    with self.assertRaises(ValueError):
                        pmx.patch({key: val})
        for invalid in (
            "CH6.axis.jog_speed",
            "CH1.table21.movement",
            "CH0.table0.dwell_ms",
            "CH0.axis.foo",
        ):
            with self.assertRaises(ValueError):
                self.update({invalid: 3})
        self.assertFalse(self.ws.dirty)

    def test_stale_or_partial_edit_cannot_replace_draft(self):
        token = self.ws.current.config.sha256
        self.update({"CH2.axis.jog_speed": 2000})
        draft = self.ws.current.binary
        with self.assertRaisesRegex(ValueError, "摘要"):
            self.ws.set_settings("pmx", {"CH1.axis.jog_speed": 3000}, token)
        with self.assertRaises(ValueError):
            self.update({"CH1.axis.jog_speed": 3000, "CH3.axis.control_code": 31})
        self.assertEqual(self.ws.current.binary, draft)
        self.update({"CH2.axis.jog_speed": 1002})
        self.assertFalse(self.ws.dirty)
        self.assertEqual(self.ws.current.binary, self.original)

    def test_unknown_header_partition_or_model_rejects_only_pmx(self):
        for off in (0, 5, 7, 8, 10, 74, 76, 480, 482):
            raw = bytearray(positioning())
            raw[off] ^= 1
            self.load(pmx=bytes(raw))
            cfg = self.ws.current.config
            self.assertTrue(cfg.pmx_issue)
            self.assertFalse(cfg.problems)
            self.assertTrue(cfg.public("system:330")["editable"])
            with self.assertRaises(ValueError):
                self.update({"CH0.axis.jog_speed": 2000})
        self.load(code=0)
        self.assertIsNone(self.ws.current.config.pmx)
        self.assertFalse(self.ws.dirty)

    def test_paired_disabled_and_unknown_channels_are_not_writable(self):
        self.load(pmx=positioning(0x107))
        pmx = self.ws.current.config.pmx
        self.assertEqual(pmx.info()["interpolation_groups"], [[0, 1]])
        for ch in (0, 1, 3, 4, 5):
            self.assertFalse(pmx.axis(ch, True)["editable"])
            with self.assertRaises(ValueError):
                self.update({f"CH{ch}.table2.movement": 1})
        self.assertTrue(pmx.axis(2, True)["editable"])
        self.load(pmx=positioning(0x43))
        with self.assertRaisesRegex(ValueError, "未识别位"):
            self.update({"CH0.axis.startup_speed": 200})
        self.load(duplicate=True)
        with self.assertRaisesRegex(ValueError, "配置存在问题"):
            self.update({"CH0.axis.startup_speed": 200})

    def test_capacity_failure_leaves_existing_serial_edit(self):
        self.load(pmx_room=0)
        self.ws.set_settings("system", {"330": "9"}, self.ws.current.config.sha256)
        draft = self.ws.current.binary
        many = {
            f"CH{ch}.table{i}.movement": -123456 * ch - 9973 * i for ch in range(6) for i in range(1, 21)
        }
        with self.assertRaisesRegex(ValueError, "压缩后需"):
            self.update(many)
        self.assertEqual(self.ws.current.binary, draft)
        self.assertEqual(self.ws.settings, {"system:330": "9"})
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_combined_save_external_change_and_v2_compatibility(self):
        self.load(ethernet=True, source="F385_Positioning_WriteData(3, privateTable, 9, 3, 40);")
        self.update({"CH3.table5.movement": 1234})
        self.ws.set_settings("system", {"330": "10"}, self.ws.current.config.sha256)
        result = self.ws.save("copy", self.ws.preview()["diff_sha256"])
        self.assertEqual(result["pmx_runtime"]["total"], 1)
        dest = Path(result["path"])
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.ws.verify_saved(dest)["changed_pmx_fields"], [])
        value = Project(dest.read_bytes())
        self.assertEqual(value.config.rows[330].value, "10")
        dest.write_bytes(value.render({}, settings={"pmx:CH3.table5.movement": 2222}))
        info = self.ws.verify_saved(dest)
        self.assertFalse(info["same_configuration"])
        self.assertEqual(info["changed_blocks"], ["23"])
        self.assertEqual(info["changed_pmx_fields"], ["CH3.table5.movement"])
        self.assertEqual(info["changed_settings"], [])
        self.assertTrue(info["same_objects"])
        manifest = dest.with_name("review.json")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertNotIn("privateTable", json.dumps(data))
        self.assertEqual(len(data["snapshot"]["pmx"]["CH3.table5.movement"]), 64)
        data["snapshot"].pop("pmx")
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(self.ws.verify_saved(dest)["changed_pmx_fields"])

    def test_verify_rejects_even_reserved_byte_change(self):
        old = self.ws.current.config
        edits = {"CH1.axis.jog_speed": 1200}
        raw = bytearray(old.pmx.patch(edits))
        raw[-1] ^= 1
        other = Project(native(hardware={"pmx": raw})).config
        with self.assertRaisesRegex(ValueError, "预留区"):
            old.verify(other, {"pmx:CH1.axis.jog_speed": 1200})

    def test_runtime_regions_are_word_based_and_dynamic_offsets_stay_unknown(self):
        self.load(
            source="""(* F385_Positioning_WriteData() *)
x:='F385_Positioning_WriteData()'; // F385_Positioning_WriteData()
E_F385_Positioning_WriteData(SYS_PMX_CHANNEL_2, Addr(A[1,2]), 1, 2, 17);
F385_Positioning_WriteData(s1_Area:=SYS_POSITIONING_AREA_TABLE_DATA,
    s2_Start:=Adr_Of_Var(T), n_Number:=9, s1_Channel:=slot, d_Offset:=(idx-1)*10);
F385_Positioning_WriteData(2, x, 2, 1, 2);
F385_Positioning_WriteData(2, x, 1, 3, 18);"""
        )
        calls = runtime_writes(self.ws.current)
        self.assertEqual([r["line"] for r in calls], [3, 4, 6, 7])
        self.assertEqual(calls[0]["source_expression"], "Addr(A[1,2])")
        self.assertIsNone(calls[1]["offset"])
        self.assertEqual(calls[1]["offset_expression"], "(idx-1)*10")
        self.assertFalse(calls[2]["possible_override"])
        self.update(
            {
                "CH2.axis.jog_speed": 3000,
                "CH3.axis.jog_speed": 2000,
                "CH2.table2.dwell_ms": 1,
                "CH2.table2.movement": 2,
            }
        )
        hits = self.ws.preview()["pmx_runtime"]["possible_overrides"]
        self.assertEqual([r["line"] for r in hits], [3, 4, 7])
        self.assertEqual(hits[0]["fields"], ["pmx:CH2.axis.jog_speed"])
        self.assertEqual(hits[2]["fields"], ["pmx:CH2.table2.dwell_ms"])

    def test_dut_size_and_ld_network(self):
        src = """TYPE Settings
STRUCT
    a : DINT;
    b : ARRAY [0..2] OF INT;
END_STRUCT
END_TYPE
"""
        src += ST.replace("instance : FB_Count;", "cfg : Settings;").replace(
            "instance(bRun := TRUE);", "F385_Positioning_WriteData(1, a, Size_Of_Var(cfg), 2, 0);"
        )
        src += LD.replace(
            "B(B_FB,FB_Count!",
            "B(B_COMMENT,,F385_Positioning_WriteData!);\n B(B_F,F385_Positioning_WriteData!",
        )
        prj = AscProject(asc(src), ".asc")
        calls = runtime_writes(prj)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["word_count"], 5)
        self.assertEqual(calls[1]["network"], 1)
        self.assertIsNone(calls[1]["possible_override"])
        self.assertIsNone(runtime_impact(prj, {}))

    def test_nested_dut_members_only_match_complete_fields(self):
        types = """TYPE Entry
STRUCT
    mode : INT;
    pattern : INT;
    acc : INT;
    dec : INT;
    speed : DINT;
    move : DINT;
    waitMs : INT;
END_STRUCT
END_TYPE
TYPE AxisData
STRUCT
    tableRow : Entry;
END_STRUCT
END_TYPE
"""
        statement = """F385_Positioning_WriteData(ch, Adr_Of_Var(cfg.tableRow),
          Size_Of_Var(cfg.tableRow), 3, (row - 1) * 10);"""
        src = types + ST.replace("instance : FB_Count;", "cfg : AxisData;").replace(
            "instance(bRun := TRUE);", statement
        )
        row = runtime_writes(AscProject(asc(src), ".asc"))[0]
        self.assertIsNone(row["offset"])
        self.assertEqual(row["table_expression"], "row")
        self.assertEqual(row["word_count"], 9)
        self.assertEqual(len(row["source_fields"]), 7)
        self.assertEqual(
            row["source_fields"][5],
            dict(source_member="move", source_word=6, words=2, pmx_field="movement"),
        )
        partial = src.replace("Size_Of_Var(cfg.tableRow)", "7")
        hit = runtime_writes(AscProject(asc(partial), ".asc"))[0]
        self.assertEqual(hit["source_fields"][-1]["pmx_field"], "target_speed")
        unknown = src.replace("(row - 1) * 10", "offset")
        self.assertNotIn("source_fields", runtime_writes(AscProject(asc(unknown), ".asc"))[0])

    def test_unreadable_st_does_not_commit_a_failed_edit(self):
        self.load(source="(* F385_Positioning_WriteData(")
        with self.assertRaisesRegex(ValueError, "未闭合"):
            self.update({"CH1.axis.jog_speed": 100})
        self.assertFalse(self.ws.dirty)
        self.assertEqual(self.ws.current.binary, self.original)
