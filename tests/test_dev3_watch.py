import unittest
from unittest.mock import patch

from fpwin_mcp.ladder_watch import ladder, network_tables
from fpwin_mcp.mewtocol import Monitor, parse_target
from tests.test_gr7_inline_timers import native
from tests.test_mixed_watch import compare, mapping


class Networks(unittest.TestCase):
    def test_interval_edges_with_history_and_trigger(self):
        for stages, expected in [
            (["X0", dict(edge="DF")], [None, True, False, False]),
            (["X0", dict(edge="DF/")], [None, False, False, True]),
        ]:
            w = mapping(stages, [dict(coil="R0")])
            rows = [dict(values=dict(X0=x, R0=False)) for x in [False, True, True, False]]

            def replay(*args, condition, rows=rows, expected=expected, **kwargs):
                self.assertEqual(
                    [condition(row["values"], {}) for row in rows], [x is True for x in expected]
                )
                return dict(samples=rows, trigger={})

            with patch.object(self.m, "trend", side_effect=replay):
                result = ladder(
                    self.m, w, 4, stop_at=dict(row=1, column=10, field="interval_condition", equals=True)
                )
                outputs = [x["cells"][-1] for x in result["samples"]]
                self.assertEqual([x["interval_condition"] for x in outputs], expected)
                self.assertTrue(all(x["sample_condition"] is None for x in outputs))

    def setUp(self):
        self.n = native(
            dict(stages=["X0"], outputs=[dict(coil="R0")]),
            {},
            dict(stages=["/X0"], outputs=[dict(coil="R1")]),
        )
        self.m = Monitor(parse_target("--simulate --watch --contacts X0 R0 R1".split()))
        self.items = [dict(name="Synth", number=i) for i in range(1, 4)]
        self.data = network_tables(self.n, "1" * 64, self.items)
        self.watch = self.data["watch"]

    def test_shared_points_and_distinct_conditions(self):
        self.assertEqual([x["table"] for x in self.data["network_index"]], [1, None, 2])
        stop = dict(table=2, row=1, column=10, field="sample_condition", equals=True)
        with patch.object(self.m, "_exchange", wraps=self.m._exchange) as exchange:
            trace = ladder(self.m, self.watch, stop_at=stop)
            self.assertEqual(exchange.call_count, 1)
        self.assertEqual(trace["distinct_points"], 3)
        self.assertTrue(trace["trigger"]["matched"])
        self.assertFalse(ladder(self.m, self.watch, stop_at=stop | dict(table=1))["trigger"]["matched"])
        cells = trace["samples"][0]["networks"]
        self.assertEqual([x["cells"][-1]["sample_condition"] for x in cells], [False, True])

    def test_different_projects_duplicate_pb_and_invalid_triggers(self):
        other = network_tables(self.n, "2" * 64, self.items)["watch"]["networks"][1]
        t = self.watch["networks"][0]
        with patch.object(self.m, "_exchange", side_effect=AssertionError):
            for maps in [[], [t, t], [t, other], [t] * 17]:
                self.assertRaises(ValueError, ladder, self.m, dict(networks=maps))
            self.assertRaises(
                ValueError, network_tables, self.n, "1" * 64, [self.items[0], dict(name="#1", number=1)]
            )
            for table in [0, 3, True]:
                self.assertRaises(
                    ValueError,
                    ladder,
                    self.m,
                    self.watch,
                    stop_at=dict(table=table, row=1, column=10, field="value", equals=False),
                )

    def test_index_drift_shared_by_every_view(self):
        n = native(*(dict(stages=[compare("I0DT12")], outputs=[dict(coil=x)]) for x in ["R0", "R1"]))
        m = Monitor(
            parse_target("--simulate --watch --contacts R0 R1 --read-dt 10:14 --read-aux I0".split())
        )
        table = network_tables(n, "3" * 64, self.items[:2])["watch"]
        with patch.object(m, "_aux", side_effect=[65535, 0]) as aux:
            row = ladder(m, table, include_operands=True)["samples"][0]
            self.assertEqual(aux.call_count, 2)
        self.assertEqual(row["indexed_reads"]["I0DT12"]["status"], "index_changed")
        self.assertEqual([x["cells"][0]["sample_condition"] for x in row["networks"]], [None, None])
