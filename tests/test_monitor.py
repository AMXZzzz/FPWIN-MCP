"""Protocol examples, isolated transport peers and public tools, never physical hardware."""

import contextlib
import io
import socket
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fpwin_mcp.mewtocol import Monitor, Target, parse_target

POINTS = ("X0", "Y10", "R12F")
OPTIONS = dict(contacts=POINTS, cpu=True, read_sd=(90000, 90015))
SERIAL = [
    "--serial",
    "COM4",
    "--station",
    "1",
    "--baudrate",
    "9600",
    "--data-bits",
    "7",
    "--parity",
    "E",
    "--stop-bits",
    "2",
    "--read-dt",
    "100:115",
    "--cpu",
]
ROOT = Path(__file__).resolve().parents[1]


class MonitorTests(unittest.TestCase):
    def test_bounded_trigger_and_post_samples(self):
        m = Monitor(Target((100, 102), **OPTIONS))

        def tick(_):
            word = m.peer.words.get(100, 0) + 1
            m.peer.words[100] = word
            m.peer.contacts["X0000"] = word >= 2

        with patch("time.sleep", side_effect=tick):
            result = m.trend(
                ["DT100", "x0"],
                10,
                100,
                True,
                stop_when={"x0": True, "DT100": 2},
                stop_on_change=["DT100"],
                post_samples=2,
            )
            self.assertEqual(result["trigger"]["sample"], 3)
            self.assertFalse(result["trigger"]["plc_paused"])
            self.assertEqual(result["trigger"]["post_captured"], 2)
            self.assertEqual(len(result["csv"].splitlines()), 6)
            self.assertEqual(result["summary"]["DT100"]["last"], 4)
            clipped = m.trend(["DT100"], 2, 100, stop_when={"dt100": 5}, post_samples=1)
            self.assertEqual(clipped["trigger"]["post_captured"], 0)
            missed = m.trend(["X0"], 3, 100, stop_on_change=["X0"])
            self.assertIsNone(missed["trigger"]["sample"])
            self.assertEqual(len(missed["samples"]), 3)

    def test_invalid_triggers_send_nothing(self):
        m = Monitor(Target((100, 102), **OPTIONS))
        with patch.object(m, "_exchange", side_effect=AssertionError):
            for args in (
                dict(stop_when={"DT100": True}),
                dict(stop_when={"X0": 1}),
                dict(stop_when={"DT101": 0}),
                dict(stop_on_change=["R0"]),
                dict(stop_when={}),
                dict(stop_on_change=["X0", "x0"]),
                dict(post_samples=1),
                dict(stop_when={"X0": False}, post_samples=3),
            ):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    m.trend(["X0", "DT100"], **args)
        self.assertEqual(len(m.trend(["X0"], 3, 100, stop_when={"X0": False})["samples"]), 1)

    def test_range_and_trend(self):
        m = Monitor(Target((100, 1123), **OPTIONS))
        m.peer.words.update({100: 65535, 116: 23, 1123: 1, 90001: 7})
        out = m.read_range(100, 1024)
        self.assertEqual(out["frames"], 64)
        self.assertEqual([out["int16"][i] for i in (0, 16, -1)], [-1, 23, 1])

        def change(_):
            m.peer.words[100] = 2
            m.peer.contacts["X0000"] = True

        with (
            patch("time.sleep", side_effect=change),
            patch.object(m, "_exchange", wraps=m._exchange) as exchange,
        ):
            r = m.trend(["X0", "DT101", "SD90001", "DT100", "DT116"], 2, 100, True)
        self.assertEqual(r["frames_per_sample"], 4)
        self.assertEqual(exchange.call_count, 8)
        self.assertFalse(r["atomic"])
        self.assertIn("X0,DT101,SD90001,DT100,DT116", r["csv"])
        self.assertEqual(r["samples"][1]["changed"], ["X0", "DT100"])
        self.assertEqual(r["summary"]["DT100"], dict(min=2, max=65535, last=2, changes=1))

    def test_range_and_trend_preflight(self):
        m = Monitor(Target((100, 132), **OPTIONS))
        with patch.object(m, "_exchange") as exchange:
            for fn in (
                lambda: m.read_range(100, 34),
                lambda: m.read_range(100, 1, "other"),
                lambda: m.trend(["DT100", "X00", "X0"]),
                lambda: m.trend(["DT100", "Y0"]),
                lambda: m.trend(["DT100", "SD1"]),
                lambda: m.trend(["DT100", "dt100"]),
                lambda: m.trend(["DT" + str(i) for i in range(100, 133, 2)], 20, 100),
            ):
                with self.assertRaises(ValueError):
                    fn()
            exchange.assert_not_called()
        with patch.object(m, "_exchange", side_effect=["$RD" + "0000" * 16, "bad"]) as exchange:
            with self.assertRaises(ValueError):
                m.read_range(100, 33)
            self.assertEqual(exchange.call_count, 2)

    def test_protocol_vectors(self):
        m = Monitor(Target((100, 115), **OPTIONS))
        with patch.object(
            m,
            "peer",
            side_effect=[
                b"%01$RC120\r",
                b"%01$RC10121\r",
                b"%01$RT20153281000134120D\r",
                b"%01$RD0100FFFF17\r",
            ],
        ) as peer:
            self.assertEqual(m.contacts(["X0"])["samples"][0]["values"], {"X0": True})
            self.assertEqual(
                m.contacts(list(POINTS))["samples"][0]["values"],
                {"X0": True, "Y10": False, "R12F": True},
            )
            state = m.cpu_status()
            self.assertTrue(state["remote"])
            self.assertEqual(state["mode"], "RUN")
            self.assertEqual(state["self_diagnostic_code"], 0x1234)
            self.assertEqual(state["errors"], ["self_diagnosis"])
            self.assertEqual(
                m.sample(90000, 2, 1, 100, special=True)["samples"][0]["values"], [1, 65535]
            )
            self.assertEqual(
                [c.args[0] for c in peer.call_args_list],
                [
                    b"%01#RCSX00001D\r",
                    b"%01#RCP3X0000Y0010R012F52\r",
                    b"%01#RT01\r",
                    b"%01#RDD900009000154\r",
                ],
            )

    def test_allowed_no_traffic_and_cli(self):
        target = parse_target(SERIAL)
        self.assertEqual(target.mode, "serial")
        self.assertEqual(target.info()["serial"]["parity"], "E")
        with patch("serial.Serial") as connection:
            m = Monitor(target)
            for f in (
                lambda: m.preview(100, [1]),
                lambda: m.contacts(["X0"]),
                lambda: m.sample(90000, 1, 1, 100, special=True),
            ):
                with self.assertRaises(ValueError):
                    f()
            connection.assert_not_called()
        for args in (
            SERIAL + ["--udp"],
            SERIAL + ["--write-dt", "100:101"],
            SERIAL + ["--serial", "socket://localhost:1000"],
            SERIAL + ["--contacts", "X0", "X00"],
            ["--simulate", "--contacts", "Y2Z"],
            [
                "--simulate",
                "--read-sd",
                "90000:90002",
                "--read-dt",
                "89999:90001",
                "--write-dt",
                "90000:90001",
            ],
            [
                "--host",
                "127.0.0.1",
                "--port",
                "4000",
                "--udp",
                "--station",
                "1",
                "--read-dt",
                "1:2",
                "--write-dt",
                "1:2",
            ],
        ):
            with (
                contextlib.redirect_stderr(io.StringIO()),
                self.subTest(args=args),
                self.assertRaises(SystemExit),
            ):
                parse_target(args)
        with patch("fpwin_mcp.mewtocol.socket.socket") as sock:
            m = Monitor(Target((100, 101), host="127.0.0.1", port=4000, udp=True, contacts=POINTS))
            for f in [
                m.cpu_status,
                lambda: m.contacts(["R0"]),
                lambda: m.contacts(["Y10", "Y010"]),
                lambda: m.contacts(["X0"], 21),
            ]:
                with self.assertRaises(ValueError):
                    f()
            sock.assert_not_called()

    def test_serial_bytes_deadline_and_close(self):
        m = Monitor(parse_target(SERIAL))
        with patch("serial.Serial") as port:
            conn = port.return_value.__enter__.return_value
            conn.write.side_effect = len
            conn.read.side_effect = [bytes([x]) for x in b"%01$RT20153281000134120D\r"]
            self.assertEqual(m.cpu_status()["mode"], "RUN")
            self.assertEqual(port.call_args.kwargs["bytesize"], 7)
            self.assertEqual(port.call_args.kwargs["baudrate"], 9600)
            conn.write.assert_called_once_with(b"%01#RT01\r")
            conn.read.side_effect = [b"%", b""]
            with self.assertRaises(TimeoutError):
                m.cpu_status()
            self.assertEqual(port.return_value.__exit__.call_count, 2)

    def test_udp_local_peer(self):
        def reply(listener):
            packet, addr = listener.recvfrom(128)
            self.assertEqual(packet, b"%01#RCP3X0000Y0010R012F52\r")
            listener.sendto(b"%01$RC10121\r", addr)

        with (
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(3)
            task = pool.submit(reply, sock)
            m = Monitor(
                Target((100, 115), host="127.0.0.1", port=sock.getsockname()[1], udp=True, **OPTIONS)
            )
            result = m.contacts(list(POINTS))
            self.assertEqual(result["target"]["mode"], "udp")
            self.assertTrue(result["samples"][0]["values"]["X0"])
            task.result(timeout=4)

    def test_sample_and_invalid_replies(self):
        m = Monitor(Target((100, 115), **OPTIONS))

        def change(seconds):
            m.peer.contacts["R012F"] = True

        with patch("fpwin_mcp.mewtocol.time.sleep", side_effect=change):
            rows = m.contacts(list(POINTS), 2, 100)["samples"]
        self.assertEqual(rows[1]["changed"], ["R12F"])
        for invalid in ("$RC00", "$RCX", "$RT", "$RC1Z"):
            with patch.object(m, "_exchange", return_value=invalid), self.assertRaises(ValueError):
                m.contacts(["Y10"])
        with patch.object(m, "_exchange", return_value="$RT123"), self.assertRaises(ValueError):
            m.cpu_status()
        with self.assertRaises(ValueError):
            m.sample(90015, 2, 1, 100, special=True)


class MonitorStdio(unittest.IsolatedAsyncioTestCase):
    async def test_readonly_simulated_tools(self):
        args = [
            "-B",
            "-X",
            "utf8",
            "-m",
            "fpwin_mcp.mewtocol",
            "--simulate",
            "--cpu",
            "--contacts",
            *POINTS,
            "--read-sd",
            "90000:90015",
        ]
        config = StdioServerParameters(command=sys.executable, args=args, cwd=ROOT)
        async with stdio_client(config) as stream, ClientSession(*stream) as client:
            await client.initialize()
            methods = (await client.list_tools()).tools
            self.assertEqual(len(methods), 11)
            self.assertTrue(all(t.annotations.readOnlyHint for t in methods))
            for name, params in [
                ("probe_mewtocol_target", {}),
                ("read_mewtocol_range", dict(start=100, count=2)),
                (
                    "monitor_mewtocol_points",
                    dict(points=["X0", "DT100", "SD90000"], samples=1, include_csv=True),
                ),
                ("read_mewtocol_cpu", {}),
                ("monitor_mewtocol_contacts", dict(points=list(POINTS))),
                ("monitor_mewtocol_sd", dict(start=90000)),
            ]:
                response = await client.call_tool(name, params)
                self.assertFalse(response.isError)
                self.assertEqual(response.structuredContent["target"]["mode"], "simulation")
