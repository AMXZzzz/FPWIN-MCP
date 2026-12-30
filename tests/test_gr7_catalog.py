"""Positive vectors and rejection cases independent of the builder's format table."""

import math
import struct
import unittest
from dataclasses import replace
from unittest.mock import patch

from examples.verify_v023 import catalog_networks, run
from fpwin_mcp.fpx_catalog import FORMATS, decimal_value, inventory, literal_token
from fpwin_mcp.fpx_instructions import decode, instruction_page, matches, set_operand
from fpwin_mcp.fpx_layout import compile_layout, describe_layout
from fpwin_mcp.fpx_parallel import recover
from fpwin_mcp.fpx_trace import requirements, trace_project
from fpwin_mcp.fpx_words import signed
from tests.test_gr7_data23 import network
from tests.test_gr7_inline_timers import native
from tests.test_gr7_native import fields
from tests.test_gr7_native import network as raw_net
from tests.test_runtime_dev3 import calculate


def real(value, start=0):
    lo, hi = struct.unpack("<hh", struct.pack("<f", value))
    return {f"DT{start}": lo, f"DT{start + 1}": hi}


class Catalog(unittest.TestCase):
    def test_files(self):
        with patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError):
            out = run(catalog=True)
        self.assertEqual(len(out["models"]), 6)
        for row in out["models"]:
            self.assertEqual((row["networks"], row["steps"], row["scan_events"]), (55, 492, 110))

    def test_inventory_and_order(self):
        status = inventory("all")
        forms = {r["function"]: r for r in status["items"]}
        self.assertEqual(len(forms), status["known"])
        self.assertEqual(status["structural_only"], [])
        self.assertEqual(forms["F97"]["operands"], ["DT32"] * 3)
        self.assertEqual(forms["F103"]["operands"], ["DT32", "K/H16"])
        self.assertEqual(forms["F108"]["operands"], ["DT16", "DT16", "K/H16"])
        self.assertTrue(all(forms[f"F{n}"]["offline_model"] for n in FORMATS))

    def test_edit_each(self):
        definitions = catalog_networks()
        project = native(*definitions)
        seen = set()
        for i, net in enumerate(project.networks[0], 1):
            op = decode(net)[-1]
            m = op["mnemonic"]
            with self.subTest(m=m):
                self.assertTrue(matches(net, decode(net)))
                self.assertIsNotNone(recover(net))
                self.assertEqual(compile_layout(describe_layout(net))[:2], (net.words, net.image[12:]))
                args = op["operands"]
                index = next(j + 1 for j, t in enumerate(args) if t.startswith("DT"))
                target = "DT2" if m in {"F108", "F109", "F110", "F111", "F112", "F113"} else "DT26"
                _, changed, _ = set_operand(project, "Synth", i, 1, index, target)
                self.assertEqual(decode(changed.networks[0][i - 1])[-1]["operands"][index - 1], target)
                self.assertNotEqual(decode(net)[-1]["operands"][index - 1], target)
                seen.add(int(m[1:]))
                corrupt = replace(net, words=net.words[:-1] + bytes([net.words[-1] ^ 1]))
                self.assertFalse(matches(corrupt, decode(corrupt)))
        self.assertEqual(seen, set(FORMATS))

    def test_noncanonical_and_search_variants_read_only(self):
        for code, arity in [
            (89, 2),
            (97, 3),
            (97, 4),
            *((code, len(sig)) for code, (_, sig) in FORMATS.items()),
        ]:
            prefix = [0xF800 + code] if code < 200 else [0xF8FF, 0xFA42 + code]
            values = prefix + [0xFA02, 0xFB01] * arity + [0xFD00] * 13
            grid = fields(9, [(code, 32, 31, 0)] + [(258, 32, 21, 0)] * arity, len(values))
            n = raw_net(struct.pack(f">{len(values)}H", *values), grid)
            with self.subTest(code=code, arity=arity):
                self.assertEqual(decode(n)[0]["source"], "structural")
                self.assertFalse(matches(n, decode(n)))
                self.assertIsNone(recover(n))
                self.assertEqual(compile_layout(describe_layout(n))[:2], (n.words, grid))

    def test_exact_prefix_and_padding(self):
        for code, args, words in [
            (89, ["DT258"], "F859 FA02 FB01"),
            (97, ["DT0", "DT4", "DT8"], "F861 FA00 FB00 FA04 FB00 FA08 FB00 FD00 FD00"),
            (103, ["DT0", "K1"], "F867 FA00 FB00 FA01 FC00"),
            (108, ["DT0", "DT2", "K7"], "F86C FA00 FB00 FA02 FB00 FA07 FC00"),
            (314, ["DT1", "DT2"], "F8FF FB7C FA01 FB00 FA02 FB00 FD00 FD00 FD00 FD00"),
            (309, ["REAL#3.5", "DT3"], "F8FF FB77 FDE0 FB67 FD35 FB40 FA03 FB00"),
        ]:
            n = native(network(code, *args)).networks[0][0]
            self.assertEqual(n.words[2:], bytes.fromhex(words))

    def test_data_ops(self):
        for code, args, dt, expect in [
            (5, "DT0 HF02 DT1", [4, 1], [-32767]),
            (6, "DT0 H110 DT1", [0x1234, 0x5007], [0x5347]),
            (7, "DT0 DT1 DT1", [1, -2], [1, -2]),
            (8, "DT0 DT2 DT2", [1, 2, 3, 4], [1, 2, 3, 4]),
            (69, "DT0 DT1 DT2 DT0", [0x5500, 0x33, -256], [0x5533]),
            (89, "DT0", [-123], [-123, -1]),
            (90, "DT0 H404 DT1", [0xF0], [-32768]),
            (92, "DT0 H405 DT4", [15, 8], [19 << 4]),
            (91, "DT0 DT1", [0x0F71], [0x2706, 0x3F71]),
            (93, "DT0 K4 DT4", [1, 2, 3, 4], [0x4321]),
            (94, "DT0 K4 DT0", [0x4321], [1, 2, 3, 4]),
        ]:
            with self.subTest(code=code):
                r = calculate(code, *args.split(), dt={f"DT{i}": x for i, x in enumerate(dt)})
                self.assertEqual(r["after"], expect)
        r = calculate(96, "DT0", "DT1", "DT4", dt=dict(DT0=8, DT1=0, DT2=8, DT3=0, DT4=8))
        self.assertEqual((r["match_count"], r["first_offset"], r["destinations"]), (2, 1, []))

    def test_dsrc_double_word(self):
        data = dict(DT0=20, DT1=-2, DT2=20, DT3=-1, DT4=20, DT5=-2, DT6=20, DT7=-2)
        op = calculate(97, "DT0", "DT2", "DT6", dt=data)
        self.assertEqual((op["match_count"], op["first_offset"]), (2, 1))
        self.assertFalse(op["write"])
        op = calculate(97, "DT0", "DT2", "DT2", dt=data)
        self.assertEqual((op["match_count"], op["first_offset"]), (0, None))
        p = native(network(97, "DT0", "DT2", "DT6"))
        self.assertEqual({r["address"] for r in requirements(p)["items"]}, {"X0", *data})
        with self.assertRaises(ValueError):
            set_operand(p, "Synth", 1, 1, 3, "DT7")

    def test_shift(self):
        for code, n, width, left in [
            (100, 1, 1, False),
            (101, 1, 1, True),
            (102, 17, 2, False),
            (103, 17, 2, True),
            (105, 4, 1, False),
            (106, 4, 1, True),
            (108, 3, 3, False),
            (109, 3, 3, True),
            (110, 16, 3, False),
            (111, 16, 3, True),
            (112, 4, 3, False),
            (113, 4, 3, True),
        ]:
            words = [0xABCD, 0x999A, 0x1234][:width]
            args = ["DT0", "DT2"] if width == 3 else ["DT0"]
            if code in (100, 101, 102, 103, 108, 109):
                args.append(f"K{n}")
            bits = int.from_bytes(struct.pack(f"<{width}H", *words), "little")
            shifted = bits << n if left else bits >> n
            with self.subTest(code=code):
                r = calculate(code, *args, dt={f"DT{i}": signed(x, 16) for i, x in enumerate(words)})
                self.assertEqual(r["after"], [signed(shifted >> (i * 16), 16) for i in range(width)])
        self.assertFalse(calculate(101, "DT0", "K0", dt=dict(DT0=-1))["write"])

    def test_real(self):
        for code, x, want in [
            (314, 0, 0),
            (315, 0, 1),
            (316, 0, 0),
            (317, 1, math.pi / 2),
            (318, -1, math.pi),
            (319, 1, math.pi / 4),
            (320, 1, 0),
            (321, 1, math.e),
            (322, 100, 2),
            (324, 9, 3),
            (327, -2.25, -3),
            (329, -2.25, -2),
            (330, -2.25, -2),
            (331, -2.75, -3),
            (333, -2.25, -3),
            (334, -2.25, -2),
            (335, 2, -2),
            (336, -2, 2),
            (337, 180, math.pi),
            (338, math.pi, 180),
        ]:
            with self.subTest(code=code):
                r = calculate(code, "DT0", "DT2", dt=real(x))
                self.assertAlmostEqual(r.get("real_result", r["after"]), want, places=5)
                self.assertEqual(r["bits"], 16 if code in {327, 329, 331} else 32)
        self.assertEqual(calculate(325, "DT0", "DT2", dt=dict(DT0=-6))["real_result"], -6)
        self.assertEqual(calculate(309, "float_bits:C00F4240", "DT2")["real_result"], -1)
        self.assertEqual(calculate(323, "DT0", "DT2", "DT4", dt=real(2) | real(3, 2))["real_result"], 8)
        self.assertEqual(
            calculate(347, "DT0", "DT2", "DT4", "DT6", dt=real(1) | real(4, 2) | real(7, 4))[
                "real_result"
            ],
            4,
        )

    def test_gr7_decimal_fields(self):
        # These raw fields were independently converted to decimal strings by Pro7 7.7.5.
        vectors = {
            "403567E0": "3.5",
            "C03567E0": "-3.5",
            "413567E0": "35",
            "3F3567E0": "0.35",
            "3E3567E0": "0.035",
            "400F4240": "1",
            "40000001": "0.000001",
            "40000000": "0",
            "0": "0",
            "4212D687": "123.4567",
            "C16ACFC0": "-70",
            "BF1E8480": "-0.2",
            "40600000": "6.291456",
        }
        for raw, number in vectors.items():
            with self.subTest(raw=raw):
                self.assertEqual(format(decimal_value(int(raw, 16)), "f"), number)
                token = literal_token("REAL#" + number)
                if raw not in ("40000001", "0"):
                    self.assertEqual(token, "float_bits:" + raw)
                event = calculate(309, "float_bits:" + raw, "DT2")
                self.assertEqual(
                    event["after"], struct.unpack("<i", struct.pack("<f", float(number)))[0]
                )
        project = native(network(309, "REAL#3.5", "DT2"))
        _, edited, _ = set_operand(project, "Synth", 1, 1, 1, "REAL#-2.0e-1")
        row = instruction_page(edited.networks[0][0], 0, 2, editable=True)["items"][1]
        self.assertEqual(
            row["real_constants"], [dict(index=1, raw="float_bits:BF1E8480", decimal="-0.2")]
        )
        for invalid in ("REAL#1.2345678", "REAL#nan", "REAL#1e7", "REAL#-1e-7", "float_bits:40FFFFFF"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                literal_token(invalid)

    def test_comparisons(self):
        for code in (60, 61, 62, 63, 345, 346):
            args = ["DT0", "DT2"] + (["DT4"] if code in (62, 63, 346) else [])
            values = (
                real(-1) | real(2, 2) | real(3, 4)
                if code >= 345
                else dict(DT0=-1, DT1=-1, DT2=2, DT3=0, DT4=3, DT5=0)
            )
            with self.subTest(code=code):
                event = calculate(code, *args, dt=values)
                self.assertTrue(event["flags"]["R900C"])
                if code in (60, 61):
                    self.assertFalse(event["flags"]["R9009"])
                self.assertFalse(event["write"])
                self.assertEqual(event["destinations"], [])
        project = native(network(60, "DT0", "DT1"), dict(stages=["R900C"], outputs=[dict(coil="R1")]))
        r = trace_project(project, dict(X0=True), dt_values=dict(DT0=1, DT1=2), points=["R900C", "R1"])
        self.assertEqual(r["items"][0]["values"], dict(R900C=True, R1=True))
        self.assertEqual(r["items"][0]["writes"], dict(R900C=1, R1=1))
        with self.assertRaises(ValueError):
            trace_project(project, dict(X0=False), dt_values={})

    def test_implicit_ranges(self):
        p = native(
            network(92, "DT0", "K8", "DT16"), network(325, "DT16", "DT17"), network(327, "DT17", "DT19")
        )
        rows = {r["address"]: r for r in requirements(p)["items"]}
        self.assertEqual(rows.keys(), {"X0", *(f"DT{i}" for i in range(20))})
        self.assertEqual(rows["DT18"]["reads"], 1)
        self.assertEqual(rows["DT15"]["writes"], 0)
        self.assertEqual(
            calculate(92, "DT0", "K8", "DT16", dt={f"DT{i}": -1 for i in range(16)})["after"], [255]
        )

    def test_refuse_invalid(self):
        for code, args, dt in [
            (5, "DT1 HF010 DT2", {}),
            (6, "DT1 H320 DT2", {}),
            (8, "DT0 DT1 DT65533", {}),
            (89, "DT65535", {}),
            (90, "DT0 K9 DT0", {}),
            (92, "DT0 K4 DT1", dict(DT0=0)),
            (93, "DT0 K5 DT1", {}),
            (96, "DT0 DT10 DT1", {}),
            (97, "DT0 DT1 DT2", {}),
            (97, "DT1 DT5 DT65535", {}),
            (103, "K1 DT0", {}),
            (108, "K1 DT0 DT2", {}),
            (109, "DT1 DT2 K17", {}),
            (309, "float_bits:7F800000 DT1", {}),
            (309, "DT0 DT1", {}),
            (317, "DT0 DT2", real(2)),
            (320, "DT0 DT1", real(-1)),
            (321, "DT0 DT1", real(1000)),
            (327, "DT0 DT2", real(40000)),
            (331, "DT0 DT2", real(-1.5)),
            (347, "DT0 DT2 DT4 DT6", real(1) | real(0, 2) | real(0, 4)),
        ]:
            with self.subTest(code=code), self.assertRaises(ValueError):
                calculate(code, *args.split(), dt=dt)
