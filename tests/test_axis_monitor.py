"""No PLC required. All test exchanges terminate in the in-memory protocol peer."""

import unittest
from contextlib import nullcontext
from unittest.mock import patch

from fpwin_mcp import axis_monitor as axis
from fpwin_mcp import mewtocol as wire


def fp0r(**kwargs):
    settings = dict(
        read_dt=(0, 1),
        cpu=True,
        axis_family="FP0R",
        read_sd=(90400, 90431),
        contacts=("R9120", "R9122", "X1", "Y10"),
    )
    return wire.Monitor(wire.Target(**(settings | kwargs)))


def xh(**kwargs):
    settings = dict(read_dt=(100, 101), cpu=True, axis_family="FP-XH", contacts=("R1", "X1", "Y10"))
    return wire.Monitor(wire.Target(**(settings | kwargs)))


class MonitorTests(unittest.TestCase):
    def test_fp0r_uses_one_double_word_and_matching_busy(self):
        monitor = fp0r()
        monitor.peer.words.update({90420: 65534, 90421: 65535})
        monitor.peer.contacts.update(R9122=True)
        sent = []
        exchange = monitor._exchange

        def record(cmd):
            self.assertTrue(monitor.lock.locked())
            sent.append(cmd)
            return exchange(cmd)

        monitor._exchange = record
        result = axis.sample(monitor, channel=2, fault="X1", done="y10")
        self.assertEqual(sent, ["#RT", "#RDD9042090421", "#RCP3R9122X0001Y0010", "#RT"])
        self.assertEqual(result["address"], "DDT90420")
        self.assertEqual(result["samples"][0]["position"], -2)
        self.assertEqual(result["samples"][0]["feedback"], {"busy": True, "fault": False, "done": False})
        self.assertFalse(result["atomic"])
        self.assertEqual(result["transport"], "simulation")

    def test_absent_busy_is_not_false(self):
        result = axis.sample(fp0r(), channel=1)
        self.assertFalse(result["busy_sampled"])
        self.assertEqual(result["points"], {})
        self.assertEqual(result["samples"][0]["feedback"], {})

    def test_xh_only_reads_explicit_mirror(self):
        monitor = xh()
        monitor.peer.words.update({100: 0x0012, 101: 0x1234})
        monitor.peer.contacts.update(R0001=True)
        result = axis.sample(monitor, position_dt=100, busy="R1")
        self.assertEqual(result["points"], {"busy": "R1"})
        self.assertEqual(result["words"], ["DT100", "DT101"])
        self.assertEqual(result["samples"][0]["position"], 0x12340012)
        self.assertEqual(result["samples"][0]["feedback"], {"busy": True})
        self.assertEqual(result["source"], "user_supplied_f384_mirror")

    def test_denied_parameters_never_open_session(self):
        cases = [
            (fp0r(), {}),
            (fp0r(), dict(channel=0, position_dt=0)),
            (fp0r(), dict(channel=0, busy="R9122")),
            (fp0r(), dict(channel=1, busy="R9121")),
            (fp0r(), dict(channel=0, done="X1", fault="R50")),
            (fp0r(), dict(channel=0, done="X1", fault="x001")),
            (fp0r(), dict(channel=0, fault="SD90401")),
            (fp0r(), dict(channel=4)),
            (fp0r(read_sd=(90400, 90400)), dict(channel=0)),
            (xh(), {}),
            (xh(), dict(position_dt=101)),
            (xh(), dict(position_dt=100, channel=0)),
            (xh(), dict(position_dt=100, samples=True)),
            (xh(), dict(position_dt=100, samples=20, interval_ms=1000)),
            (xh(read_sd=(101, 102)), dict(position_dt=100)),
            (xh(read_dt=(32764, 32765)), dict(position_dt=32764)),
        ]
        with patch.object(axis, "session") as session:
            for monitor, kwargs in cases:
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    axis.sample(monitor, **kwargs)
            session.assert_not_called()

    def test_sampling_changes_and_signed_wrap(self):
        monitor = xh()
        values = iter([0x7FFFFFFE, 0x7FFFFFFF, 0x80000000, 0x80000000, 0x80000002])
        exchange = monitor._exchange

        def reply(cmd):
            if cmd.startswith("#RDD"):
                value = next(values)
                monitor.peer.words.update({100: value & 65535, 101: value >> 16})
            return exchange(cmd)

        monitor._exchange = reply
        with patch.object(axis.time, "sleep") as sleep:
            rows = axis.sample(monitor, position_dt=100, samples=5)["samples"]
            self.assertEqual(sleep.call_count, 4)
        self.assertEqual([r["delta"] for r in rows], [None, 1, None, 0, 2])
        self.assertEqual(
            [r["counter_change"] for r in rows],
            ["first", "changed", "ambiguous_jump", "unchanged", "changed"],
        )

    def test_reject_cpu_change_and_release_lock(self):
        monitor = xh()
        with (
            patch.object(axis, "status", side_effect=[dict(mode="RUN"), dict(mode="PROG")]),
            self.assertRaises(ValueError),
        ):
            axis.sample(monitor, position_dt=100)
        self.assertFalse(monitor.lock.locked())

    def test_serial_connection_is_reused_and_closed_on_error(self):
        # The configured COM name is never opened. Fail on any unmocked transport.
        monitor = xh(serial_port="COM99")
        channel = object()
        peer = wire._Simulator(1)

        def exchange(port, packet, timeout):
            self.assertIs(port, channel)
            return peer(packet)

        with (
            patch.object(wire, "_serial_connection", return_value=nullcontext(channel)) as connect,
            patch.object(wire, "_serial", side_effect=AssertionError("unexpected transport")),
            patch.object(wire, "_serial_packet", side_effect=exchange) as packet,
            patch.object(axis.time, "sleep"),
        ):
            axis.sample(monitor, position_dt=100, samples=2)
            self.assertIsNone(monitor._channel)
            connect.assert_called_once()
            self.assertEqual(packet.call_count, 4)
            packet.side_effect = ValueError("mock reply")
            with self.assertRaisesRegex(ValueError, "mock reply"):
                axis.sample(monitor, position_dt=100)
        self.assertIsNone(monitor._channel)
        self.assertFalse(monitor.lock.locked())


class RegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_opt_in_read_only(self):
        plain = wire.create_server(wire.Target(read_dt=(100, 101), cpu=True))
        self.assertNotIn("monitor_axis_status", {t.name for t in await plain.list_tools()})
        target = wire.parse_target(
            ["--simulate", "--cpu", "--axis-family", "FP-XH", "--read-dt", "100:101"]
        )
        app = wire.create_server(target)
        tools = {t.name: t.annotations for t in await app.list_tools()}
        self.assertTrue(tools["monitor_axis_status"].readOnlyHint)
        _, result = await app.call_tool("monitor_axis_status", dict(position_dt=100))
        self.assertEqual(result["samples"][0]["position"], 0)
