"""Cross-check PMX allocation, configuration history and Ethernet fields on synthetic files."""

import unittest

from fpwin_mcp.pmx import channels_plan
from fpwin_mcp.project import Project
from tests.test_native_edit import DEMO


class HardwareCopyTests(unittest.TestCase):
    def setUp(self):
        self.p = Project((DEMO / "Mixed.pro").read_bytes())

    def test_channel_mask_and_allocation(self):
        r, p = channels_plan(self.p, {}, {"1": True, "4": True})
        self.assertEqual(r["after_mask"], 18)
        self.assertEqual(p.config.pmx.mask, 18)
        self.assertEqual(p.config.rows[455].value, "#1")
        self.assertEqual(p.config.rows[617].value, "#1")
        self.assertEqual(p.config.pmx.raw[16:], self.p.config.pmx.raw[16:])
        self.assertEqual(p.sources, self.p.sources)
        _, q = channels_plan(p, {}, {"1": False, "4": False})
        self.assertEqual(q.config.stamp, self.p.config.stamp)
        for bad in ({"6": True}, {"0": 1}, {"1": False}):
            with self.assertRaises(ValueError):
                channels_plan(self.p, {}, bad)

    def test_pmx_record_growth_and_sntp(self):
        _, p = channels_plan(self.p, {}, {"0": True})
        edits = {f"pmx:CH0.table{j}.movement": j * 9973 for j in range(1, 21)}
        edits.update(
            {
                "pmx:CH0.axis.home_method": 0,
                "pmx:CH0.axis.home_direction": 1,
                "pmx:CH0.axis.counter_clear_ms": 5,
                "pmx:CH0.axis.emergency_decel_ms": 120,
                "pmx:CH0.axis.limit_decel_ms": 110,
                "pmx:CH0.table1.position_mode": 1,
                "pmx:CH0.table1.control_pattern": 1,
                "system:572": "192.168.1.11",
                "system:543": "#1",
                "system:544": "08:35",
                "system:549": "28",
            }
        )
        b = p.render({}, settings=edits)
        p.verify(b, {}, settings=edits)
        q = Project(b)
        self.assertEqual(q.config.pmx.values(0, 20)["movement"], 199460)
        self.assertEqual(q.config.pmx.table(0, 1)["pattern"], "P")
        self.assertEqual(q.config.ethernet()["settings"]["daily_time"]["value"], "08:35")
        self.assertGreater(q.config.pmx.used, p.config.pmx.capacity)
        for k, v in (
            ("system:544", "25:60"),
            ("system:549", "31"),
            ("system:572", "127.0.0.999"),
            ("system:542", "#1"),
            ("pmx:CH0.axis.home_method", 3),
            ("pmx:CH0.axis.home_method", 4),
        ):
            with self.assertRaises(ValueError):
                p.render({}, settings={k: v})
