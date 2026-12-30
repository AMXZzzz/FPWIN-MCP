import unittest
from unittest.mock import patch

from examples.verify_v023 import run
from fpwin_mcp.fpx_data import DT_STEPS, WIDE
from fpwin_mcp.fpx_defaults import MODELS
from fpwin_mcp.fpx_instructions import FUNCTIONS, decode, matches
from fpwin_mcp.fpx_parallel import recover
from fpwin_mcp.fpx_project import _prepare
from fpwin_mcp.fpx_trace import requirements, trace_project
from fpwin_mcp.fpx_words import signed
from tests.test_runtime_dev3 import calculate


def network(code, *args):
    return dict(stages=["X0"], outputs=[dict(function=f"F{code}", operands=list(args))])


def packed(value, index=0, n=1):
    value = int(str(value), 16)
    return {f"DT{index + i}": signed(value >> (16 * i), 16) for i in range(n)}


class DataTests(unittest.TestCase):
    def test_temporary_files_no_vendor(self):
        with patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError):
            result = run()
        self.assertFalse(result["hardware_access"] or result["ide_started"])
        self.assertEqual({m["model"] for m in result["models"]}, set(MODELS))
        for m in result["models"]:
            self.assertTrue(m["verified"] and m["edited"] and m["byte_restore"])
            self.assertEqual(m["networks"], 21)

    def test_bcd_vectors(self):
        for codes, left, right, expected in [
            ((40, 41, 42, 43), 98, 13, 111),
            ((45, 46, 47, 48), 100, 1, 99),
            ((50, 51), 9999, 9999, 99980001),
            ((52, 53), 901, 9, 100),
            ((55, 56), 999, 0, 1000),
            ((57, 58), 100, 0, 99),
        ]:
            for code in codes:
                with self.subTest(code=code):
                    count = FUNCTIONS[code][1]
                    size = 2 if code in WIDE else 1
                    a = ["DT0", "DT2", "DT4"][-count:]
                    dt = packed(left, 4 if count < 3 else 0, size) | packed(right, 2, size)
                    result = calculate(code, *a, dt=dt)
                    self.assertEqual(result["bcd_result"], str(expected))
                    self.assertEqual(result["after"], signed(int(str(expected), 16), result["bits"]))
                    if code in (52, 53):
                        self.assertEqual(result["remainder_decimal"], 1)

    def test_doubleword_product(self):
        dt = packed(99999999, 0, 2) | packed(99999999, 2, 2)
        r = calculate(51, "DT0", "DT2", "DT4", dt=dt)
        self.assertEqual(r["bcd_result"], "9999999800000001")
        self.assertEqual(r["destinations"], ["DT4", "DT5", "DT6", "DT7"])
        self.assertEqual(r["after_decimal"], str(0x9999999800000001 - 2**64))

    def test_invalid_bcd(self):
        for code, args, dt in [
            (55, ["DT0"], packed(9999)),
            (57, ["DT0"], packed(0)),
            (46, ["DT0", "DT2"], packed(91, 0, 2) | packed(90, 2, 2)),
            (52, ["DT0", "DT1", "DT2"], dict(DT0=1, DT1=0)),
            (42, ["DT0", "DT1", "DT2"], dict(DT0=-1, DT1=2)),
            (51, ["DT0", "DT2", "DT65533"], {}),
            (41, ["DT65535", "DT2"], {}),
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, "BCD"):
                calculate(code, *args, dt=dt)

    def test_block_ops(self):
        dt = {f"DT{i}": i - 3 for i in range(6)}
        for code, args, expected in [
            (10, ["DT0", "DT2", "DT3"], [-3, -2, -1]),
            (15, ["DT0", "DT3"], [0, -3]),
            (16, ["DT0", "DT3"], [0, 1, -3, -2]),
            (18, ["DT0", "DT2", "DT3"], [0, 1, 2, -3, -2, -1]),
        ]:
            with self.subTest(code=code):
                self.assertEqual(calculate(code, *args, dt=dt)["after"], expected)
        copy = calculate(10, "DT0", "DT0", "DT5", dt={"DT0": 123})
        self.assertEqual(copy["after"], [123])
        self.assertEqual(copy["before"], [None])

    def test_block_limits(self):
        for code, args in [
            (10, ["DT0", "DT2", "DT1"]),
            (18, ["DT4", "DT1", "DT7"]),
            (16, ["DT0", "DT65535"]),
            (15, ["DT3", "DT3"]),
            (18, ["DT0", "DT2", "DT65534"]),
            (10, ["DT0", "DT256", "DT800"]),
            (10, ["K0", "DT2", "DT3"]),
            (15, ["DT0", "DT1"]),
        ]:
            with self.subTest(code=code), self.assertRaises(ValueError):
                calculate(code, *args, dt={"DT0": 2})

    def test_all_profiles(self):
        nets = []
        for code in DT_STEPS:
            args = ["DT0", "DT4", "DT10"][-FUNCTIONS[code][1] :]
            nets.append(network(code, *args))
        with patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError):
            for model in MODELS:
                spec = dict(model=model, programs=[dict(name="Main", networks=nets)])
                native = _prepare(spec)[1]
                for (code, length), net, original in zip(
                    DT_STEPS.items(), native.networks[0], nets, strict=True
                ):
                    with self.subTest(model=model, code=code):
                        ops = decode(net)
                        self.assertTrue(matches(net, ops))
                        self.assertEqual(net.count, length + 1)
                        self.assertEqual(ops[-1]["mnemonic"], f"F{code}")
                        self.assertEqual(
                            recover(net)["outputs"][0]["operands"], original["outputs"][0]["operands"]
                        )
                dt = {f"DT{i}": i for i in range(16)}
                r = trace_project(native, dict(X0=False), dt_values=dt)
                self.assertEqual(r["final_dt"], dt)

    def test_block_flow(self):
        nets = [network(10, "DT0", "DT1", "DT2"), network(16, "DT2", "DT4"), network(55, "DT4")]
        native = _prepare(dict(programs=[dict(name="Main", networks=nets)]))[1]
        req = {r["address"]: r for r in requirements(native)["items"]}
        self.assertEqual([req["DT4"][k] for k in ("reads", "writes")], [2, 2])
        r = trace_project(native, dict(X0=True), dt_values=dict(DT0=9, DT1=7, DT4=5, DT5=2))
        self.assertEqual([r["final_dt"][f"DT{i}"] for i in range(2, 6)], [5, 2, 16, 7])
