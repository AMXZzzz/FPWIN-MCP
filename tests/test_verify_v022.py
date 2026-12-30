import asyncio
import unittest

from examples.verify_v022 import run
from fpwin_mcp import __version__


class StdioExercise(unittest.TestCase):
    def test_offline_services(self):
        r = asyncio.run(run())
        self.assertEqual(r["version"], __version__)
        self.assertEqual(r["services"], 3)
        self.assertFalse(r["hardware_access"])
        self.assertTrue(r["download_verified"] and r["restore_verified"])
        self.assertEqual(r["final_mode"], "PROG")
        self.assertIs(r["sampled_coil"], False)
        self.assertIs(r["local_condition"], True)
