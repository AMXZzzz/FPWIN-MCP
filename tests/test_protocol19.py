"""Recorded read frames, without any device or network access."""

import unittest
from unittest.mock import patch

from fpwin_mcp.mewtocol import Target, _frame, create_server, identify_protocol


def packet(body, station=1):
    return _frame(station, body).decode("ascii")


class Captures(unittest.IsolatedAsyncioTestCase):
    async def test_split_chunks_reassemble_without_echo(self):
        chunks = [
            dict(direction=d, hex=data.hex())
            for d, data in [
                ("tx", b"%01#RDD"),
                ("tx", b"001000010154\r"),
                ("rx", b"%01$RD123412&\r"),
                ("tx", b"%0124&\r"),
                ("rx", b"%01BEEF20\r"),
                ("tx", _frame(1, "#RCSR0001")),
                ("rx", _frame(1, "$RC1")),
                ("tx", _frame(2, "#RCSR0001")),
                ("rx", _frame(2, "$RC0")),
                ("tx", b"\xff\xaa\x00"),
                ("rx", b"\x81"),
            ]
        ]
        app = create_server(Target((100, 105), serial_port="COM29"))
        with patch("serial.Serial", side_effect=AssertionError):
            result = (
                await app.call_tool(
                    "identify_panasonic_protocol", dict(connection_label="C-NET", chunks=chunks)
                )
            )[1]
        self.assertEqual((result["confirmed_mewtocol"], result["successful_reads"]), (2, 2))
        self.assertEqual(result["transactions"][0]["response_frames"], 2)
        self.assertEqual(result["transactions"][2]["reason"], "wrong_station")
        self.assertFalse(result["cnet_programming_verified"] or result["opened"])
        self.assertNotIn("BEEF", str(result))

    def test_chunks_do_not_splice_across_directions(self):
        from fpwin_mcp.mewtocol import _capture_session

        chunks = [
            dict(direction=d, hex=data.hex())
            for d, data in [
                ("tx", b"%01"),
                ("rx", b"\r"),
                ("tx", b"#RT01\r"),
                ("rx", _frame(1, "$RT2016328100600000")),
            ]
        ]
        result = _capture_session(1, "C-NET", chunks)
        self.assertEqual(result["confirmed_mewtocol"], 0)
        for bad in [
            [],
            [dict(direction="tx", hex="01" * 16385)],
            [dict(direction="rx", hex="0")],
            chunks * 140,
        ]:
            self.assertRaises(ValueError, _capture_session, 1, "", bad)

    async def test_serial_capture_with_ack_is_never_dispatched(self):
        args = dict(
            connection_label="C-NET",
            request="%01#RDD001000010154\r",
            reply="%01$RD123412&\r",
            continuations=[dict(request="%0124&\r", reply="%01BEEF20\r")],
        )
        app = create_server(Target((100, 105), serial_port="COM29"))
        with (
            patch("serial.Serial", side_effect=AssertionError),
            patch("fpwin_mcp.mewtocol.socket.socket", side_effect=AssertionError),
        ):
            _, result = await app.call_tool("identify_panasonic_protocol", args)
        self.assertFalse(result["opened"])
        self.assertFalse(result["live_verified"])
        self.assertTrue(result["read_succeeded"])
        self.assertEqual(result["response_frames"], 2)
        self.assertNotIn("BEEF", str(result))

    def test_multi_frame_offline_replies_and_header_boundaries(self):
        def frame(header, text, more=False):
            data = header + "01" + text
            bcc = 0
            for ch in data:
                bcc ^= ord(ch)
            return data + f"{bcc:02X}" + ("&" if more else "") + "\r"

        for h, limit, n in [("%", 118, 60), ("<", 2048, 1030)]:
            data = "BEEF" * n
            ack = frame(h, "", True)
            start = limit - 10
            end = start + limit - 7
            for kind, fmt in [("RDD", "05d"), ("RDL", "05d"), ("RDF", "05d"), ("RCCR", "04d")]:
                req = frame(h, f"#{kind}{0:{fmt}}{n - 1:{fmt}}")
                first = frame(h, "$" + kind[:2] + data[:start], True)
                mid = frame(h, data[start:end], True)
                last = frame(h, data[end:])
                self.assertEqual(len(first), limit)
                self.assertEqual(len(mid), limit)
                result = identify_protocol(
                    1, "", req, first, [dict(request=ack, reply=mid), dict(request=ack, reply=last)]
                )
                self.assertTrue(result["read_succeeded"])
                self.assertEqual((result["response_frames"], result["count"]), (3, n))
                self.assertNotIn("BEEF", str(result))

    def test_continuation_failure_does_not_confirm_protocol(self):
        req = packet("#RDD0010000101")
        first = "%01$RD123412&\r"
        ack = "%0124&\r"
        ok = dict(request=ack, reply="%01BEEF20\r")
        for head, more in [
            (first, []),
            (first, [ok] * 64),
            (first, [None]),
            (first, [{}]),
            (first, [ok | {"extra": "1"}]),
            (first, [dict(request="%0125&\r", reply=ok["reply"])]),
            (first, [dict(request="%0124\r", reply=ok["reply"])]),
            (first, [dict(request=first, reply=ok["reply"])]),
            (first, [dict(request=ack, reply=packet("BEEF", 2))]),
            (first, [dict(request=ack, reply="%01BEEF20&\r")]),
            (first, [dict(request=ack, reply=packet("$RDBEEF"))]),
            (first, [dict(request=ack, reply=packet("!40"))]),
            (first, [dict(request=ack, reply=packet("BE"))]),
            (first, [dict(request=ack, reply=packet(""))]),
            (first, [dict(request=ack, reply=packet("BEZG"))]),
            (first, [ok, ok]),
            ("%01$RD123412\r", [ok]),
            ("%01$RD1234**&\r", [ok]),
            (packet("!40"), [ok]),
            ("%01$RC123415&\r", [ok]),
            (packet("$RD1234BEEF"), [ok]),
        ]:
            with self.subTest(head=head, more=more):
                out = identify_protocol(1, "CNET", req, head, more)
                self.assertFalse(out["protocol_reply"])
                self.assertFalse(out["read_succeeded"])
                self.assertEqual(out["protocol"], "unknown")
                self.assertNotIn("BEEF", str(out))

    async def test_server_local_and_no_payload_leak(self):
        app = create_server(Target((100, 105), serial_port="COM29"))
        with patch("serial.Serial") as port, patch("fpwin_mcp.mewtocol.socket.socket") as net:
            result = await app.call_tool(
                "identify_panasonic_protocol",
                dict(
                    connection_label="C-NET (RS232C,USB)",
                    request=packet("#RDD0010000101"),
                    reply=packet("$RDFADEBEEF"),
                ),
            )
            port.assert_not_called()
            net.assert_not_called()
        self.assertNotIn("BEEF", str(result))
        self.assertIn("MEWTOCOL-COM", str(result))
        self.assertIn("C-NET", str(result))

    def test_metadata_insufficient(self):
        for label, expected in [
            ("C-NET", "C-NET"),
            ("cnet", "C-NET"),
            ("Not C-NET", "unknown"),
            ("MEWTOCOL-COM", "unknown"),
        ]:
            result = identify_protocol(1, label)
            self.assertEqual(result["connection_label"], expected)
            self.assertEqual(result["protocol"], "unknown")
            self.assertFalse(result["opened"])
            self.assertFalse(result["live_verified"])

    def test_recognized_reads_and_station_error(self):
        for request, reply, n in [
            ("#RT", "$RT1234000180001234", 1),
            ("#RDD0010000101", "$RD1234BEEF", 2),
            ("#RCSX0010", "$RC1", 1),
            ("#RCP2X0010R012F", "$RC01", 2),
            ("#RT", "!40", 1),
        ]:
            result = identify_protocol(1, "C-NET", packet(request), packet(reply))
            self.assertEqual(result["protocol"], "MEWTOCOL-COM")
            self.assertEqual(result["count"], n)
            self.assertEqual(result["read_succeeded"], reply != "!40")
            self.assertFalse(result["live_verified"])

    def test_contact_words_and_decimal_timer_counter_fields(self):
        for request, reply, unit in [
            ("#RCCR00010002", "$RCFF0000FF", "words"),
            ("#RCCY00000000", "$RC0010", "words"),
            ("#RCSL001A", "$RC1", "bits"),
            ("#RCP3T0001C0099X005F", "$RC101", "bits"),
            ("#RDL0010000101", "$RD0A00EF03", "words"),
            ("#RDF0010000100", "$RD1234", "words"),
        ]:
            result = identify_protocol(1, "", packet(request), packet(reply))
            self.assertTrue(result["read_succeeded"])
            self.assertEqual(result["unit"], unit)
            self.assertEqual(result["operation"], request[1:4])
            self.assertNotIn(reply[3:] if unit == "words" else reply, str(result))
        for request, reply in [
            ("#RCST000A", "$RC0"),
            ("#RCP1C012F", "$RC1"),
            ("#RCCX00010000", "$RC0"),
            ("#RCCX00010001", "$RC0"),
            ("#RCCX00010001", "$RC123G"),
            ("#RCCX001001", "$RC0000"),
            ("#RCSX0001", "$RC0001"),
            ("#RDA0010000100", "$RD1234"),
        ]:
            self.assertFalse(identify_protocol(1, "", packet(request), packet(reply))["protocol_reply"])

    def test_expanded_header_is_offline_only(self):
        from functools import reduce
        from operator import xor

        from fpwin_mcp.mewtocol import _parse

        def expanded(body):
            text = "<01" + body
            return text + f"{reduce(xor, text.encode()):02X}\r"

        for n in (28, 509):
            request = expanded(f"#RDD00000{n - 1:05d}")
            reply = expanded("$RD" + "ABCD" * n)
            result = identify_protocol(1, "", request, reply)
            self.assertEqual(result["count"], n)
            self.assertTrue(result["read_succeeded"])
            self.assertFalse(result["opened"])
            self.assertNotIn("ABCD", str(result))
            with self.assertRaises(ValueError):
                _parse(1, request.encode())
        for req, rep in [
            (expanded("#RDD0000000509"), expanded("$RD" + "AAAA" * 510)),
            (expanded("#RT"), packet("!40")),
            (packet("#RT"), expanded("!40")),
            (packet("#RDD0000000027"), packet("!40")),
        ]:
            self.assertFalse(identify_protocol(1, "", req, rep)["protocol_reply"])

    def test_rejects_unmatched_or_incomplete_traffic(self):
        rt = packet("#RT")
        for request, reply, why in [
            (rt, "", "missing_reply"),
            ("", rt, "missing_request"),
            (rt, rt, "wrong_command"),
            (rt, packet("!40", 2), "wrong_station"),
            (rt, packet("$RT123"), "invalid_payload"),
            (rt, "%01!40**\r", "bcc_mismatch"),
            (rt, rt + rt, "invalid_frame"),
            (packet("#RDD0010000101"), packet("$RD1234"), "invalid_payload"),
            (packet("#RCSX0010"), packet("$RC9"), "invalid_payload"),
            (packet("#RCP3X0010R012F"), packet("$RC01"), "unsupported_request"),
            (packet("#RDD0010100100"), packet("!40"), "unsupported_request"),
            (packet("#WD"), packet("$WD"), "unsupported_request"),
            (packet("!40"), packet("!40"), "invalid_request"),
        ]:
            with self.subTest(why=why):
                result = identify_protocol(1, "", request, reply)
                self.assertEqual(result["reason"], why)
                self.assertFalse(result["protocol_reply"])
                self.assertEqual(result["protocol"], "unknown")
