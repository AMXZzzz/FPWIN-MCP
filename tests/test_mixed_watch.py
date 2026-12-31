import unittest
from unittest.mock import patch

from fpwin_mcp.analysis import hash_json
from fpwin_mcp.fpx_words import relay_bits
from fpwin_mcp.ladder_watch import describe, ladder
from fpwin_mcp.mewtocol import Monitor, create_server, parse_target
from tests.test_gr7_inline_timers import native, timer


def compare(left="DT10", right="K0", bits=16, operator="<"):
    return dict(compare=operator, bits=bits, left=left, right=right)


def mapping(stages, outputs=None):
    net = native(dict(stages=stages, outputs=outputs or [dict(coil="Y0")])).networks[0][0]
    return describe(net, "Main", 1, "0" * 64)


class Mixed(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.m = Monitor(parse_target("--simulate --read-dt 10:14 --contacts X0 Y0 R0 --watch".split()))
        self.m.peer.words.update({10: 65535, 11: 65535, 12: 4, 13: 0, 14: 1})
        self.m.peer.contacts["X0000"] = True

    def test_indexed_monitor_uses_signed_offset_and_rechecks_index(self):
        monitor = Monitor(
            parse_target("--simulate --read-dt 10:14 --contacts Y0 --read-aux I0 --watch".split())
        )
        monitor.peer.aux["I0"] = 65535
        monitor.peer.words[11] = 65535
        table = mapping([compare("I0DT12")])
        with patch.object(monitor, "_read", side_effect=AssertionError):
            self.assertIsNone(ladder(monitor, table)["samples"][0]["elements"][0]["comparison"])
        stop = dict(row=1, column=10, field="sample_condition", equals=True)
        result = ladder(monitor, table, include_operands=True, stop_at=stop)
        row = result["samples"][0]
        self.assertTrue(result["trigger"]["matched"])
        self.assertEqual((row["frames"], result["max_frames_per_sample"]), (4, 4))
        self.assertEqual(
            row["indexed_reads"]["I0DT12"],
            dict(index="I0", displacement=-1, address="DT11", value=65535, status="sampled"),
        )
        self.assertEqual(row["elements"][0]["inputs"], [-1, 0])
        with patch.object(monitor, "_aux", side_effect=[65535, 0]):
            drift = ladder(monitor, table, include_operands=True, stop_at=stop)
        row = drift["samples"][0]
        self.assertFalse(drift["trigger"]["matched"])
        self.assertIsNone(row["indexed_reads"]["I0DT12"]["value"])
        self.assertEqual(row["indexed_reads"]["I0DT12"]["status"], "index_changed")
        self.assertIsNone(row["cells"][0]["sample_condition"])

    def test_indexed_restricted_dt_and_special_words_not_read(self):
        for base, offset, status in [
            (0, 65535, "out_of_range"),
            (65535, 1, "out_of_range"),
            (12, 3, "not_authorized"),
            (12, 0, "not_authorized"),
        ]:
            monitor = Monitor(
                parse_target(
                    "--simulate --read-dt 10:14 --read-sd 12:12 --contacts Y0 --read-aux I0 --watch".split()
                )
            )
            monitor.peer.aux["I0"] = offset
            operand = f"I0DT{base}"
            with (
                self.subTest(operand=operand, offset=offset),
                patch.object(monitor, "_read", side_effect=AssertionError),
            ):
                row = ladder(monitor, mapping([compare(operand)]), include_operands=True)["samples"][0]
                self.assertEqual(row["indexed_reads"][operand]["status"], status)
                self.assertIsNone(row["elements"][0]["comparison"])
        with patch.object(self.m, "_aux", side_effect=AssertionError):
            result = ladder(self.m, mapping([compare("I1DT10")]), include_operands=True)
            self.assertIn("I1DT10", result["not_sampled"])
            self.assertIsNone(result["samples"][0]["elements"][0]["comparison"])

    def test_indexed_output_does_not_modify_the_value(self):
        monitor = Monitor(
            parse_target("--simulate --read-dt 10:14 --contacts X0 --read-aux I1 --watch".split())
        )
        monitor.peer.words[11] = 7
        monitor.peer.aux["I1"] = 1
        table = mapping(["X0"], [dict(function="F0", operands=["K5", "I1DT10"])])
        row = ladder(monitor, table, include_operands=True)["samples"][0]
        self.assertEqual(row["elements"][0]["sample_operands"]["destination"], {"I1DT10": 7})
        self.assertEqual(monitor.peer.words, {11: 7})

    def test_signed(self):
        for bits in (16, 32):
            for op, expect in [
                ("<", True),
                (">", False),
                ("=", False),
                ("<>", True),
                ("<=", True),
                (">=", False),
            ]:
                with self.subTest(bits=bits, op=op):
                    w = mapping(["X0", compare(right="DT12", bits=bits, operator=op)])
                    s = ladder(self.m, w)["samples"][0]
                    self.assertEqual(s["elements"][0]["inputs"], [-1, 4])
                    self.assertIs(s["elements"][0]["comparison"], expect)
                    self.assertIs(s["cells"][-1]["sample_condition"], expect)
                    self.assertFalse(s["cells"][-1]["value"])

    def test_relay_word(self):
        contacts = list(relay_bits("WR38")) + list(relay_bits("WR39"))
        w = mapping([compare("WR38", bits=32)])
        m = Monitor(parse_target(["--simulate", "--watch", "--contacts", "Y0", *contacts]))
        m.peer.contacts["R039F"] = True
        result = ladder(m, w)["samples"][0]
        self.assertEqual(result["elements"][0]["inputs"], [-2147483648, 0])
        self.assertIs(result["cells"][0]["sample_condition"], True)
        restricted = ladder(self.m, w)
        self.assertEqual(set(contacts), set(restricted["not_sampled"]))
        self.assertIsNone(restricted["samples"][0]["elements"][0]["comparison"])

    def test_incomplete_word_not_read(self):
        w = mapping([compare("DT14", "DT10", 32)])
        r = ladder(self.m, w)
        self.assertEqual(r["not_sampled"], ["DT14", "DT15"])
        sample = r["samples"][0]
        self.assertNotIn("DT14", sample["values"])
        self.assertEqual(sample["elements"][0]["inputs"], [None, -1])
        self.assertIsNone(sample["cells"][0]["sample_condition"])

    def test_timer_and_edge(self):
        for stage in (timer(), dict(edge="DF"), dict(edge="DF/")):
            s = ladder(self.m, mapping(["X0", stage]))["samples"][0]
            self.assertIsNone(s["cells"][-1]["sample_condition"])
            if "timer" in stage:
                self.assertTrue(s["elements"][0]["sample_condition"])
        r = ladder(self.m, mapping(["X0", {"not": True}]))["samples"][0]
        self.assertFalse(r["cells"][-1]["sample_condition"])

    def test_parallel(self):
        w = mapping(
            [[["R0"], [compare()]]], [dict(function="F0", operands=["K4", "DT14"]), dict(coil="Y0")]
        )
        result = ladder(self.m, w)["samples"][0]
        self.assertTrue(result["cells"][-1]["sample_condition"])
        self.assertTrue(result["elements"][-1]["sample_condition"])
        self.assertEqual(self.m.peer.words[14], 1)

    async def test_only_dt(self):
        t = parse_target("--simulate --watch --read-dt 10:12".split())
        w = mapping([compare(operator="=")], [dict(function="F35", operands=["DT10"])])
        self.assertEqual(w["cells"], [])
        r = (await create_server(t).call_tool("monitor_mewtocol_ladder", dict(watch=w)))[1]
        self.assertTrue(r["samples"][0]["elements"][-1]["sample_condition"])

    async def test_operands_opt_in(self):
        w = mapping(["X0"], [dict(function="F8", operands=["DT10", "DT12", "DT14"])])
        s = ladder(self.m, w)["samples"][0]
        self.assertNotIn("DT10", s["values"])
        self.assertNotIn("sample_operands", s["elements"][0])
        r = ladder(self.m, w, include_operands=True)
        self.assertEqual(r["not_sampled"], ["DT14", "DT15", "DT16", "DT17"])
        part = r["samples"][0]["elements"][0]["sample_operands"]
        self.assertIsNone(part["destination"])
        self.assertEqual(part["source"], dict(DT10=-1, DT11=-1, DT12=4, DT13=0))
        full = await create_server(self.m.target).call_tool(
            "monitor_mewtocol_ladder", dict(watch=w, include_operands=True)
        )
        self.assertIn("sample_operands", full[1]["samples"][0]["elements"][0])

    def test_sampling_transitions_are_not_scan_edges(self):
        w = mapping(["X0", dict(edge="DF")])
        trace = dict(samples=[dict(values=dict(X0=x, Y0=False)) for x in [False, True, True, False]])
        with patch.object(self.m, "trend", return_value=trace):
            samples = ladder(self.m, w, 4)["samples"]
        self.assertEqual(
            [s["elements"][0]["sample_transition"] for s in samples],
            [None, "rising", "stable", "falling"],
        )
        self.assertTrue(all(s["cells"][-1]["sample_condition"] is None for s in samples))

    def test_invalid_before_io(self):
        with patch.object(self.m, "_exchange", side_effect=AssertionError):
            for change in [
                dict(bits=64),
                dict(operands=["SD10", "K1"]),
                dict(operator="!="),
                dict(operands=["DT65535", "K1"], bits=32),
                dict(logic="F35"),
            ]:
                w = mapping([compare()])
                w["logic"][0].update(change)
                del w["mapping_sha256"]
                w["mapping_sha256"] = hash_json(w)
                with self.assertRaises(ValueError):
                    ladder(self.m, w)
