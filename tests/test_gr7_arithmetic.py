"""Program traces use signed DT words, including overlapping and wide destinations."""

import random
import unittest
from copy import deepcopy

from fpwin_mcp.fpx_batch import apply_edits
from fpwin_mcp.fpx_program import inspect_body
from fpwin_mcp.fpx_project import _prepare
from fpwin_mcp.fpx_trace import requirements, trace_project
from tests.test_gr7_scans import data


def words(base, n, size=2):
    buf = n.to_bytes(size * 2, "little", signed=True)
    return {
        f"DT{base + i}": int.from_bytes(buf[2 * i : 2 * i + 2], "little", signed=True)
        for i in range(size)
    }


def project(*networks):
    return _prepare(dict(programs=[dict(name="Main", networks=list(networks))]))[1]


def run(p, initial, **kwargs):
    return trace_project(p, {"X0": True}, dt_values=initial, **kwargs)


class ArithmeticTests(unittest.TestCase):
    def test_index_register_runtime_and_edit(self):
        for index in (0, 1, 2, 3, 5, 6, 7, 8):
            name = f"I{index}"
            ref = f"{name}DT100"
            cmp = dict(compare="=", bits=16, left=ref, right="K5")
            p = project(
                data("F0", "DT0", name),
                data("F25", "DT1", name),
                data("F0", "K5", ref),
                dict(stages=[cmp], outputs=[dict(coil="R1")]),
                data("F0", name, "DT3"),
            )
            self.assertEqual(requirements(p)["indexed_addresses"], [ref])
            self.assertEqual(
                run(p, dict(DT0=1, DT1=2))["final_dt"],
                {"DT0": 1, "DT1": 2, name: -1, "DT99": 5, "DT3": -1},
            )
            result = run(p, dict(DT0=4, DT1=2), points=["R1", "DT102", name])
            self.assertEqual(result["items"][0]["values"], {"R1": True, "DT102": 5, name: 2})
            edits = [
                dict(operation="operand", name="#1", number=3, offset=1, index=2, operand=f"{name}DT102")
            ]
            changed, _ = apply_edits(p, edits)
            other = run(changed, dict(DT0=1, DT1=2, DT99=0))
            self.assertEqual(other["final_dt"]["DT101"], 5)
            self.assertFalse(other["final_bits"]["R1"])
        for n, values in [
            ("IEDT100", dict(IE=0)),
            ("I0DT0", dict(I0=-1)),
            ("I1DT65535", dict(I1=1)),
            ("I0DT0", {}),
        ]:
            with self.assertRaises(ValueError):
                run(project(data("F0", "K1", n)), values)

    def test_wr_aliases_bits_and_double_word(self):
        p = project(
            data("F11", "K-1", "WR1", "WR3"),
            dict(stages=["X0"], outputs=[dict(coil="R10", mode="RST")]),
            data("F1", "K65537", "WR2"),
            dict(
                stages=[dict(compare="=", bits=32, left="WR2", right="K65537")],
                outputs=[dict(coil="R0")],
            ),
        )
        result = run(p, {}, points=["R0", "R10", "R1F", "R20", "WR1", "WR2", "WR3"])
        row = result["items"][0]
        self.assertEqual(
            row["values"], dict(R0=True, R10=False, R1F=True, R20=True, WR1=-2, WR2=1, WR3=1)
        )
        self.assertEqual(row["writes"], dict(R0=1, R10=2, R1F=1, R20=2, WR1=2, WR2=2, WR3=2))
        self.assertNotIn("WR1", result["final_dt"])
        self.assertTrue(result["final_bits"]["R30"])
        self.assertRaises(ValueError, trace_project, p, dict(X0=False, R11=True), dt_values=dict(WR1=0))
        self.assertRaises(ValueError, run, project(data("F1", "K0", "WR254")), {"WR256": 0})
        self.assertEqual(
            trace_project(
                project(data("F0", "K1", "WR0")),
                dict(X0=False),
                dt_values=dict(WR0=-1),
                points=["WR0", "RF"],
            )["items"][0]["values"],
            {"WR0": -1, "RF": True},
        )

    def test_integer_to_real_constant(self):
        p = project(data("F326", "K500", "DT2"))
        self.assertEqual(p.select("#1", 1).words.hex(), "b800f8fffb88faf4fc01fa00fc00fa02fb00")
        self.assertEqual(run(p, {})["items"][-1]["real_result"], 500.0)

    def test_fill_then_multiply_and_divide_single_body(self):
        nets = [
            data("F11", "K3", "DT2", "DT5"),
            data("F30", "DT3", "K11", "DT10"),
            data("F31", "DT10", "K65536", "DT14"),
            data("F33", "DT14", "K5", "DT20"),
            data("F39", "DT20", "K3", "DT22"),
        ]
        result = inspect_body(
            networks=nets, view="trace", bit_values={"X0": True}, dt_values={}, include_bytes=True
        )
        expected = (
            {f"DT{i}": 3 for i in range(2, 6)}
            | words(10, 33)
            | words(14, 2162688, 4)
            | words(20, 432537)
            | words(22, 1297611)
        )
        self.assertEqual(result["final_dt"], expected)
        self.assertEqual(next(e["remainder"] for e in result["items"] if e["mnemonic"] == "F33"), 3)
        restored = inspect_body(body=result["body"], view="trace", bit_values={"X0": True}, dt_values={})
        self.assertEqual(restored["items"], result["items"])
        self.assertEqual(restored["final_dt"], expected)

    def test_negative_values_and_signed_64bit_products(self):
        p = project(data("F31", "DT0", "DT2", "DT2"))
        rng = random.Random(775)
        cases = [(-2147483648, -2147483648), (-2147483648, 2147483647), (65536, -7), (-1, 0)]
        cases.extend(
            (rng.randrange(-(1 << 31), 1 << 31), rng.randrange(-(1 << 31), 1 << 31)) for _ in range(40)
        )
        for x, y in cases:
            with self.subTest(x=x, y=y):
                origin = words(0, x) | words(2, y)
                result = run(p, origin)
                self.assertEqual(result["final_dt"], words(0, x) | words(2, x * y, 4))
                self.assertEqual(result["items"][-1]["after_decimal"], str(x * y))
                self.assertEqual(result["items"][-1]["bits"], 64)
                self.assertEqual(origin, words(0, x) | words(2, y))

    def test_truncate_quotient_toward_zero_and_remainder(self):
        p = project(data("F33", "DT0", "DT2", "DT0"))
        for x, y, q, r in [
            (-8, 3, -2, -2),
            (8, -3, -2, 2),
            (-8, -3, 2, -2),
            (8, 3, 2, 2),
            (1, -2, 0, 1),
        ]:
            result = run(p, words(0, x) | words(2, y))
            self.assertEqual(result["final_dt"], words(0, q) | words(2, y))
            self.assertEqual(result["items"][-1]["remainder"], r)

    def test_fill_is_inclusive_and_all_writes_count_towards_overlap(self):
        p = project(
            data("F11", "K7", "DT10", "DT15"),
            data("F30", "DT10", "K2", "DT11"),
            data("F31", "DT11", "K65536", "DT12"),
        )
        required = requirements(p)
        self.assertEqual(required["multiple_writers"], 5)
        self.assertEqual(required["inputs_by_kind"]["dt_values"], 6)
        self.assertEqual(
            {r["address"]: r["writes"] for r in required["items"] if r["kind"] == "dt_values"},
            {"DT10": 1, "DT11": 2, "DT12": 3, "DT13": 2, "DT14": 2, "DT15": 2},
        )
        report = run(
            p, {}, points=["DT10", "DT11", "DT12", "DT13", "DT14", "DT15"], scans=[{}, {"X0": False}, {}]
        )
        a, b, c = report["items"]
        self.assertEqual(list(a["writes"].values()), [1, 2, 3, 2, 2, 2])
        self.assertEqual(
            a["values"], {"DT10": 7, "DT11": 14, "DT12": 0, "DT13": 14, "DT14": 0, "DT15": 0}
        )
        self.assertEqual(c["values"], a["values"])
        self.assertEqual(c["changed"], [])
        self.assertTrue(all(v == 0 for v in b["writes"].values()))

    def test_reject_undefined_words_division_error_and_overflow(self):
        for net, dt in [
            (data("F11", "K1", "DT256", "DT0"), {}),
            (data("F11", "K2", "WR1", "WR256"), {}),
            (data("F31", "DT0", "K1", "DT65533"), words(0, 1)),
            (data("F30", "DT0", "K3", "DT65535"), words(0, 1)),
            (data("F31", "DT65535", "K1", "DT2"), {"DT65535": 1}),
            (data("F39", "DT0", "K2", "DT2"), words(0, 2147483647)),
            (data("F33", "DT0", "DT2", "DT4"), words(0, 1) | words(2, 0)),
            (data("F33", "DT0", "DT2", "DT4"), words(0, -2147483648) | words(2, -1)),
        ]:
            with self.subTest(net=net):
                initial = deepcopy(dt)
                with self.assertRaises(ValueError):
                    run(project(net), dt)
                self.assertEqual(initial, dt)

    def test_dormant_and_zero_divisor(self):
        p = project(data("F11", "K1", "DT0", "DT2"), data("F33", "DT0", "DT2", "DT6"))
        held = words(0, 7) | words(2, 0) | words(6, 99)
        out = trace_project(p, {"X0": False}, dt_values=held)
        self.assertEqual(out["final_dt"], held)
        with self.assertRaisesRegex(ValueError, "保持值"):
            trace_project(p, {"X0": False}, dt_values={"DT0": 1, "DT2": 2})

    def test_large_fill_budget(self):
        fill = data("F11", "K1", "DT0", "DT255")
        p = project(fill, fill, fill)
        with self.assertRaisesRegex(ValueError, "131072"):
            run(p, {}, scans=[{}] * 256)
