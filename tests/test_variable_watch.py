"""Offline protocol tests. Every synthesized word still needs all constituent point permissions."""

import unittest
from unittest.mock import patch

from fpwin_mcp import mewtocol as m
from fpwin_mcp.ladder_watch import variables


def monitor(*contacts):
    return m.Monitor(
        m.parse_target(
            "--simulate --watch --read-dt 10:12 --read-sd 90000:90002 --read-aux SV100 EV100 I0".split()
            + (["--contacts", *contacts] if contacts else [])
        )
    )


class VariableWatch(unittest.IsolatedAsyncioTestCase):
    def test_signed_packed_words_shared_points(self):
        allowed = [f"{p}{i:X}" for p in ("X", "Y1", "R12", "L999") for i in range(16)]
        client = monitor(*allowed)
        client.peer.contacts.update({m._point(k): True for k in ("X0", "Y1F", "R12F", "R120", "L999A")})
        fields = dict(
            x=["WX0", "UINT"],
            y=["WY1", "INT"],
            r=["WR12", "UINT"],
            link=["WL999", "UINT"],
            msb=["R12F", "BOOL"],
        )
        expected = dict(x=1, y=-32768, r=32769, link=1024, msb=True)
        with patch.object(client, "_exchange", wraps=client._exchange) as call:
            report = variables(client, fields, expected=expected)
            self.assertEqual(call.call_count, 8)
        self.assertTrue(report["verified"])
        self.assertEqual(report["samples"][0]["variables"], expected)
        self.assertEqual(report["samples"][0]["differences"], {})

    def test_word_bit_and_expected_real(self):
        client = monitor()
        client.peer.words.update({10: 0x8001, 11: 0xCCCD, 12: 0x3DCC, 90000: 1})
        fields = dict(
            low=["DT10.0", "BOOL"],
            high=["DT10.15", "BOOL"],
            ratio=["DT11", "REAL"],
            zero=["SD90000.3", "BOOL"],
            i=["I0", "UINT"],
            t=["EV100", "UINT"],
        )
        result = variables(
            client, fields, expected=dict(low=True, high=True, ratio=0.1, zero=False, t=1)
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["samples"][0]["differences"], {"t": {"actual": 0, "expected": 1}})
        self.assertNotIn("verified", variables(client, fields))

    def test_equivalent_contact_is_sampled_once(self):
        client = monitor(*[f"R{i:X}" for i in range(16)])
        client.peer.contacts["R000F"] = True
        fields = dict(last=["R000F", "BOOL"], relays=["WR0", "UINT"], short=["RF", "BOOL"])
        result = variables(client, fields, expected=dict(last=True, relays=32768, short=True))
        self.assertTrue(result["verified"])
        self.assertEqual(result["frames_per_sample"], 2)
        self.assertEqual(len(result["samples"][0]["values"]), 16)

    def test_mismatch_in_the_middle_is_kept(self):
        client = monitor()
        with patch.object(client, "_read", side_effect=([1], [0], [1])):
            result = variables(client, dict(ready=["DT10.0", "BOOL"]), 3, 100, dict(ready=True))
        self.assertFalse(result["verified"])
        self.assertEqual([s["verified"] for s in result["samples"]], [True, False, True])

    def test_rejected_before_first_frame(self):
        client = monitor(*[f"R{i:X}" for i in range(15)])
        fields = dict(ready=["R0", "BOOL"], value=["DT10", "INT"])
        with patch.object(client, "_exchange", side_effect=AssertionError):
            for field in (
                ["WR0", "INT"],
                ["WR0", "DINT"],
                ["DT10.16", "BOOL"],
                ["DT13.0", "BOOL"],
                ["DT10.0", "INT"],
                ["SV101", "UINT"],
                ["SD90003.1", "BOOL"],
            ):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    variables(client, fields | dict(extra=field))
            for bad in (
                {},
                {"unbound": 0},
                {"ready": 1},
                {"value": True},
                {"value": 32768},
                {"value": 0.0},
            ):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    variables(client, fields, expected=bad)

    async def test_tool(self):
        server = m.create_server(monitor().target)
        result = (
            await server.call_tool(
                "monitor_mewtocol_variables",
                dict(fields={"bit": ["DT10.1", "BOOL"]}, expected={"bit": False}),
            )
        )[1]
        self.assertTrue(result["verified"])
