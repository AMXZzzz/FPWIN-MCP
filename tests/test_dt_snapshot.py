"""Frame-level, disconnected tests. Never enumerates or opens a physical device."""

import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from examples.verify_v021 import server
from fpwin_mcp import dt_snapshot as dt
from fpwin_mcp import mewtocol as m
from tests.test_mewtocol_usb import ACK, CPU, ONE, READ, RESTORE, SET, STATUS, ZERO, Wire, adapter


class Buffered(Wire):
    @property
    def in_waiting(self):
        return len(self.buffer)


class Snapshots(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.dir_args = ["--backup-dir", str(self.folder)]
        self.sim = [
            "--simulate",
            "--cpu",
            "--read-dt",
            "100:150",
            "--write-dt",
            "101:108",
            *self.dir_args,
        ]
        self.usb = [*CPU, "--read-dt", "100:150", "--usb-write-dt", "102:102", *self.dir_args]
        self.serial = self.enterContext(patch("serial.Serial"))
        self.line = Buffered()
        self.serial.return_value.__enter__.return_value = self.line
        self.ports = self.enterContext(
            patch("serial.tools.list_ports.comports", return_value=[adapter()])
        )
        self.m = m.Monitor(m.parse_target(self.usb))

    def test_explicit_scope(self):
        for args in (
            self.usb[:-2],
            [*self.usb, "--station", "1"],
            [*self.usb, "--usb-test-dt", "102"],
            [*self.usb, "--write-dt", "102:102"],
            [*self.usb, "--usb-write-dt", "100:108"],
            [*self.usb, "--read-sd", "102:104"],
            [*self.usb, "--read-sd", "90400:90401", "--axis-family", "FP0R"],
            [*self.usb, "--backup-dir", "."],
            [*CPU, "--read-dt", "32764:32765", "--usb-write-dt", "32765:32765", *self.dir_args],
            ["--simulate", "--cpu", "--usb-write-dt", "100:100", *self.dir_args],
            [
                "--host",
                "127.0.0.1",
                "--port",
                "1234",
                "--station",
                "1",
                "--read-dt",
                "100:150",
                "--cpu",
                *self.dir_args,
            ],
        ):
            with (
                self.subTest(args=args),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                m.parse_target(args)
        for bad in ((100, -1), (100, 52), (False, 1), (99, 1)):
            with self.assertRaises(ValueError):
                dt.capture(self.m, *bad)
        for bad in ((102, [1, 2]), (101, [1]), (102, [False]), (102, [65536])):
            with self.assertRaises(ValueError):
                self.m.preview(*bad)
        with self.assertRaises(ValueError):
            dt.compare(self.m, "../file")
        self.serial.assert_not_called()
        self.ports.assert_not_called()

    def test_chunking_diff_partial_and_digest(self):
        t = m.Monitor(m.parse_target(self.sim))
        t.peer.words[105] = 65535
        s = dt.capture(t, 100, 51)
        self.assertEqual(s["matching_reads"], 2)
        self.assertFalse(s["program_included"])
        key = s["backup_id"]
        self.assertTrue(dt.compare(t, key)["match"])
        t.peer.words.update({101: 1, 105: 5, 106: 6})
        report = dt.compare(t, key, 1, 1)
        self.assertEqual(report["items"], [dict(dt=105, saved=65535, current=5)])
        self.assertEqual(report["next_offset"], 2)
        p = dt.restore_plan(t, key, 105, 2)
        self.assertEqual(p["values"], [65535, 0])
        a = t.apply(p["plan_id"], 105, p["values"])
        self.assertEqual(a["restored_range"], [105, 106])
        self.assertEqual(a["snapshot_count"], 51)
        self.assertEqual(dt.compare(t, key)["differences"], 1)
        with self.assertRaises(ValueError):
            dt.restore_plan(t, key, 100, 1)
        with self.assertRaises(ValueError):
            dt.compare(self.m, key)
        self.serial.assert_not_called()
        self.assertFalse(any(f.startswith(b"#W") for f in self.line.requests))

    def test_malformed_changed_and_overlapping(self):
        t = m.Monitor(m.parse_target([*self.sim, "--read-sd", "140:149"]))
        with self.assertRaises(ValueError):
            dt.capture(t, 130, 11)
        with (
            patch.object(t, "_read", side_effect=[[1], [2]]),
            self.assertRaisesRegex(ValueError, "采样"),
        ):
            dt.capture(t, 101, 1)
        self.assertEqual(list(self.folder.iterdir()), [])
        key = dt.capture(t, 101, 1)["backup_id"]
        t.peer.words[101] = 5
        p = dt.restore_plan(t, key, 101, 1)
        next(self.folder.iterdir()).write_bytes(b"corrupted")
        with self.assertRaisesRegex(ValueError, "摘要"):
            t.apply(p["plan_id"], 101, [0])
        self.assertEqual(t.peer.words[101], 5)

    def test_usb_round_trip(self):
        self.line.responses = [
            STATUS,
            ZERO,
            ZERO,
            STATUS,
            ZERO,
            ACK,
            ONE,
            STATUS,
            ONE,
            ONE,
            STATUS,
            ONE,
            ACK,
            ZERO,
            STATUS,
            ZERO,
            STATUS,
        ]
        p = self.m.preview(102, [1])
        self.assertEqual(self.line.requests, [b"#RT", READ, READ])
        backup = p["rollback_id"]
        doc = (self.folder / ("dt-" + backup + ".json")).read_text()
        self.assertNotIn("private", doc + json.dumps(p))
        self.assertEqual(json.loads(doc)["words"], [0])
        self.assertTrue(self.m.apply(p["plan_id"], 102, [1])["verified"])
        rp = dt.restore_plan(self.m, backup, 102, 1)
        self.assertEqual(rp["values"], [0])
        result = self.m.apply(rp["plan_id"], 102, [0])
        self.assertTrue(result["restored"])
        self.assertEqual(result["restored_range"], [102, 102])
        self.assertTrue(dt.compare(self.m, backup)["match"])
        self.assertEqual(self.serial.call_count, 5)
        self.assertEqual([f for f in self.line.requests if f.startswith(b"#W")], [SET, RESTORE])
        self.assertFalse(self.line.responses)
        self.assertIsNone(self.m._channel)

    def test_usb_cross_device(self):
        self.line.responses = [STATUS, ZERO, ZERO, STATUS, STATUS, STATUS]
        key = dt.capture(self.m, 102, 1)["backup_id"]
        self.ports.return_value = [adapter(serial_number="other")]
        with self.assertRaisesRegex(ValueError, "USB"):
            dt.compare(self.m, key)
        with self.assertRaisesRegex(ValueError, "目标"):
            dt.restore_plan(self.m, key, 102, 1)
        self.assertEqual(self.line.requests[-2:], [b"#RT", b"#RT"])
        self.assertIsNone(self.m.pending)

    def test_early_unbound_image_is_rehearsal_only(self):
        import hashlib

        self.line.responses = [STATUS, ZERO, ZERO, STATUS]
        captured = dt.capture(self.m, 102, 1)
        image = json.loads((self.folder / captured["file"]).read_text())
        del image["origin"]["usb_binding"]
        del image["origin"]["binding_source"]
        content = json.dumps(image).encode()
        key = hashlib.sha256(content).hexdigest()
        (self.folder / f"dt-{key}.json").write_bytes(content)
        self.serial.reset_mock()
        self.assertTrue(dt.rehearse(self.m, key)["simulation_verified"])
        with self.assertRaisesRegex(ValueError, "绑定"):
            dt.compare(self.m, key)
        with self.assertRaisesRegex(ValueError, "绑定"):
            dt.restore_plan(self.m, key, 102, 1)
        self.serial.assert_not_called()

    def test_rehearsal_only_ever_uses_scratch_memory(self):
        self.line.responses = [STATUS, ZERO, ZERO, STATUS]
        key = dt.capture(self.m, 102, 1)["backup_id"]
        self.ports.reset_mock()
        self.serial.reset_mock()
        self.ports.side_effect = AssertionError
        self.serial.side_effect = AssertionError
        report = dt.rehearse(self.m, key)
        self.assertTrue(report["simulation_verified"])
        self.assertFalse(report["hardware_access"])
        self.assertNotIn("words", report)
        self.serial.assert_not_called()
        self.ports.assert_not_called()
        self.assertIsNone(self.m.pending)
        self.assertEqual(len(list(self.folder.iterdir())), 1)

    def test_usb_bad_status(self):
        for rt in ("2016328300600000", "2016328100600100", "2016328100800000", "2016168100000000"):
            self.line.responses = [m._frame("EE", "$RT" + rt)]
            with self.assertRaisesRegex(ValueError, "台架"):
                self.m.preview(102, [1])
        self.assertEqual(self.line.requests, [b"#RT"] * 4)

    def test_usb_recheck_and_invalidate(self):
        for change in ("before", "adapter", "cpu", "expired", "tamper", "value"):
            self.ports.return_value = [adapter()]
            self.line.responses = [STATUS, ZERO, ZERO, STATUS, ONE]
            p = self.m.preview(102, [1])
            if change == "adapter":
                self.ports.return_value = [adapter(location="other")]
            if change == "cpu":
                self.line.responses = [m._frame("EE", "$RT2016328000600000")]
                p["cpu"]["mode_flags"] = "80"
            if change == "tamper":
                (self.folder / ("dt-" + p["rollback_id"] + ".json")).write_bytes(b"corrupt")
            with self.subTest(change=change), contextlib.ExitStack() as stack:
                if change == "expired":
                    stack.enter_context(
                        patch.object(dt.time, "monotonic", return_value=self.m.pending.deadline)
                    )
                with self.assertRaises(ValueError):
                    self.m.apply(p["plan_id"], 102, [2 if change == "value" else 1])
                with self.assertRaises(ValueError):
                    self.m.apply(p["plan_id"], 102, [1])
            self.assertIsNone(self.m._channel)
        self.assertFalse(any(f.startswith(b"#W") for f in self.line.requests))

    def test_lost_ack_never_retried(self):
        self.line.responses = [STATUS, ZERO, ZERO, STATUS, ZERO, b""]
        p = self.m.preview(102, [1])
        with self.assertRaisesRegex(RuntimeError, p["rollback_id"]):
            self.m.apply(p["plan_id"], 102, [1])
        with self.assertRaises(ValueError):
            self.m.apply(p["plan_id"], 102, [1])
        self.assertEqual(self.line.requests.count(SET), 1)

    def test_surplus_serial_frame_rejected(self):
        self.line.responses = [STATUS + ZERO]
        with self.assertRaisesRegex(ValueError, "额外"):
            self.m.preview(102, [1])
        self.assertEqual(self.line.requests, [b"#RT"])

    def test_trigger_uses_one_serial_session(self):
        self.line.responses = [ZERO, ONE, ONE]
        with patch("time.sleep"):
            result = self.m.trend(["DT102"], 10, 100, stop_when={"DT102": 1}, post_samples=1)
        self.assertEqual(self.line.requests, [READ, READ, READ])
        self.assertEqual(result["trigger"]["sample"], 2)
        self.assertFalse(result["trigger"]["plc_paused"])
        self.assertEqual(self.serial.call_count, 1)
        self.assertIsNone(self.m._channel)
        self.assertIsNone(self.m.pending)

    async def test_stdio(self):
        async with server("fpwin_mcp.mewtocol", *self.sim) as (_, call):
            s = await call("backup_mewtocol_dt", start=101, count=24)
            report = await call("rehearse_mewtocol_restore", backup_id=s["backup_id"])
            self.assertEqual(report["simulated_chunks"], 3)
            p = await call("preview_mewtocol_write", start=101, values=[7])
            await call("apply_mewtocol_write", plan_id=p["plan_id"], start=101, values=[7])
            rp = await call("preview_mewtocol_restore", backup_id=s["backup_id"], start=101, count=1)
            result = await call(
                "apply_mewtocol_write", plan_id=rp["plan_id"], start=101, values=rp["values"]
            )
            self.assertEqual(result["restoring"], s["backup_id"])
            self.assertTrue(result["restored"])
            self.assertTrue(
                (await call("compare_mewtocol_dt_backup", backup_id=s["backup_id"]))["match"]
            )

    async def test_read_only_and_axis_scope(self):
        t = m.parse_target([*CPU, "--read-dt", "0:100", *self.dir_args])
        names = {tool.name for tool in await m.create_server(t).list_tools()}
        self.assertIn("backup_mewtocol_dt", names)
        self.assertFalse(
            {"preview_mewtocol_restore", "apply_mewtocol_write", "preview_mewtocol_write"} & names
        )
        axis = m.parse_target("--simulate --cpu --read-sd 90400:90401 --axis-family FP0R".split())
        self.assertIsNone(axis.read_dt)
        self.serial.assert_not_called()
