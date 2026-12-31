"""Definition checks use only synthetic program words and drawings."""

import struct
import unittest
from dataclasses import replace

from fpwin_mcp.fpx import CELL
from fpwin_mcp.fpx_batch import preview
from fpwin_mcp.fpx_project import _prepare
from fpwin_mcp.gr7_audit import audit
from tests.test_gr7_inline_timers import native, timer


def start(number, mode="TMY"):
    return dict(stages=["X0"], outputs=[timer(number, mode=mode)])


def contact(number, coil="R0"):
    return dict(stages=[f"T{number}"], outputs=[dict(coil=coil)])


class AuditTests(unittest.TestCase):
    def test_high_tmy_and_zero_are_independent(self):
        values = [0, 255, 256, 300, 511, 512, 1023]
        obj = native(*(start(t) for t in values))
        result = audit(obj, [f"T{t}" for t in values])
        self.assertFalse(result["hold_for_review"])
        self.assertEqual(result["definition_counts"]["timer"], len(values))
        self.assertEqual(result["duplicate_groups"]["timer"], 0)
        refs = result["timer_crossrefs"]
        self.assertEqual(refs["T300"]["definitions"]["items"][0]["words"][:3], ["FFFE", "F8F9", "FA2C"])
        self.assertEqual(refs["T0"]["definitions"]["items"][0]["words"][:2], ["F8F9", "FA00"])

    def test_grid_with_unpaged_program_words_is_not_a_valid_definition(self):
        for low in (0, 44):
            obj = native(start(low))
            net = obj.networks[0][0]
            image = bytearray(net.image)
            struct.pack_into(">Q", image, 12 + 8 * CELL.size, 300)
            obj.networks[0][0] = replace(net, image=bytes(image))
            result = audit(obj)
            issue = result["issues"]["items"][0]
            self.assertEqual(issue["kind"], "timer_encoding_mismatch")
            self.assertEqual(issue["expected_words"][:3], ["FFFE", "F8F9", "FA2C"])
            self.assertTrue(issue["missing_page"])
            self.assertEqual(issue["unpaged_candidate"], f"T{low}")
            self.assertEqual(result["definition_counts"]["timer"], 0)
            self.assertTrue(result["hold_for_review"])
            self.assertEqual(result["instruction_sources"]["raw"], 1)

    def test_malformed_preset_is_not_misidentified_as_zero(self):
        obj = native(start(311))
        net = obj.networks[0][0]
        obj.networks[0][0] = replace(net, words=net.words[:-2] + bytes(2))
        issue = audit(obj)["issues"]["items"][0]
        self.assertNotIn("missing_page", issue)
        self.assertNotIn("unpaged_candidate", issue)

    def test_duplicates_are_grouped_across_blocks_and_time_bases(self):
        spec = dict(
            model="FP_XH_T",
            programs=[
                dict(name="A", networks=[start(8), contact(8)]),
                dict(name="B", networks=[start(8, "TMX"), contact(8)]),
            ],
        )
        result = preview(spec)["definition_audit"]
        self.assertEqual(result["duplicate_groups"]["timer"], 1)
        self.assertEqual(result["duplicate_groups"]["coil"], 1)
        self.assertEqual(result["issue_counts"], {"duplicate_definition": 2})
        self.assertEqual([s["pb"] for s in result["issues"]["items"][0]["sites"]], [1, 2])

    def test_old_reference_across_blocks_and_disabling_its_definition(self):
        blocks = [dict(name="A", networks=[start(3)]), dict(name="B", networks=[start(6), contact(3)])]
        for enabled in (True, False):
            blocks[0]["enabled"] = enabled
            obj = _prepare(dict(model="FP_XH_T", programs=blocks))[1]
            result = audit(obj, ["T3"])
            issue = result["issues"]["items"][0]
            self.assertEqual(
                issue["kind"], "check_adjacent_timer" if enabled else "no_active_definition"
            )
            self.assertEqual(issue["nearby_unused_timer"]["operands"][0], "T6")
            self.assertEqual(issue["contact"]["pb"], 2)
            self.assertEqual(result["timer_crossrefs"]["T3"]["definitions"]["total"], int(enabled))
            if not enabled:
                self.assertEqual(issue["drawing_sites"][0]["reason"], "disabled_pb")
            obj.programs[0]["enabled"] = None
            self.assertEqual(audit(obj)["unknown_pbs"], [1])

    def test_inline_timers_and_explicitly_used_timer_do_not_trigger_adjacency(self):
        obj = native(
            start(8),
            dict(stages=["X0", timer(3)], outputs=[dict(coil="R1")]),
            contact(8),
            start(9),
            contact(8, "R2"),
            contact(9, "R3"),
        )
        self.assertEqual(audit(obj)["issues"]["total"], 0)

    def test_pages_cover_all_missing_contacts_and_invalid_filters_rejected(self):
        obj = native(contact(3), contact(3, "R1"))
        first = audit(obj, ["T3"], limit=1)
        self.assertEqual(first["issues"]["next_offset"], 1)
        self.assertEqual(first["timer_crossrefs"]["T3"]["contacts"]["total"], 2)
        second = audit(obj, ["T3"], offset=1, limit=1)
        self.assertEqual(second["issues"]["items"][0]["contact"]["network"], 2)
        for args in [(["T3"] * 17,), (["T1024"],), (["DT0"],), (["T03"],), ([], 0, 101), ([], -1, 1)]:
            with self.assertRaises(ValueError):
                audit(obj, *args)
