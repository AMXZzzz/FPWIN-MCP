"""Offline serial preflight on synthetic FP0R settings and converted ladder records."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fpwin_mcp import fp0r, gr7_ladder, new_project, pro7
from fpwin_mcp.project import PRO775
from fpwin_mcp.workspace import Workspace
from tests.samples import GR_BODY
from tests.test_hardware18 import raw_copy

COPY = """B(B_F,F11_COPY!,,13,0,20,5,,?DEN?Ds?AENO?Cd1_Start?Cd2_End);
B(B_VARIN,,3,11,2,13,4,);
B(B_VAROUT,,DT20,20,2,22,4,);
B(B_VAROUT,,DT22,20,3,22,5,);"""
WIDE = """B(B_F,F31_DMUL!,,13,0,20,5,,?DEN?D@'s1'?Ds2?AENO?Cd);
B(B_VARIN,,DDT30,11,2,13,4,);
B(B_VARIN,,65536,11,3,13,5,);
B(B_VAROUT,,DDT34,20,2,22,4,);"""
NOTES = """B(B_COMMENT,,DT21,1,0,12,1,);
L(1,0,1,5);"""


def converted(config, *networks):
    head, rest = GR_BODY.split("NETWORK_BODY\r\n", 1)
    tail = rest.split("END_NETWORK_BODY", 1)[1]
    source = "".join(head + "NETWORK_BODY\n" + rows + "\nEND_NETWORK_BODY" + tail for rows in networks)
    item = dict(name="Main", kind="PRG", library="", language="LD_GR", id=1)
    return SimpleNamespace(config=config, entries={1: item}, sources={1: source})


class BufferTests(unittest.TestCase):
    def test_fp0r_capacities_and_other_models(self):
        self.assertEqual(
            set(new_project.blank().config.serial_receive_buffers()), {"COM0", "COM1", "COM2", "COM3"}
        )
        for model in fp0r.MODELS:
            p = new_project.blank(model=model)
            self.assertEqual(p.config.serial_receive_buffers()["TOOL"]["status"], "zero_capacity")
            config = raw_copy(p, {319: "4096", 320: "2048", 339: "0", 340: "2048"}).config
            result = config.serial_ports(True)["receive_buffers"]
            self.assertEqual((result["TOOL"]["last"], result["COM1"]["last"]), (6143, 2047))
            self.assertEqual(result["TOOL"]["field_ids"], [319, 320])
            self.assertEqual(result["COM1"]["matching_globals"], [])

    def test_invalid_and_redacted_values(self):
        p = new_project.blank(model=fp0r.MODEL)
        config = raw_copy(p, {319: "12314", 320: "2", 339: "a", 340: "123"}).config
        self.assertEqual(config.serial_receive_buffers()["TOOL"]["status"], "out_of_range")
        self.assertEqual(config.serial_receive_buffers()["COM1"]["status"], "unknown")
        config.fields["system:319"]["sensitive"] = True
        self.assertEqual(
            config.serial_receive_buffers()["TOOL"], dict(field_ids=[319, 320], status="unknown")
        )

    def test_saved_build_preflight_and_matching_gvl(self):
        _, p = new_project.plan(
            dict(
                model="FP0R16",
                global_variables=[dict(name="Rx", type="ARRAY[0..15] OF WORD", address="%MW5.20")],
            )
        )
        p = raw_copy(p, {319: "20", 320: "16", 339: "100", 340: "16"})
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        src = folder / "Buffer.pro"
        src.write_bytes(p.binary)
        w = Workspace([folder], read_only=True)
        w.load(src)
        result = pro7.build_matrix(w, dict(version=PRO775, enabled=True))
        self.assertTrue(result["ready_for_local_build"])
        self.assertFalse(result["compiled_by_mcp"])
        self.assertTrue(result["serial_receive_buffers"]["TOOL"]["matching_globals"])
        missing = [i["port"] for i in result["issues"] if i["code"] == "serial_buffer_unmatched"]
        self.assertEqual(missing, ["COM1"])
        self.assertEqual(src.read_bytes(), p.binary)

    def test_only_implicit_middle_word_and_high_word_intersect(self):
        p = raw_copy(new_project.blank(model=fp0r.MODEL), {319: "21", 320: "1", 339: "37", 340: "1"})
        issues = []
        data = pro7._buffer_check(converted(p.config, COPY, WIDE, NOTES), issues)
        (a,) = data["TOOL"]["overlaps"]
        (b,) = data["COM1"]["overlaps"]
        self.assertEqual(
            (a["network"], a["expanded_by"], a["first_shared"], a["last_shared"]), (1, "F11", 21, 21)
        )
        self.assertEqual(
            (b["network"], b["expanded_by"], b["first_shared"], b["last_shared"]), (2, "F31", 37, 37)
        )
        self.assertTrue(all(i["level"] == "warning" for i in issues))
        self.assertEqual(sum(i["code"] == "ld_gr_buffer_overlap" for i in issues), 2)

    def test_no_inference_for_moved_ambiguous_or_indirect_outputs(self):
        p = raw_copy(new_project.blank(model=fp0r.MODEL), {319: "21", 320: "1", 339: "37", 340: "1"})
        mixed = converted(
            p.config,
            COPY.replace("DT22,20", "DT22,21"),
            WIDE.replace("DDT34", "DDT34IX"),
            COPY + "\n" + WIDE,
            WIDE.replace("Cd);", "Cz);"),
            NOTES,
        )
        issues = []
        result = pro7._buffer_check(mixed, issues)
        self.assertEqual([e["overlap_count"] for e in result.values()], [0, 0])
        self.assertFalse(any(i["code"] == "ld_gr_buffer_overlap" for i in issues))

    def test_count_all_limit_display_and_exclude_libraries(self):
        p = raw_copy(new_project.blank(model=fp0r.MODEL), {339: "31", 340: "1"})
        mixed = converted(p.config, *([WIDE] * 23))
        result = pro7._buffer_check(mixed, [])["COM1"]
        self.assertEqual((result["overlap_count"], len(result["overlaps"])), (23, 20))
        self.assertEqual(result["overlaps"][0]["operand"], "DDT30")
        mixed.entries[1]["library"] = "External"
        self.assertEqual(pro7._buffer_check(mixed, [])["COM1"]["overlap_count"], 0)

    def test_ignore_only_comment_sheets_with_the_converter_name(self):
        p = converted(None, NOTES)
        item = p.entries[1]
        self.assertFalse(gr7_ladder.conversion_notes_only(p, item))
        item["name"] = "GR_1_README"
        self.assertTrue(gr7_ladder.conversion_notes_only(p, item))
        p.sources[1] = converted(None, NOTES, COPY).sources[1]
        self.assertFalse(gr7_ladder.conversion_notes_only(p, item))
