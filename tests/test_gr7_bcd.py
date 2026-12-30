import struct
import unittest
from unittest.mock import patch

from fpwin_mcp.fpx_defaults import MODELS
from fpwin_mcp.fpx_instructions import decode, matches
from fpwin_mcp.fpx_parallel import recover
from fpwin_mcp.fpx_project import _prepare
from fpwin_mcp.fpx_trace import trace_project
from tests.test_runtime_dev3 import calculate


def pair(value):
    a, b = struct.unpack("<hh", struct.pack("<I", value))
    return {"DT0": a, "DT1": b}


def network(code, src, dst):
    return dict(stages=["X0"], outputs=[dict(function=f"F{code}", operands=[src, dst])])


class TestBCD(unittest.TestCase):
    def test_valid_limits(self):
        self.assertEqual(calculate(80, "DT0", "DT2", dt=pair(9999))["after"], 0x9999 - 65536)
        self.assertEqual(calculate(81, "DT0", "DT2", dt=pair(0x9999))["after"], 9999)
        self.assertEqual(calculate(82, "DT0", "DT2", dt=pair(99999999))["after"], 0x99999999 - 2**32)
        self.assertEqual(calculate(83, "DT0", "DT2", dt=pair(0x99999999))["after"], 99999999)

    def test_invalid(self):
        for number, value in [(80, 10000), (80, 65535), (81, 0x1A), (82, 100000000), (83, 0xF0000000)]:
            with self.subTest(number=number, value=value), self.assertRaisesRegex(ValueError, "BCD"):
                calculate(number, "DT0", "DT2", dt=pair(value))
        for number, source, dest in [(80, "K1", "DT0"), (82, "DT65535", "DT0"), (83, "DT0", "DT65535")]:
            with self.assertRaises(ValueError):
                calculate(number, source, dest, dt=pair(0))

    def test_all_models(self):
        nets = [
            network(n, "DT" + str(src), "DT" + str(dst))
            for n, src, dst in [(80, 0, 2), (81, 2, 3), (82, 4, 6), (83, 6, 8)]
        ]
        with patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError):
            for model in MODELS:
                with self.subTest(model=model):
                    _, native, _ = _prepare(
                        dict(model=model, programs=[dict(name="Main", networks=nets)])
                    )
                    for index, g in enumerate(native.networks[0]):
                        ops = decode(g)
                        self.assertEqual(ops[-1]["mnemonic"], f"F{80 + index}")
                        self.assertTrue(matches(g, ops))
                        self.assertEqual(
                            recover(g)["outputs"][0]["operands"], nets[index]["outputs"][0]["operands"]
                        )
                        self.assertEqual(g.count, 6 if index < 2 else 8)
                    result = trace_project(
                        native, dict(X0=True), dt_values=dict(DT0=7070, DT4=42, DT5=11)
                    )
                    final = result["final_dt"]
                    self.assertEqual([final[k] for k in ("DT3", "DT8", "DT9")], [7070, 42, 11])
