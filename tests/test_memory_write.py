"""Exercise the wire protocol only with a private in-memory peer and disconnected serial queue."""

import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fpwin_mcp import mewtocol as m
from fpwin_mcp.ladder_watch import ladder, variables
from fpwin_mcp.memory_write import Memory
from tests.test_dt_snapshot import Buffered
from tests.test_mewtocol_usb import CPU, adapter
from tests.test_mixed_watch import mapping, timer

SIM = (
    "--simulate --read-dt 10:17 --write-dt 10:16 --read-sd 90010:90014 "
    "--simulate-write-sd 90010:90012 --watch --contacts X0 Y0 R0 L2F T300 C20 "
    "--simulate-write-contacts X0 Y0 R0 L2F T300 C20"
).split()
PROG = "$RT2016328000600000"
RUN = "$RT2016328100600000"


class ExternalSessionTests(unittest.TestCase):
    def test_module_entry_point_uses_its_own_in_memory_peer(self):
        import asyncio

        from examples.verify_v023_dev2 import client

        async def exercise():
            async with client("fpwin_mcp.mewtocol", *SIM) as (_, call):
                writes = [dict(address="R0", type="BOOL", value=True)]
                plan = await call("preview_mewtocol_memory", writes=writes)
                result = await call("apply_mewtocol_memory", writes=writes, plan_id=plan["plan_id"])
                self.assertTrue(result["simulation"] and result["verified"])
                self.assertEqual(result["actual"], {"R0000": True})

        asyncio.run(exercise())


def bit(address, value=True):
    return dict(address=address, type="BOOL", value=value)


def word(address, value, kind="UINT"):
    return dict(address=address, type=kind, value=value)


class MemoryTests(unittest.IsolatedAsyncioTestCase):
    def test_aux_frames_and_inline_k0_evidence(self):
        m2 = m.Monitor(
            m.parse_target(
                (
                    "--simulate --watch --read-aux SV300 EV300 I0 I1 I7 "
                    "--simulate-write-aux SV300 EV300 I0 I1 I7 --contacts T300 X0 Y0"
                ).split()
            )
        )
        tx = Memory(m2)
        changes = [word("EV300", 25), word("I0", -1, "INT"), word("I1", 2), word("I7", 42)]
        tx.apply(changes, tx.preview(changes)["plan_id"])
        with patch.object(m2, "_exchange", wraps=m2._exchange) as send:
            result = m2.trend(["SV300", "EV300", "I0", "I1", "I7"], 1)
            self.assertEqual(
                [x.args[0] for x in send.call_args_list],
                ["#RS03000300", "#RK03000300", "#RDIX000000000", "#RDIY000000000"],
            )
        self.assertEqual(result["samples"][0]["values"], dict(SV300=0, EV300=25, I0=65535, I1=2, I7=42))
        self.assertEqual(variables(m2, {"index": ["I0", "INT"]})["samples"][0]["variables"]["index"], -1)
        row = ladder(m2, mapping(["X0", timer()]), include_operands=True)["samples"][0]["elements"][0]
        self.assertEqual(row["timer_words"], dict(set_value=0, elapsed_value=25))
        self.assertIs(row["sample_done"], False)
        with self.assertRaises(ValueError):
            m2.trend(["EV301"], 1)
        with self.assertRaises(ValueError):
            m.Target((0, 0), host="127.0.0.1", port=12000, read_aux=("I7",))
        for cmd in ("#RK03000300", "#RS00000000", "#RDIX000000000"):
            self.assertEqual(m._read_shape(cmd, 118)[1], 1)

    def test_ladder_trigger_only_stops_sampling(self):
        trigger = dict(row=1, column=10, field="sample_condition", equals=True)
        self.m.peer.contacts["X0000"] = True
        with patch("fpwin_mcp.mewtocol.time.sleep"):
            view = ladder(self.m, mapping(["X0"]), samples=5, stop_at=trigger, post_samples=1)
        self.assertEqual(len(view["samples"]), 2)
        self.assertEqual(view["trigger"]["sample"], 1)
        self.assertFalse(view["trigger"]["plc_paused"])
        with (
            patch.object(self.m, "_exchange", side_effect=AssertionError),
            self.assertRaises(ValueError),
        ):
            ladder(self.m, mapping(["X0"]), stop_at=trigger | dict(column=5))
        # Unknown conditions never match a false predicate.
        view = ladder(self.m, mapping(["T17"]), stop_at=trigger | dict(equals=False))
        self.assertFalse(view["trigger"]["matched"])

    def setUp(self):
        self.m = m.Monitor(m.parse_target(SIM))
        self.tx = Memory(self.m)
        self.writes = [bit(p) for p in self.m.target.contacts] + [
            word("DT10", -100000, "DINT"),
            word("DT12", 1.25, "REAL"),
            word("SD90010", 65535),
        ]
        for name in ("_tcp", "_udp", "_serial_connection"):
            self.enterContext(patch.object(m, name, side_effect=AssertionError))

    def test_mixed_transaction_and_undo(self):
        calls = []
        old = self.m._exchange

        def record(command):
            calls.append(command)
            return old(command)

        self.m._exchange = record
        preview = self.tx.preview(self.writes)
        self.assertEqual(self.m.peer.words, {})
        self.assertEqual(self.m.peer.contacts, {})
        result = self.tx.apply(self.writes, preview["plan_id"])
        self.assertTrue(result["verified"])
        self.assertTrue(result["simulation"])
        self.assertEqual([cmd for cmd in calls if cmd.startswith("#WC")], ["#WCP3L002F1R00001Y00001"])
        self.assertIn("#RCP6C0020L002FR0000T0300X0000Y0000", calls)
        fields = {row["address"]: [row["address"], row["type"]] for row in self.writes}
        self.assertEqual(
            variables(self.m, fields)["samples"][0]["variables"],
            {w["address"]: w["value"] for w in self.writes},
        )
        undo = result["undo_writes"]
        restored = self.tx.apply(undo, self.tx.preview(undo)["plan_id"])
        self.assertTrue(restored["verified"])
        self.assertFalse(any(restored["actual"].values()))

    def test_ladder_inline_and_separate_timer(self):
        w = mapping(["X0", timer()])
        self.assertEqual(w["logic"][1]["done"], "T300")
        self.m.peer.contacts["X0000"] = True
        first = ladder(self.m, w)["samples"][0]
        self.assertTrue(first["elements"][0]["sample_condition"])
        self.assertFalse(first["elements"][0]["sample_done"])
        self.assertFalse(first["cells"][-1]["sample_condition"])
        self.m.peer.contacts["T0300"] = True
        for table in (w, mapping(["T300"])):
            self.assertTrue(ladder(self.m, table)["samples"][0]["cells"][-1]["sample_condition"])
        partial = m.Monitor(m.Target((0, 0), contacts=("Y0",)))
        sample = ladder(partial, w)
        self.assertIn("T300", sample["not_sampled"])
        self.assertIsNone(sample["samples"][0]["cells"][-1]["sample_condition"])

    def test_reject_overlap_invalid_values_and_aliases_before_read(self):
        cases = [
            [bit("R0"), bit("R00")],
            [bit("T300"), bit("T0300")],
            [bit("X1")],
            [bit("R0", 1)],
            [word("DT10", -1, "DINT"), word("DT11", 1)],
            [word("DT16", 10, "DINT")],
            [word("SD90013", 1)],
            [word("DT12", True)],
            [word("DT12", 1 << 16)],
            [word("DT12", float("inf"), "REAL")],
            [word("SD90010", -1)],
            [bit("CA")],
            [bit("T300F")],
            [word("DT10", 1, "BOOL")],
        ]
        with patch.object(self.m, "_exchange", side_effect=AssertionError):
            for writes in cases:
                with self.subTest(writes=writes), self.assertRaises(ValueError):
                    self.tx.preview(writes)
        for pts in [("T0", "T0000"), ("C1", "C01"), ("T00A",), ("C10000",)]:
            with self.assertRaises(ValueError):
                m.Target((0, 0), contacts=pts)

    def test_drift_plan_reuse_and_values(self):
        rows = [bit("X0")]
        info = self.tx.preview(rows)
        info["before"]["X0000"] = True
        self.m.peer.contacts["X0000"] = True
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.tx.apply(rows, info["plan_id"])
        self.m.peer.contacts.clear()
        info = self.tx.preview(rows)
        with self.assertRaises(ValueError):
            self.tx.apply([bit("Y0")], info["plan_id"])
        info = self.tx.preview(rows)
        with (
            patch("fpwin_mcp.memory_write.time.monotonic", return_value=1e30),
            self.assertRaises(ValueError),
        ):
            self.tx.apply(rows, info["plan_id"])

    def test_partial_failure_rolls_back_simulator(self):
        key = self.tx.preview(self.writes)["plan_id"]
        previous = self.m._exchange

        def fail(command):
            if command.startswith("#WCP"):
                raise TimeoutError
            return previous(command)

        with (
            patch.object(self.m, "_exchange", side_effect=fail),
            self.assertRaisesRegex(ValueError, "回滚"),
        ):
            self.tx.apply(self.writes, key)
        self.assertFalse(self.m.peer.contacts)
        self.assertFalse(self.m.peer.words)

    async def test_tools(self):
        for args in (
            "--simulate".split(),
            "--host 127.0.0.1 --port 10012 --station 1 --read-dt 1:2".split(),
        ):
            names = {t.name for t in await m.create_server(m.parse_target(args)).list_tools()}
            self.assertNotIn("preview_mewtocol_memory", names)
        app = m.create_server(self.m.target)
        preview = (await app.call_tool("preview_mewtocol_memory", dict(writes=self.writes)))[1]
        result = (
            await app.call_tool(
                "apply_mewtocol_memory", dict(writes=self.writes, plan_id=preview["plan_id"])
            )
        )[1]
        self.assertTrue(result["verified"])


class SerialBench(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.line = Buffered()
        serial = self.enterContext(patch("serial.Serial"))
        serial.return_value.__enter__.return_value = self.line
        self.ports = self.enterContext(
            patch("serial.tools.list_ports.comports", return_value=[adapter()])
        )
        self.cli = [
            *CPU,
            "--backup-dir",
            str(self.folder),
            "--contacts",
            "R0",
            "R1",
            "X0",
            "Y0",
            "R900A",
            "--usb-write-r",
            "R0",
            "R1",
        ]
        self.m = m.Monitor(m.parse_target(self.cli))
        self.tx = Memory(self.m)
        self.writes = [bit("R0"), bit("R1", False)]

    def queue(self, *replies):
        self.line.responses.extend(m._frame("EE", r) for r in replies)

    async def test_dedicated_rights(self):
        tools = {t.name for t in await m.create_server(self.m.target).list_tools()}
        self.assertIn("preview_mewtocol_relay_restore", tools)
        self.assertNotIn("preview_mewtocol_write", tools)
        for target in ["X0", "Y0", "R900A", "R2", "R00"]:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                m.parse_target([*self.cli, target])
        for extra in [
            ["--simulate-write-sd", "100:102"],
            ["--simulate-write-contacts", "R0"],
            ["--station", "1"],
            ["--mode-control"],
        ]:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                m.parse_target(self.cli + extra)
        for writes in [[bit("X0")], [bit("Y0")], [bit("R900A")], [word("DT0", 1)]]:
            with self.assertRaises(ValueError):
                self.tx.preview(writes)
        self.assertFalse(self.line.requests)

    def test_backup_write_verify_and_restore(self):
        self.queue(PROG, "$RC01", "$RC01", PROG, "$RC01", PROG, "$WC", "$RC10", PROG)
        plan = self.tx.preview(self.writes)
        self.assertEqual(len(list(self.folder.glob("relays-*.json"))), 1)
        result = self.tx.apply(self.writes, plan["plan_id"])
        self.assertTrue(result["verified"])
        self.assertEqual(result["rollback_id"], plan["rollback_id"])
        self.assertEqual(self.line.requests.count(b"#WCP2R00001R00010"), 1)
        self.assertIn(b"#RCP2R0000R0001", self.line.requests)
        self.queue(PROG, "$RC10", "$RC10", PROG, "$RC10", PROG, "$WC", "$RC01", PROG)
        restore = self.tx.preview(restore=result["rollback_id"])
        result = self.tx.apply(restore["writes"], restore["plan_id"])
        self.assertTrue(result["verified"])
        self.assertEqual(self.line.requests.count(b"#WCP2R00000R00011"), 1)
        self.assertFalse(self.line.responses)

    def test_error_does_not_retry(self):
        self.queue(PROG, "$RC01", "$RC01", PROG, "$RC01", PROG, "!63")
        plan = self.tx.preview(self.writes)
        with self.assertRaisesRegex(RuntimeError, "禁止重试"):
            self.tx.apply(self.writes, plan["plan_id"])
        with self.assertRaises(ValueError):
            self.tx.apply(self.writes, plan["plan_id"])
        self.assertEqual(sum(r.startswith(b"#W") for r in self.line.requests), 1)

    def test_changed_port_run_or_changed_image_blocks_write(self):
        self.queue(RUN)
        with self.assertRaises(ValueError):
            self.tx.preview(self.writes)
        for change in ("port", "cpu", "contact", "backup"):
            self.ports.return_value = [adapter()]
            self.queue(PROG, "$RC01", "$RC01")
            key = self.tx.preview(self.writes)
            if change == "port":
                self.ports.return_value = [adapter(location="other")]
            if change == "backup":
                (self.folder / ("relays-" + key["rollback_id"] + ".json")).write_bytes(b"{}")
            self.queue(RUN if change == "cpu" else PROG, "$RC11" if change == "contact" else "$RC01")
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.tx.apply(self.writes, key["plan_id"])
            self.line.responses.clear()
        self.assertFalse(any(r.startswith(b"#W") for r in self.line.requests))
