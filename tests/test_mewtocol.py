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

from fpwin_mcp import __version__
from fpwin_mcp.mewtocol import Monitor, Target, _frame, _parse, parse_target

ROOT = Path(__file__).resolve().parents[1]
READ = b"%01#RDD001000010154\r"
ZERO = b"%01$RD0000000016\r"
WORDS = b"%01$RD3412FEFF11\r"
WRITE = b"%01#WDD00100001013412FEFF56\r"
ACK = b"%01$WD13\r"
VALUES = [4660, 65534]


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.m = Monitor(Target((100, 115), (100, 107)))

    def test_packets(self):
        self.assertEqual(_frame(1, "#RDD0010000101"), READ)
        self.assertEqual(_frame(1, "#WDD00100001013412FEFF"), WRITE)
        self.assertEqual(_parse(1, ACK), "$WD")
        for packet in (
            b"",
            b"%01$RD3412FEFF**\r",
            b"%01$RD3412FEFF10\r",
            WORDS[:-1],
            WORDS + WORDS,
            _frame(2, "$WD"),
            _frame(1, "!21"),
        ):
            with self.subTest(packet=packet), self.assertRaises(ValueError):
                _parse(1, packet)

    def test_cli_requires_explicit_target_and_limits(self):
        self.assertIsNone(parse_target(["--simulate"]).write_dt)
        args = ["--host", "127.0.0.1", "--port", "9999", "--station", "2", "--read-dt", "100:115"]
        self.assertEqual(parse_target(args), Target((100, 115), None, 2, "127.0.0.1", 9999))
        for values in (
            [],
            ["--host", "127.0.0.1"],
            args + ["--write-dt", "99:100"],
            args + ["--station", "0"],
            args + ["--host", "localhost"],
            args + ["--host", "224.0.0.1"],
            args + ["--read-dt", "100:99"],
            ["--simulate", "--port", "9999"],
        ):
            with (
                self.subTest(values=values),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                parse_target(values)

    def test_no_connection_until_in_range(self):
        with patch("fpwin_mcp.mewtocol.socket.socket") as network:
            m = Monitor(Target((100, 115), None, 1, "127.0.0.1", 2001))
            self.assertIsNone(m.target.info()["write_dt"])
            with self.assertRaises(ValueError):
                m.preview(100, [1])
            for start, count in [(True, 1), (100, 0), (99, 2), (115, 2), (100, 17)]:
                with self.assertRaises(ValueError):
                    m.read(start, count)
            for start, values in [
                (107, [1, 2]),
                (100, [1] * 9),
                (100, [True]),
                (100, [-1]),
                (100, [65536]),
            ]:
                with self.assertRaises(ValueError):
                    self.m.preview(start, values)
            self.assertEqual(self.m.read(100, 16)["values"], [0] * 16)
            network.assert_not_called()

    def test_snapshot_expiry_and_stale_or_different_plan(self):
        key = self.m.preview(100, VALUES)["plan_id"]
        self.m.peer.words[101] = 5
        with self.assertRaisesRegex(ValueError, "已变动"):
            self.m.apply(key, 100, VALUES)
        self.assertEqual(self.m.read(100, 2)["values"], [0, 5])
        with self.assertRaisesRegex(ValueError, "计划无效"):
            self.m.apply(key, 100, VALUES)
        key = self.m.preview(100, VALUES)["plan_id"]
        with self.assertRaises(ValueError):
            self.m.apply(key, 100, [0])
        with patch("fpwin_mcp.mewtocol.time.monotonic", side_effect=[100, 160]):
            key = self.m.preview(100, VALUES)["plan_id"]
            with self.assertRaisesRegex(ValueError, "过期"):
                self.m.apply(key, 100, VALUES)
        self.assertEqual(self.m.read(100, 2)["values"], [0, 5])

    def test_sampling_with_change_and_time_limits(self):
        def update(seconds):
            self.m.peer.words[100] = 42

        with patch("fpwin_mcp.mewtocol.time.sleep", side_effect=update):
            result = self.m.sample(100, 2, 3, 100)
            self.assertEqual([r["changed_dt"] for r in result["samples"]], [[], [100], []])
        for n, ms in [(0, 0), (2, 1), (6, 3000), (21, 100)]:
            with self.assertRaises(ValueError):
                self.m.sample(100, 1, n, ms)

    def test_readback_mismatch_and_malformed_response(self):
        with patch.object(
            self.m, "_exchange", side_effect=["$RD00000000", "$RD00000000", "$WD", "$RD01000200"]
        ):
            key = self.m.preview(100, VALUES)["plan_id"]
            result = self.m.apply(key, 100, VALUES)
            self.assertTrue(result["acknowledged"])
            self.assertFalse(result["verified"])
            self.assertEqual(result["actual"], [1, 2])
        for text in ["$RD0000", "$WD", "$RDZZZZFFFF"]:
            with patch.object(self.m, "_exchange", return_value=text), self.assertRaises(ValueError):
                self.m.read(100, 2)

    def test_no_retry_on_lost_write_reply(self):
        with patch.object(
            self.m, "_exchange", side_effect=["$RD00000000", "$RD00000000", TimeoutError()]
        ) as peer:
            key = self.m.preview(100, VALUES)["plan_id"]
            with self.assertRaisesRegex(RuntimeError, "结果未确认"):
                self.m.apply(key, 100, VALUES)
            with self.assertRaises(ValueError):
                self.m.apply(key, 100, VALUES)
            self.assertEqual(peer.call_count, 3)

    def test_loopback_independent_peer(self):
        def replies(listener):
            for expected, answer in [(READ, ZERO), (READ, ZERO), (WRITE, ACK), (READ, WORDS)]:
                with listener.accept()[0] as conn:
                    conn.settimeout(3)
                    data = b""
                    while not data.endswith(b"\r"):
                        part = conn.recv(120)
                        self.assertTrue(part)
                        data += part
                    self.assertEqual(data, expected)
                    conn.sendall(answer[:4])
                    conn.sendall(answer[4:])

        with (
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(3)
            task = pool.submit(replies, listener)
            m = Monitor(Target((100, 101), (100, 101), 1, *listener.getsockname()))
            result = m.preview(100, VALUES)
            self.assertEqual(result["before"], [0, 0])
            self.assertTrue(m.apply(result["plan_id"], 100, VALUES)["verified"])
            task.result(timeout=4)

    def test_incomplete_and_oversized_reply(self):
        for chunks in [[b"xx", b""], [b"x" * 119], [b"%", b"01$R", b"D3412FEFF11\r"]]:
            with patch("fpwin_mcp.mewtocol.socket.socket") as network:
                m = Monitor(Target((100, 101), None, 1, "127.0.0.1", 2001))
                network.return_value.__enter__.return_value.recv.side_effect = chunks
                if len(chunks) == 3:
                    self.assertEqual(m.read(100, 2)["int16"], [4660, -2])
                else:
                    with self.assertRaises(ValueError):
                        m.read(100, 2)


class SimulatorTools(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_simulator(self):
        for write in [False, True]:
            args = ["-B", "-X", "utf8", "-m", "fpwin_mcp.mewtocol", "--simulate"]
            if write:
                args.extend(["--write-dt", "100:101"])
            config = StdioServerParameters(command=sys.executable, args=args, cwd=ROOT)
            async with stdio_client(config) as io, ClientSession(*io) as client:
                init = await client.initialize()
                self.assertEqual(init.serverInfo.version, __version__)
                self.assertEqual(init.serverInfo.name, "fpwin-mewtocol")
                names = {t.name for t in (await client.list_tools()).tools}
                self.assertEqual(len(names), 10 if write else 8)
                self.assertIn("identify_panasonic_protocol", names)
                self.assertEqual("apply_mewtocol_write" in names, write)
                status = (await client.call_tool("get_mewtocol_status", {})).structuredContent
                self.assertEqual(status["mode"], "simulation")
                bad = await client.call_tool("read_mewtocol_dt", dict(start="100"))
                self.assertTrue(bad.isError)
                if write:
                    inputs = dict(start=100, values=VALUES)
                    plan = (await client.call_tool("preview_mewtocol_write", inputs)).structuredContent
                    args = inputs | dict(plan_id=plan["plan_id"])
                    out = (await client.call_tool("apply_mewtocol_write", args)).structuredContent
                    self.assertTrue(out["verified"])
                    self.assertTrue((await client.call_tool("apply_mewtocol_write", args)).isError)
                    sampled = await client.call_tool(
                        "monitor_mewtocol_dt", dict(start=100, count=2, samples=2, interval_ms=100)
                    )
                    self.assertEqual(sampled.structuredContent["samples"][-1]["values"], VALUES)
