"""Synthetic, disconnected FP-XH USB tests. No device, driver or PLC project needed."""

import contextlib
import io
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from fpwin_mcp import mewtocol as m

CPU = "--serial COM17 --station EE --baudrate 9600 --data-bits 8 --parity O --stop-bits 1 --serial-timeout 5 --cpu".split()
TEST = [*CPU, "--read-dt", "102:102", "--usb-test-dt", "102"]
STATUS = b"%EE$RT20163281006000000C\r"


def adapter(**kwargs):
    props = dict(
        device="COM17",
        location="private-port",
        serial_number="private-unit",
        vid=0x0986,
        pid=0x0320,
        description="PIDSX PLC - USB to serial port (COM17) SERIAL=private-unit",
        manufacturer="PIDSX PLC - USB to serial port",
    )
    return SimpleNamespace(**(props | kwargs))


class Wire:
    """Independent response queue. Verify BCC, address and command as bytes arrive."""

    def __init__(self):
        self.requests = []
        self.responses = []
        self.buffer = bytearray()

    def write(self, packet):
        if self.buffer:
            raise AssertionError("unread response")
        check = 0
        for value in packet[:-3]:
            check ^= value
        if packet[-3:] != f"{check:02X}\r".encode() or packet[:3] not in (b"%EE", b"%01"):
            raise AssertionError("invalid BCC or unit")
        self.requests.append(packet[3:-3])
        self.buffer.extend(self.responses.pop(0))
        return len(packet)

    def read(self, count):
        data = bytes(self.buffer[:count])
        del self.buffer[:count]
        return data


ZERO = m._frame("EE", "$RD0000")
ONE = m._frame("EE", "$RD0100")
ACK = m._frame("EE", "$WD")
READ = b"#RDD0010200102"
SET = b"#WDD00102001020100"
RESTORE = b"#WDD00102001020000"


class Usb(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.items = self.enterContext(
            patch("serial.tools.list_ports.comports", return_value=[adapter()])
        )
        self.connection = self.enterContext(patch("serial.Serial"))
        self.line = Wire()
        self.connection.return_value.__enter__.return_value = self.line
        for transport in ("_tcp", "_udp"):
            self.enterContext(patch.object(m, transport, side_effect=AssertionError))

    def test_strict_direct_frames(self):
        self.assertEqual(m._frame("EE", "#RT"), b"%EE#RT00\r")
        self.assertEqual(m._frame(1, "#RT"), b"%01#RT01\r")
        result = m.identify_protocol("EE", request="%EE#RT00\r", reply=STATUS.decode())
        self.assertTrue(result["read_succeeded"])
        self.assertFalse(result["live_verified"])
        for station, packet, reason in (
            (1, STATUS, "wrong_station"),
            ("EE", m._frame(1, "$RT2016328100600000"), "wrong_station"),
            ("EE", STATUS[:-3] + b"**\r", "bcc_mismatch"),
            ("EE", STATUS.replace(b"%EE", b"%FF"), "invalid_frame"),
        ):
            with self.subTest(station=station, reason=reason), self.assertRaises(m._ReplyError) as exc:
                m._parse(station, packet)
            self.assertEqual(exc.exception.reason, reason)
        self.connection.assert_not_called()

    async def test_cpu_only_no_implicit_dt_or_writes(self):
        t = m.parse_target(CPU)
        app = m.create_server(t)
        methods = await app.list_tools()
        self.assertEqual(
            {f.name for f in methods},
            {
                "get_mewtocol_status",
                "list_mewtocol_ports",
                "probe_mewtocol_target",
                "read_mewtocol_cpu",
                "identify_panasonic_protocol",
            },
        )
        self.assertTrue(all(f.annotations.readOnlyHint for f in methods))
        self.assertIsNone(t.info()["read_dt"])
        for read in (lambda: m.Monitor(t).read(100, 1), lambda: m.Monitor(t).usb_test()):
            with self.assertRaises(ValueError):
                read()
        self.connection.assert_not_called()
        self.line.responses = [STATUS]
        _, status = await app.call_tool("read_mewtocol_cpu", {})
        self.assertEqual(self.line.requests, [b"#RT"])
        self.assertEqual(self.connection.call_args.kwargs["timeout"], 5)
        self.assertEqual(status["mode"], "RUN")
        self.assertEqual(status["errors"], ["battery", "battery_held"])
        self.assertEqual(status["self_diagnostic_code"], 0)
        self.assertEqual(status["target"]["addressing"], "usb_one_to_one")

    def test_invalid_targets_and_no_automatic_fallback(self):
        for argv in (
            ["--simulate", "--station", "EE"],
            ["--host", "127.0.0.1", "--port", "7000", "--read-dt", "102:102", "--station", "EE"],
            ["--simulate", "--serial-timeout", "4"],
            [*CPU, "--station", "FF"],
            [*CPU, "--station", "00"],
            [*CPU, "--serial-timeout", "11"],
            [*CPU, "--serial-timeout", "0"],
            [*CPU, "--usb-test-dt", "102"],
            [*CPU, "--write-dt", "102:102"],
            [*TEST, "--write-dt", "102:102"],
            [*TEST, "--station", "01"],
            [*TEST, "--read-dt", "102:103"],
            [*TEST, "--usb-test-dt", "101"],
            [*TEST, "--read-sd", "102:102"],
            [*TEST, "--contacts", "R0"],
            [*TEST, "--usb-test-dt", "90000", "--read-dt", "90000:90000"],
            [a for a in TEST if a != "--cpu"],
        ):
            with (
                self.subTest(argv=argv),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                m.parse_target(argv)
        self.items.assert_not_called()
        self.connection.assert_not_called()
        self.line.responses = [b""]
        result = m.probe(m.Monitor(m.parse_target([*CPU, "--station", "01"])))
        self.assertEqual(result["reason"], "timeout")
        self.assertIn("--station EE", result["action"])
        self.assertEqual(self.connection.call_count, 1)
        self.assertEqual(self.items.call_count, 0)

    def test_usb_matching_and_privacy(self):
        result = m.serial_inventory("COM17")
        self.assertNotIn("private", str(result))
        self.assertEqual(result["ports"][0]["adapter_match"], "high")
        for devices in (
            [],
            [adapter(device="COM18")],
            [adapter(pid=3)],
            [adapter(description="USB to serial port", manufacturer="Panasonic")],
            [adapter(), adapter()],
        ):
            self.items.return_value = devices
            result = m.probe(m.Monitor(m.parse_target(CPU)))
            self.assertEqual(result["reason"], "adapter_mismatch")
            self.assertNotIn("private", str(result))
        self.connection.assert_not_called()

    async def test_test_plan_at_mcp_boundary(self):
        app = m.create_server(m.parse_target(TEST))
        tools = {t.name: t for t in await app.list_tools()}
        self.assertNotIn("apply_mewtocol_write", tools)
        self.assertTrue(tools["apply_usb_dt_test"].annotations.destructiveHint)
        self.connection.assert_not_called()
        self.line.responses = [STATUS, ZERO, STATUS, ZERO, ACK, ONE, ONE, ACK, ZERO]
        _, plan = await app.call_tool("preview_usb_dt_test", {})
        self.assertFalse(plan["written"])
        self.assertNotIn("private", str(plan))
        self.assertEqual(self.line.requests, [b"#RT", READ])
        _, result = await app.call_tool("apply_usb_dt_test", {"plan_id": plan["plan_id"]})
        self.assertTrue(result["verified"] and result["restored"])
        self.assertEqual((result["before"], result["actual"], result["final"]), (0, 1, 0))
        self.assertEqual(self.connection.call_count, 2)
        self.assertEqual(self.connection.return_value.__exit__.call_count, 2)
        self.assertEqual(self.line.requests[2:], [b"#RT", READ, SET, READ, READ, RESTORE, READ])

    def prepare(self):
        self.line.requests.clear()
        self.line.responses = [STATUS, ZERO]
        monitor = m.Monitor(m.parse_target(TEST))
        return monitor, monitor.usb_test()["plan_id"]

    def test_recheck_device_status_value_and_expiry(self):
        for reply in (
            [m._frame("EE", "$RT2015328100600000")],
            [m._frame("EE", "$RT2016328000600000")],
            [m._frame("EE", "$RT2016328100610000")],
            [STATUS, ONE],
        ):
            monitor, key = self.prepare()
            self.line.responses = reply
            with self.assertRaises(ValueError):
                monitor.usb_test(key)
            with self.assertRaises(ValueError):
                monitor.usb_test(key)
            self.assertNotIn(SET, self.line.requests)
        monitor, key = self.prepare()
        self.items.return_value = [adapter(location="different-port")]
        self.line.responses = [STATUS]
        with self.assertRaises(ValueError):
            monitor.usb_test(key)
        self.assertNotIn(SET, self.line.requests)
        monitor, key = self.prepare()
        with patch.object(m.time, "monotonic", return_value=1e15), self.assertRaises(ValueError):
            monitor.usb_test(key)
        self.assertEqual(self.line.requests, [b"#RT", READ])
        self.items.return_value = [adapter(location=None, serial_number=None)]
        with self.assertRaises(ValueError):
            monitor.usb_test()
        with self.assertRaises(ValueError):
            replace(m.parse_target(TEST), cpu=False)

    def test_loss_or_drift_never_replays_or_overwrites_a_new_value(self):
        for replies, writes in (
            ([b""], [SET]),
            ([m._frame("EE", "!21")], [SET]),
            ([ACK, ZERO], [SET]),
            ([ACK, ONE, m._frame("EE", "$RD0200")], [SET]),
            ([ACK, ONE, ONE, b""], [SET, RESTORE]),
            ([ACK, ONE, ONE, ACK, ONE], [SET, RESTORE]),
        ):
            monitor, key = self.prepare()
            self.line.responses = [STATUS, ZERO, *replies]
            with self.subTest(replies=replies), self.assertRaisesRegex(RuntimeError, "恢复未确认"):
                monitor.usb_test(key)
            with self.assertRaises(ValueError):
                monitor.usb_test(key)
            self.assertEqual([x for x in self.line.requests if x.startswith(b"#W")], writes)
