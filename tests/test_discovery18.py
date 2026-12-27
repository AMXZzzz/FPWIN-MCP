"""Adapter identification and diagnostics without enumerating or contacting a real device."""

import errno
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from serial import SerialException, SerialTimeoutException

from fpwin_mcp.mewtocol import Monitor, Target, _frame, create_server, probe, serial_inventory


def port(device="COM6", **fields):
    return SimpleNamespace(device=device, **fields)


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        for path in ("serial.Serial", "fpwin_mcp.mewtocol.socket.socket"):
            self.enterContext(patch(path, side_effect=AssertionError("Unexpected transport access")))
        self.local = self.enterContext(patch("serial.tools.list_ports.comports", return_value=[]))

    def test_label_and_usb_evidence_are_independent(self):
        self.local.return_value = [
            port("COM7", description="PIDSX_PLC_USB 1.0.0.0"),
            port("COM6", description="PIDSX PLC USB-COM (COM6)", vid=0x0986, pid=0x0320),
            port("COM5", manufacturer="松下", product="USB"),
            port("COM4", manufacturer="Panasonic", description="PLC"),
            port("COM3", vid=0x0986, pid=0x0320),
            port("COM2", manufacturer="notPanasonic", description="PLC USB-COM", vid=0x0986, pid=1),
            port("COM1", product="pidsx plc usb-com"),
            port("COM0", product="PIDSX PLC USB-COM"),
            port("socket://example.org"),
        ]
        result = serial_inventory("COM6")
        self.local.assert_called_once_with()
        self.assertTrue(result["configured_present"])
        self.assertTrue(result["enumeration_ok"])
        self.assertFalse(result["opened"])
        self.assertIn("C-NET", result["note"])
        rows = result["ports"]
        self.assertEqual([r["port"] for r in rows], [f"COM{i}" for i in range(1, 8)])
        self.assertEqual(
            [r["adapter_match"] for r in rows],
            ["medium", "none", "medium", "low", "low", "high", "medium"],
        )
        self.assertEqual([r["port"] for r in rows if r["configured"]], ["COM6"])
        self.assertEqual(rows[5]["usb_id"], "0986:0320")
        self.assertEqual(rows[5]["evidence"], ["usb_0986_0320", "pidsx_plc_usb"])
        self.assertFalse(rows[2]["panasonic_label"])
        self.assertTrue(rows[3]["panasonic_label"])

    def test_windows_and_pyserial_hardware_ids_do_not_override_reported_id(self):
        self.local.return_value = [
            port("COM1", hwid=r"USB\VID_0986&PID_0320\private", description="PIDSX PLC USB-COM"),
            port("COM2", hwid=r"USB\VID_0986&PID_0320\private", vid=0x1234, pid=0x0001),
            port("/dev/ttyACM2", hwid="USB VID:PID=0986:0320 SER=private LOCATION=1-3"),
        ]
        result = serial_inventory("COM9")
        self.assertFalse(result["configured_present"])
        self.assertNotIn("private", str(result))
        self.assertNotIn("LOCATION", str(result))
        rows = {r["port"]: r for r in result["ports"]}
        self.assertEqual(rows["COM1"]["adapter_match"], "high")
        self.assertEqual(rows["COM2"]["adapter_match"], "none")
        self.assertEqual(rows["/dev/ttyACM2"]["usb_id"], "0986:0320")

    def test_serial_numbers_and_description_are_private(self):
        self.local.return_value = [
            port(
                manufacturer="Panasonic Private-1",
                product="PIDSX PLC USB-COM SN:Private-2",
                description="PIDSX PLC USB-COM Private-3",
                serial_number="PRIVATE-1",
                interface="Private-4",
            ),
            port("COM7", manufacturer="松下 序列号：Private-5", product="USB Serial Number=Private-6"),
        ]
        result = serial_inventory()
        self.assertIsNone(result["configured_present"])
        self.assertNotIn("private", str(result).lower())
        self.assertEqual(result["ports"][0]["product"], "PIDSX PLC USB-COM")

    def test_no_configured_port_is_distinct_from_enumeration_failure(self):
        self.assertFalse(serial_inventory("COM5")["configured_present"])
        self.local.side_effect = PermissionError("private")
        result = serial_inventory("COM5")
        self.assertFalse(result["enumeration_ok"])
        self.assertIsNone(result["configured_present"])
        self.assertFalse(result["opened"])
        self.assertNotIn("private", str(result))

    def test_valid_read_never_returns_data_or_changes_pending_write(self):
        for cpu in (False, True):
            monitor = Monitor(Target((100, 101), (100, 100), station=9, cpu=cpu))
            monitor.peer.words[100] = 45678
            monitor.preview(100, [1])
            pending = monitor.pending
            with patch.object(monitor, "peer", wraps=monitor.peer) as peer:
                result = probe(monitor)
            peer.assert_called_once_with(_frame(9, "#RT" if cpu else "#RDD0010000100"))
            self.assertTrue(result["responded"])
            self.assertTrue(result["protocol_reply"])
            self.assertEqual(result["reason"], "ok")
            self.assertEqual(result["method"], "cpu" if cpu else "dt")
            self.assertTrue(result["simulated"])
            self.assertNotIn("45678", str(result["target"]))
            self.assertNotIn("values", result)
            self.assertNotIn("model_code", result)
            self.assertIs(monitor.pending, pending)
        self.local.assert_not_called()

    def test_protocol_failure_categories_no_fallback(self):
        monitor = Monitor(Target((100, 100), station=2, cpu=True))
        for packet, reason in [
            (_frame(2, "!21"), "station_error"),
            (_frame(1, "$RT2015328100000000"), "wrong_station"),
            (_frame(2, "$RT2015328100000000")[:-3] + b"XX\r", "bcc_mismatch"),
            (b"unframed\r", "invalid_frame"),
            (b"", "invalid_frame"),
            (_frame(2, "$RD1234"), "invalid_reply"),
        ]:
            with self.subTest(reason=reason), patch.object(monitor, "peer", return_value=packet) as peer:
                result = probe(monitor)
                peer.assert_called_once_with(_frame(2, "#RT"))
                self.assertFalse(result["responded"])
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["protocol_reply"], reason == "station_error")
                self.assertTrue(result["action"])
                if reason == "station_error":
                    self.assertEqual(result["station_error_code"], "21")
                else:
                    self.assertNotIn("station_error_code", result)
        self.local.assert_not_called()

    def test_serial_diagnostics_hide_driver_details(self):
        target = Target((50, 66), serial_port="COM6")
        for error, reason in [
            (FileNotFoundError("private"), "port_missing"),
            (SerialException("FileNotFoundError(2, 'private')"), "port_missing"),
            (PermissionError("private"), "port_access"),
            (SerialException("PermissionError(13, 'private')"), "port_access"),
            (OSError(errno.EBUSY, "private"), "port_access"),
            (OSError("private"), "serial_io"),
            (TimeoutError("private"), "timeout"),
            (SerialTimeoutException("private"), "timeout"),
        ]:
            with (
                self.subTest(reason=reason),
                patch("fpwin_mcp.mewtocol._serial", side_effect=error) as tx,
            ):
                result = probe(Monitor(target))
                tx.assert_called_once_with(target, _frame(1, "#RDD0005000050"))
                self.assertEqual(result["reason"], reason)
                self.assertFalse(result["responded"])
                self.assertFalse(result["protocol_reply"])
                self.assertNotIn("private", str(result))
                if reason == "timeout":
                    self.assertIn("C-NET", result["action"])
                    self.assertIn("MEWTOCOL-COM", result["action"])
        self.local.assert_not_called()

    def test_fixed_network_target_never_scans_or_retries(self):
        for udp, transport in [(False, "_tcp"), (True, "_udp")]:
            target = Target((0, 5), host="127.0.0.1", port=4201, udp=udp, cpu=True)
            for error, reason in [
                (ConnectionRefusedError(), "connection_refused"),
                (ConnectionResetError(), "connection_lost"),
                (TimeoutError(), "timeout"),
                (OSError("private"), "io_error"),
            ]:
                with patch("fpwin_mcp.mewtocol." + transport, side_effect=error) as tx:
                    result = probe(Monitor(target))
                    tx.assert_called_once_with(target.host, target.port, _frame(1, "#RT"))
                    self.assertEqual(result["reason"], reason)
                    self.assertNotIn("private", str(result))
                    self.assertNotIn("C-NET", result["action"])
        self.local.assert_not_called()


class DiscoveryTools(unittest.IsolatedAsyncioTestCase):
    async def test_no_additional_tools_or_serial_write_permissions(self):
        with patch("serial.tools.list_ports.comports") as local, patch("serial.Serial") as connection:
            server = create_server(Target((100, 115), serial_port="COM6"))
            tools = await server.list_tools()
            self.assertEqual(len(tools), 8)
            self.assertIn("identify_panasonic_protocol", {t.name for t in tools})
            self.assertTrue(all(t.annotations.readOnlyHint for t in tools))
            self.assertIn("probe_mewtocol_target", {t.name for t in tools})
            self.assertIn("list_mewtocol_ports", {t.name for t in tools})
            local.assert_not_called()
            connection.assert_not_called()
        with self.assertRaises(ValueError):
            Target((100, 115), (100, 101), serial_port="COM6")
