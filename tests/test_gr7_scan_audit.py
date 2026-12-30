"""Offline consistency checks must report assumptions and catch broken continuation."""

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from examples.verify_gr7_motion import lab
from examples.verify_gr7_scans import main, verify
from fpwin_mcp.fpx_project import _prepare
from fpwin_mcp.gr7_simulator import next_image


class ScanAudit(unittest.TestCase):
    def setUp(self):
        self.native = _prepare(lab())[1]

    def test_blocked_default_and_explicit_model(self):
        strict = verify(self.native)
        self.assertEqual((strict["status"], strict["blockers"]), ("blocked", 1))
        self.assertNotIn("cycles", strict)
        result = verify(self.native, cycles=13, step_ms=5, policy="immediate", linear=True)
        self.assertEqual(result["status"], "consistent")
        self.assertEqual(result["batch_sizes"], [13, 6])
        self.assertEqual(result["duration_ms"], 65)
        self.assertEqual(result["strict_blockers"], 1)
        self.assertFalse(result["live_verified"] or result["hardware_access"])
        self.assertTrue(result["equal_final_state"]["position_state"])

    def test_different_final_memory_is_detected(self):
        def broken(result, previous):
            data = next_image(result, previous)
            if result["cycles"] == 1:
                data["bit_values"]["R100"] = True
            return data

        with patch("examples.verify_gr7_scans.next_image", side_effect=broken):
            out = verify(self.native, cycles=5, policy="immediate")
        self.assertEqual(out["status"], "different")
        self.assertFalse(out["equal_final_state"]["bit_values"])
        self.assertNotIn("R100", json.dumps(out))

    def test_reject_invalid_options(self):
        for kw in (dict(cycles=1), dict(cycles=257), dict(step_ms=0), dict(policy="instant")):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                verify(self.native, **kw)

    def test_missing_file_is_not_a_pass_and_does_not_disclose_path(self):
        data = io.StringIO()
        with (
            patch("sys.argv", ["audit", "missing-confidential-name.fpx", "--synthetic-zero"]),
            redirect_stdout(data),
        ):
            self.assertEqual(main(), 2)
        self.assertEqual(json.loads(data.getvalue())["status"], "unverified")
        self.assertNotIn("confidential", data.getvalue())
