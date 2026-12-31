"""Offline timing, serial and segmented data-recovery regressions. No device access."""

import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fpwin_mcp import dt_snapshot, mewtocol
from fpwin_mcp.fpx_project import _prepare
from fpwin_mcp.fpx_trace import trace_project
from fpwin_mcp.gr7_timing import analyze
from tests.test_dev3_motion import state
from tests.test_gr7_inline_timers import timer
from tests.test_gr7_v025 import op, spec


class Timing(unittest.TestCase):
    def test_timing_and_start_can_be_separated(self):
        sample = _prepare(spec(dict(stages=["X0"], outputs=[timer(1, "K0", "TMX")])))[1]
        params = dict(bit_values={"X0": False}, scans=[{}] * 4, elapsed_ms=[1] * 4)
        profiles = dict(early=dict(zero_timer_mode="immediate"), late=dict(zero_timer_mode="next_scan"))
        data = [{}, {"T1": False}, {"T1": True}, {}]
        saved = deepcopy((params, profiles, data))
        r = analyze(
            sample,
            ["T1"],
            params,
            pulse="X0",
            starts=[1, 2],
            width=2,
            timing_profiles=profiles,
            observed=data,
        )
        self.assertEqual(len(r["cases"]), 4)
        self.assertEqual(r["matching_cases"], [dict(profile="late", start=2)])
        self.assertEqual(r["profile_sensitive_points"], ["T1"])
        self.assertEqual(r["pulse_sensitive_points"], ["T1"])
        self.assertEqual(
            r["cases"][0]["first_mismatch"], dict(cycle=2, point="T1", observed=False, predicted=True)
        )
        self.assertEqual(saved, (params, profiles, data))
        self.assertFalse(r["hardware_access"] or r["live_verified"])
        for change in (
            dict(observed=[{}] * 4),
            dict(observed=[{"T1": 0}] * 4),
            dict(observed=[{"bad": True}] * 4),
            dict(observed=[{"T1": True}]),
            dict(timing_profiles={"bad": {"bit_values": {}}}),
            dict(timing_profiles={"bad": {"elapsed_ms": [1]}}),
            dict(timing_profiles={}),
            dict(
                pulse="X0", starts=[1, 2], timing_profiles={str(i): profiles["early"] for i in range(9)}
            ),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                analyze(sample, ["T1"], params, **(dict(timing_profiles=profiles) | change))

    def test_position_vs_elapsed_time_and_sparse_observations(self):
        native = _prepare(spec(op("F381", "H0", "K0")))[1]
        params = dict(scans=[{}, {}, {}], bit_values={"X0": True}, position_state=state())
        profiles = {"A": {"elapsed_ms": [0, 50, 50]}, "B": {"elapsed_ms": [0, 10, 10]}}
        r = analyze(
            native, ["PM0.1.2"], params, timing_profiles=profiles, observed=[{}, {"PM0.1.2": 287}, {}]
        )
        self.assertEqual(r["matching_cases"], [dict(profile="A", start=None)])
        self.assertEqual(r["pulse_sensitive_points"], [])
        self.assertEqual(r["profile_sensitive_points"], ["PM0.1.2"])
        self.assertEqual(r["cases"][0]["duration_ms"], 100)
        self.assertEqual(r["cases"][1]["first_difference"], {"PM0.1.2": 2})
        self.assertEqual(
            [[(t["at_ms"], t["values"]["PM0.1.2"]) for t in c["transitions"]] for c in r["cases"]],
            [[(0, 0), (50, 287), (100, 1050)], [(0, 0), (10, 19), (20, 58)]],
        )
        self.assertIn("trapezoid", r["cases"][0]["position_note"])
        self.assertEqual(
            analyze(
                native,
                ["PM0.1.2"],
                params,
                timing_profiles=profiles,
                observed=[{}, {}, {"PM0.1.2": 999}],
            )["matching_cases"],
            [],
        )

    def test_conflicting_protocol_warnings_are_per_active_port(self):
        settings = {"COM1": dict(protocol="general_purpose", rx_start=100, rx_words=3)}
        n = _prepare(spec(serial_ports=settings))[1]
        data = dict(
            bit_values={"X0": False},
            dt_values={},
            offline_model="fp_xh",
            serial_inputs=[{"1": {"rx_hex": "1234"}, "2": {"rx_hex": "5678"}}],
        )
        r = analyze(n, ["DT101", "DT2049"], data)["cases"][0]
        self.assertEqual(r["final"], {"DT101": 0x3412, "DT2049": 0x7856})
        self.assertEqual([w["port"] for w in r["serial_warnings"]], ["COM2"])
        self.assertEqual(r["serial_warnings"][0]["configured"], "MEWTOCOL-COM")
        settings["COM1"]["rx_start"] = 2048
        overlap = _prepare(spec(serial_ports=settings))[1]
        with self.assertRaisesRegex(ValueError, "同扫接收"):
            trace_project(overlap, points=["DT2049"], **data)

    def test_large_dt_recovery_in_isolated_simulation(self):
        with (
            TemporaryDirectory() as temp,
            patch("serial.Serial", side_effect=AssertionError),
            patch("socket.create_connection", side_effect=AssertionError),
        ):
            m = mewtocol.Monitor(
                mewtocol.parse_target(
                    [
                        "--simulate",
                        "--cpu",
                        "--read-dt",
                        "0:32764",
                        "--backup-dir",
                        str(Path(temp).resolve()),
                    ]
                )
            )
            self.assertTrue(m.has_simulator)
            m.peer.words = {i: (i * 257 + 7) % 65536 for i in range(32765)}
            old = m.peer.words.copy()
            key = dt_snapshot.capture(m, 0, 32765)["backup_id"]
            r = dt_snapshot.rehearse(m, key)
            self.assertEqual((r["start"], r["count"], r["simulated_chunks"]), (0, 32765, 4096))
            self.assertTrue(r["simulation_verified"])
            self.assertFalse(r["hardware_access"] or r["hardware_restore_verified"])
            self.assertEqual(old, m.peer.words)
            self.assertTrue(dt_snapshot.compare(m, key)["match"])
