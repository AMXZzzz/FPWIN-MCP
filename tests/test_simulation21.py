import unittest
from unittest.mock import patch

from fpwin_mcp import mewtocol as mw
from fpwin_mcp.fpx_program import inspect_body


class RelaySimulator(unittest.TestCase):
    def setUp(self):
        target = mw.parse_target(
            "--simulate --contacts R0 R1A Y3 --simulate-write-r R0 R1A --write-dt 100:101".split()
        )
        self.m = mw.Monitor(target)

    def test_isolated_preview_apply_and_read(self):
        m = self.m
        values = {"R0": True, "R1A": False}
        with patch.object(m, "_exchange", side_effect=AssertionError("unexpected transport")):
            plan = m.simulate_relays(values)
            self.assertFalse(plan["written"])
            r = m.simulate_relays(values, plan["plan_id"])
            self.assertTrue(r["verified"])
            self.assertFalse(r["live_verified"])
            with self.assertRaises(ValueError):
                m.simulate_relays(values, plan["plan_id"])
        self.assertEqual(m.contacts(["R0", "R1A"])["samples"][0]["values"], values)

    def test_guard_rails(self):
        m = self.m
        for changes in [{"Y3": True}, {"R2": True}, {"R0": 1}, {"R0": True, "R00": True}]:
            self.assertRaises(ValueError, m.simulate_relays, changes)
        change = {"R0": True}
        token = m.simulate_relays(change)["plan_id"]
        m.peer.contacts["R0000"] = True
        self.assertRaises(ValueError, m.simulate_relays, change, token)
        token = m.preview(100, [4])["plan_id"]
        self.assertRaises(ValueError, m.simulate_relays, change, token)
        self.assertRaises(ValueError, m.apply, token, 100, [4])
        for options in [dict(host="127.0.0.1", port=1234), dict(serial_port="COM9")]:
            self.assertRaises(
                ValueError, mw.Target, (100, 101), contacts=("R0",), simulate_write_r=("R0",), **options
            )


class LadderScan(unittest.TestCase):
    def test_signed_dt_arithmetic_and_comparison(self):
        ops = [
            ("F0", ["K10", "DT0"]),
            ("F20", ["K2", "DT0"]),
            ("F22", ["DT0", "K7", "DT1"]),
            ("F25", ["K5", "DT1"]),
            ("F27", ["DT0", "DT1", "DT2"]),
            ("F35", ["DT2"]),
        ]
        nets = [dict(stages=["X0"], outputs=[dict(function=op, operands=args)]) for op, args in ops]
        nets.append(
            dict(
                stages=["X1", dict(compare="<", bits=16, left="DT2", right="DT3")],
                outputs=[dict(coil="R5")],
            )
        )
        bits, dt = {"X0": True, "X1": True}, {"DT3": 0}
        r = inspect_body(networks=nets, bit_values=bits, dt_values=dt, view="trace", include_bytes=True)
        self.assertEqual(r["final_dt"], {"DT0": 12, "DT1": 14, "DT2": -1, "DT3": 0})
        self.assertEqual(dt, {"DT3": 0})
        self.assertTrue(r["final_bits"]["R5"])
        q = inspect_body(
            body=r["body"],
            bit_values=bits | {"X0": False},
            dt_values=dict.fromkeys(r["final_dt"], 0),
            view="trace",
        )
        self.assertFalse(q["final_bits"]["R5"])
        self.assertTrue(all(n == 0 for n in q["final_dt"].values()))
        self.assertFalse(any(e["write"] for e in q["items"] if e["mnemonic"].startswith("F")))

    def test_relay_word_writes_in_body_trace(self):
        for opcode, operands, starts in [
            ("F0", ["K1", "WR0"], ("R0",)),
            ("F11", ["K1", "WR0", "WR1"], ("R0", "R10")),
        ]:
            with self.subTest(opcode=opcode):
                net = dict(stages=["X0"], outputs=[dict(function=opcode, operands=operands)])
                result = inspect_body(
                    networks=[net], bit_values={"X0": True}, dt_values={}, view="trace"
                )
                relays = {k: v for k, v in result["final_bits"].items() if k.startswith("R")}
                self.assertEqual(len(relays), 16 * len(starts))
                self.assertEqual({k for k, v in relays.items() if v}, set(starts))
                self.assertEqual(result["final_dt"], {})

    def test_dt_rejects_overflow_unsupported_and_implicit_reads(self):
        for op, args, words in [
            ("F35", ["DT2"], {"DT2": 32767}),
            ("F25", ["K2", "DT1"], {"DT1": -32768}),
            ("F0", ["DT0", "DT2"], {}),
            ("F0", ["K1", "WR256"], {}),
            ("F0", ["WR0", "DT0"], {}),
            ("F1", ["K1", "DT65535"], {}),
            ("F11", ["K1", "WR1", "WR0"], {}),
            ("F35", ["DT2"], {"DT2": True}),
        ]:
            net = dict(stages=["X0"], outputs=[dict(function=op, operands=args)])
            with self.subTest(op=op, args=args, words=words), self.assertRaises(ValueError):
                inspect_body(networks=[net], bit_values={"X0": True}, dt_values=words, view="trace")
        with self.assertRaises(ValueError):
            inspect_body(networks=[{}], dt_values={})

    def test_trace_one_scan(self):
        rungs = [
            dict(
                stages=["X0", [["R1"], ["/R2"]]],
                outputs=[dict(coil="R5", mode="SET"), dict(coil="R4", mode="RST")],
            ),
            dict(stages=["R5", "/R4"], outputs=[dict(coil="Y1")]),
        ]
        bits = {"X0": True, "R1": False, "R2": False, "R4": True, "R5": False}
        r = inspect_body(networks=rungs, view="trace", bit_values=bits, include_bytes=True)
        self.assertTrue(r["final_bits"]["Y1"])
        self.assertFalse(r["final_bits"]["R4"])
        self.assertTrue(bits["R4"])
        self.assertFalse(r["hardware_access"])
        q = inspect_body(body=r["body"], view="trace", bit_values=bits | {"X0": False})
        self.assertFalse(q["final_bits"]["Y1"])
        self.assertTrue(q["final_bits"]["R4"])
        self.assertEqual(q["items"][-1]["network"], 2)

    def test_no_missing_or_implicit_semantics(self):
        for rung in [
            dict(contacts=["R0"], coil="R1"),
            dict(stages=["R1"], outputs=[dict(function="F0", operands=["K2", "DT1"])]),
        ]:
            self.assertRaises(
                ValueError, inspect_body, networks=[rung], view="trace", bit_values={"R1": True}
            )
