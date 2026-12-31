import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fpwin_mcp.fpx_project import _encode
from fpwin_mcp.gr7_readback import compare
from fpwin_mcp.gr7_transfer import Transfers, create_server
from fpwin_mcp.workspace import Workspace
from tests.test_gr7_readback import RUNG, body


class Transfer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / "source"
        self.archive = self.base / "backups"
        self.root.mkdir()
        self.archive.mkdir()
        self.key = self.base / "test.fpxparam"
        self.key.write_bytes(os.urandom(16))
        self.ws = Workspace([self.root], read_only=True, fpx_profile=self.key)
        self.enterContext(patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError))
        self.ref = self.write("a.fpx", body())
        self.next = self.write("b.fpx", body(dict(contacts=["/R2"], coil="R3")))
        self.service = Transfers(self.ws, self.archive, "a.fpx")

    def write(self, name, data):
        raw = _encode(bytes(data), self.ws.fpx_provider)
        (self.root / name).write_bytes(raw)
        return raw

    def disk(self, file="a.fpx"):
        return Transfers(self.ws, self.archive, file, simulation_dir=self.base)

    def test_disk_roundtrip_restart_and_stale_after_restore(self):
        t = self.disk()
        competitor = self.disk()
        old = competitor.prepare("b.fpx")
        p = t.prepare("b.fpx")
        sent = t.apply(p["plan_id"], True)
        self.assertTrue(sent["disk_readback_verified"])
        self.assertEqual(sent["generation"], 1)
        restarted = self.disk()
        self.assertTrue(restarted.verify(p["staged_id"])["exact_file_match"])
        self.assertEqual(restarted.upload()["backup_id"], p["staged_id"])
        q = restarted.prepare(backup_id=p["backup_id"])
        self.assertEqual(restarted.apply(q["plan_id"], True)["generation"], 2)
        # Same hash again, but the pre-restore plan must not be reused.
        self.assertRaises(ValueError, competitor.apply, old["plan_id"], True)
        self.assertEqual(t.upload()["backup_id"], p["backup_id"])
        self.assertEqual(t.status()["generation"], 2)
        self.assertEqual((self.root / "a.fpx").read_bytes(), self.ref)
        self.assertEqual((self.root / "b.fpx").read_bytes(), self.next)
        self.assertRaises(ValueError, self.disk, "b.fpx")

    def test_disk_bad_acceptance_and_tamper(self):
        t = self.disk()
        p = t.prepare("b.fpx")
        case = dict(inputs=dict(bit_values=dict(R2=False)), expect=[dict(R3=False)])
        self.assertTrue(t.apply(p["plan_id"], True, [case])["rolled_back"])
        self.assertEqual(self.disk().status()["generation"], 0)
        p = t.prepare("b.fpx")
        with patch.object(t.disk, "_publish", side_effect=OSError):
            self.assertRaises(OSError, t.apply, p["plan_id"], True)
        self.assertEqual(t.upload()["backup_id"], p["backup_id"])
        p = t.prepare("b.fpx")
        t.apply(p["plan_id"], True)
        image = t.disk.root / "00000001" / (p["staged_id"] + ".fpx")
        image.write_bytes(self.ref)
        self.assertRaises(ValueError, t.upload)
        self.assertRaises(ValueError, self.disk)

    def test_disk_requires_simulator_and_rejects_race(self):
        self.assertRaises(ValueError, Transfers, self.ws, self.archive, simulation_dir=self.base)
        t = self.disk()
        other = self.disk()
        p = t.prepare("b.fpx")
        q = other.prepare("b.fpx")
        publish = t.disk._publish

        def race(*args):
            other.apply(q["plan_id"], True)
            publish(*args)

        with patch.object(t.disk, "_publish", side_effect=race):
            self.assertRaisesRegex(ValueError, "其他会话", t.apply, p["plan_id"], True)
        self.assertEqual(t.upload()["backup_id"], p["staged_id"])
        self.assertEqual(t.status()["generation"], 1)
        self.assertEqual(len(list(t.disk.root.iterdir())), 2)

    def test_rollback(self):
        t = self.service
        p = t.prepare("b.fpx")
        self.assertEqual(Path(p["backup_path"]).read_bytes(), self.ref)
        self.assertFalse(p["comparison"]["program_review"]["matching_pb_words_and_drawings"])
        self.assertTrue(t.apply(p["plan_id"], True)["simulation_verified"])
        self.assertEqual(t.image.binary, self.next)
        self.assertEqual(t.upload()["backup_id"], p["staged_id"])
        r = t.scan(p["staged_id"], dict(bit_values=dict(R2=False), points=["R3"]))
        self.assertTrue(r["scan"]["final_bits"]["R3"])
        repair = t.prepare(backup_id=p["backup_id"])
        self.assertEqual(repair["backup_id"], p["staged_id"])
        self.assertTrue(t.apply(repair["plan_id"], True)["exact_file_match"])
        self.assertEqual(t.image.binary, self.ref)
        with self.assertRaises(ValueError):
            t.scan(p["staged_id"], {})
        self.assertEqual((self.root / "a.fpx").read_bytes(), self.ref)
        self.assertEqual((self.root / "b.fpx").read_bytes(), self.next)

    def test_revert_on_failed_verification(self):
        t = self.service
        for failure in [dict(side_effect=OSError), dict(return_value={"exact_file_match": False})]:
            p = t.prepare("b.fpx")
            with patch.object(t, "verify", **failure), self.assertRaises((OSError, ValueError)):
                t.apply(p["plan_id"], True)
            self.assertEqual(t.image.binary, self.ref)
            with self.assertRaises(ValueError):
                t.apply(p["plan_id"], True)

    async def test_reserved_start_to_finish(self):
        server = create_server(self.ws, self.archive)
        ticket = (await server.call_tool("reserve_gr7_upload", dict(expected_upload="incoming.fpx")))[1]
        (self.root / "incoming.fpx").write_bytes(self.ref)
        args = dict(upload_id=ticket["upload_id"], source="b.fpx", expected_readback="after.fpx")
        p = (await server.call_tool("prepare_gr7_transfer", args))[1]
        self.assertFalse(p["automatic_download"])
        self.assertEqual(Path(p["backup_path"]).read_bytes(), self.ref)
        self.assertEqual(Path(p["staged_path"]).read_bytes(), self.next)
        (self.root / "after.fpx").write_bytes(self.ref)
        result = (
            await server.call_tool(
                "verify_gr7_transfer", dict(staged_id=p["staged_id"], plan_id=p["plan_id"])
            )
        )[1]
        self.assertEqual(result["review"]["result"], "program_or_model_difference")
        self.assertTrue(result["review"]["hold_for_review"])
        self.assertFalse(result["hardware_access"])

    def test_preflight_reject_same_or_unexpected_file(self):
        svc = Transfers(self.ws, self.archive)
        ticket = svc.reserve_upload("incoming.fpx")["upload_id"]
        self.assertRaises(ValueError, svc.handoff, ticket, 0, "incoming.fpx", source="b.fpx")
        (self.root / "incoming.fpx").write_bytes(self.ref)
        self.assertRaisesRegex(
            ValueError,
            "已保存上载件",
            svc.handoff,
            ticket,
            0,
            "after.fpx",
            source="b.fpx",
            uploaded_sha256="0" * 64,
        )
        self.assertIsNone(svc.pending)
        self.assertIsNone(svc.incoming)
        self.assertEqual(len(list(self.archive.glob("*.fpx"))), 1)

    def test_reject_archive_as_readback(self):
        ws = Workspace([self.base], read_only=True, fpx_profile=self.key)
        t = Transfers(ws, self.archive)
        p = t.prepare("source/a.fpx", uploaded="source/b.fpx")
        for key in ["staged_path", "backup_path"]:
            with self.assertRaisesRegex(ValueError, "独立另存"):
                t.verify(p["staged_id"], p[key])

    def test_scan_acceptance_and_rollback(self):
        t = self.service
        args = dict(
            inputs=dict(bit_values={"R2": False}, scans=[{}, {}]), expect=[{"R3": True}, {"R3": True}]
        )
        for wrong in (False, 1):
            plan = t.prepare("b.fpx")
            result = t.apply(plan["plan_id"], True, [args | dict(expect=[{"R3": True}, {"R3": wrong}])])
            self.assertTrue(result["rolled_back"])
            self.assertFalse(result["simulation_verified"])
            self.assertEqual(result["acceptance"]["point"], "R3")
            self.assertEqual(t.image.binary, self.ref)
            self.assertEqual(result["target"]["sha256"], plan["backup_id"])
        plan = t.prepare("b.fpx")
        with self.assertRaises(ValueError):
            t.apply(plan["plan_id"], True, [args | dict(expect=[])])
        self.assertEqual(t.image.binary, self.ref)
        second = dict(inputs=dict(bit_values={"R2": True}), expect=[{"R3": False}])
        result = t.apply(t.prepare("b.fpx")["plan_id"], True, [args, second])
        self.assertTrue(result["acceptance"]["passed"])
        self.assertFalse(result["rolled_back"])
        self.assertEqual(t.image.binary, self.next)

    def test_file_handoff(self):
        t = Transfers(self.ws, self.archive)
        p = t.prepare("a.fpx", uploaded="b.fpx")
        self.assertFalse(p["definition_audit"]["hold_for_review"])
        with self.assertRaises(ValueError):
            t.apply(p["plan_id"], True)
        self.write("up.fpx", body(RUNG, {}))
        r = t.verify(p["staged_id"], "up.fpx")
        self.assertTrue(r["program_match"])
        self.assertFalse(r["exact_file_match"])
        self.assertFalse(r["hardware_access"])
        self.assertFalse(r["provenance_verified"])
        self.assertFalse(r["comparison"]["same_grids"])
        self.assertEqual(
            r["comparison"]["program_review"]["extra_trailing_blanks"], [dict(pb=1, network=2)]
        )
        self.assertFalse(t.verify(p["staged_id"], "b.fpx")["program_match"])
        copy = Transfers(self.ws, self.archive).prepare(backup_id=p["backup_id"], uploaded="up.fpx")
        self.assertEqual(Path(copy["staged_path"]).read_bytes(), self.next)

    def test_preflight_reviews_proposal_and_preserves_current_file(self):
        self.write("review.fpx", body(RUNG, RUNG))
        t = Transfers(self.ws, self.archive)
        p = t.prepare("review.fpx", uploaded="a.fpx")
        self.assertEqual(p["definition_audit"]["duplicate_groups"]["coil"], 1)
        self.assertIn("definition_audit", p["next_step"])
        self.assertEqual(Path(p["backup_path"]).read_bytes(), self.ref)

    def test_not_just_stream(self):
        for data in [
            body({}, RUNG),
            body(RUNG, RUNG),
            body(RUNG, model="FP0R_C32"),
            body(programs=[dict(name="Different", networks=[RUNG])]),
        ]:
            self.write("up.fpx", data)
            self.assertFalse(
                compare(self.ws, "a.fpx", "up.fpx")["program_review"]["matching_pb_words_and_drawings"]
            )
        self.write("more.fpx", body(RUNG, {}))
        self.assertFalse(
            compare(self.ws, "more.fpx", "a.fpx")["program_review"]["matching_pb_words_and_drawings"]
        )

    def test_snapshot_changed(self):
        for key in ["backup_path", "staged_path"]:
            with self.subTest(key=key):
                p = self.service.prepare("b.fpx")
                path = Path(p[key])
                data = path.read_bytes()
                path.write_bytes(b"damaged")
                with self.assertRaises(ValueError):
                    self.service.apply(p["plan_id"], True)
                self.assertEqual(self.service.image.binary, self.ref)
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    self.service.apply(p["plan_id"], True)

    def test_limits(self):
        t = self.service
        self.write("other.fpx", body(RUNG, model="FP0R_C32"))
        for opts in [
            dict(source="../a.fpx"),
            dict(source="other.fpx"),
            dict(source="b.fpx", uploaded="a.fpx"),
            dict(backup_id="../a"),
            dict(backup_id="b" * 64, source="a.fpx"),
        ]:
            with self.assertRaises(ValueError):
                t.prepare(**opts)
        with self.assertRaises(ValueError):
            Transfers(self.ws, self.archive).upload()
        with self.assertRaises(ValueError):
            Transfers(self.ws, Path("backups"))
        p = t.prepare("b.fpx")
        with self.assertRaises(ValueError):
            t.apply(p["plan_id"], False)
        with self.assertRaises(ValueError):
            t.apply(p["plan_id"], True)
        p = t.prepare("b.fpx")
        with (
            patch("fpwin_mcp.gr7_transfer.time.monotonic", return_value=float("inf")),
            self.assertRaises(ValueError),
        ):
            t.apply(p["plan_id"], True)
        self.assertEqual(t.image.binary, self.ref)

    async def test_registration(self):
        for source in [None, "a.fpx"]:
            server = create_server(self.ws, self.archive, source)
            names = {t.name for t in await server.list_tools()}
            self.assertEqual(len(names), 6 if source else 5)
            self.assertEqual("reserve_gr7_upload" in names, source is None)
            self.assertEqual("apply_simulated_gr7_transfer" in names, source is not None)
            self.assertFalse(
                (await server.call_tool("get_gr7_transfer_status", {}))[1]["hardware_access"]
            )

    async def test_prebound_upload(self):
        srv = create_server(self.ws, self.archive)
        path = self.root / "fresh.fpx"
        r = (await srv.call_tool("reserve_gr7_upload", dict(expected_upload="fresh.fpx")))[1]
        self.assertFalse(path.exists())
        path.write_bytes(self.ref)
        a = (await srv.call_tool("archive_gr7_upload", dict(upload_id=r["upload_id"])))[1]
        self.assertTrue(a["reserved_upload"])
        self.assertFalse(a["hardware_access"] or a["provenance_verified"])
        p = (
            await srv.call_tool(
                "prepare_gr7_transfer",
                dict(
                    source="b.fpx",
                    uploaded=a["uploaded"],
                    uploaded_sha256=a["backup_id"],
                    expected_readback="second.fpx",
                ),
            )
        )[1]
        self.assertEqual(p["backup_id"], a["backup_id"])
        self.assertEqual(Path(a["archive_path"]).read_bytes(), self.ref)

    def test_reserved_upload_guards(self):
        t = Transfers(self.ws, self.archive)
        for name in ["a.fpx", "../outside.fpx", "a.txt"]:
            with self.assertRaises(ValueError):
                t.reserve_upload(name)
        expired = t.reserve_upload("fresh.fpx")["upload_id"]
        ticket = t.reserve_upload("fresh.fpx")["upload_id"]
        with self.assertRaises(ValueError):
            t.prepare("b.fpx", uploaded="a.fpx", expected_readback="fresh.fpx")
        for args in (
            dict(upload_id=expired),
            dict(upload_id=ticket, uploaded="a.fpx"),
            dict(upload_id=ticket),
            dict(upload_id=ticket, wait_ms=30001),
        ):
            with self.assertRaises(ValueError):
                t.upload(**args)
        path = self.root / "fresh.fpx"
        path.write_bytes(self.ref)
        r = t.upload(upload_id=ticket)
        with self.assertRaises(ValueError):
            t.upload(upload_id=ticket)
        path.write_bytes(self.next)
        with self.assertRaisesRegex(ValueError, "摘要"):
            t.prepare("a.fpx", uploaded="fresh.fpx", uploaded_sha256=r["backup_id"])
        self.assertEqual(Path(r["archive_path"]).read_bytes(), self.ref)
        ticket = t.reserve_upload("expired.fpx")["upload_id"]
        with (
            patch("fpwin_mcp.gr7_transfer.time.monotonic", return_value=1e20),
            self.assertRaisesRegex(ValueError, "过期"),
        ):
            t.upload(upload_id=ticket)

    def test_archive_only(self):
        ws = Workspace([self.root], read_only=True)
        with patch("fpwin_mcp.gr7.Gr7File.native", side_effect=AssertionError):
            t = Transfers(ws, self.archive, archive_only=True)
            self.assertFalse(t.status()["program_checks_enabled"])
            self.assertEqual(t.status()["mode"], "archive_only")
            p = t.prepare("b.fpx", uploaded="a.fpx")
            self.assertIsNone(p["definition_audit"])
            r = t.verify(p["staged_id"], "b.fpx")
            self.assertTrue(r["exact_file_match"])
            self.assertIsNone(r["program_match"])
            self.assertIsNone(r["comparison"]["program_review"])
            modified = bytearray(self.next)
            modified[-1] ^= 1
            (self.root / "changed.fpx").write_bytes(modified)
            self.assertFalse(
                t.verify(p["staged_id"], "changed.fpx")["comparison"]["same_stored_payload"]
            )
            restore = t.prepare(backup_id=p["backup_id"], uploaded="b.fpx")
            self.assertEqual(Path(restore["staged_path"]).read_bytes(), self.ref)
            self.assertEqual(Path(restore["backup_path"]).read_bytes(), self.next)
            with self.assertRaises(ValueError):
                Transfers(ws, self.archive, "a.fpx", archive_only=True)
            with self.assertRaises(ValueError):
                Transfers(self.ws, self.archive, archive_only=True)

    def test_new_readback(self):
        t = Transfers(self.ws, self.archive)
        p = t.prepare("b.fpx", uploaded="a.fpx", expected_readback="after.fpx")
        key = p["staged_id"]
        for kw in [
            dict(plan_id="unknown"),
            dict(readback="b.fpx"),
            dict(plan_id=p["plan_id"], readback="a.fpx"),
            dict(plan_id=p["plan_id"], wait_ms=30001),
            dict(plan_id=p["plan_id"]),
        ]:
            with self.assertRaises(ValueError):
                t.verify(key, **kw)
        path = Path(p["expected_readback"])
        path.write_bytes(self.next)
        r = t.verify(key, plan_id=p["plan_id"])
        self.assertTrue(r["planned_readback"] and r["exact_file_match"] and r["program_match"])
        self.assertFalse(r["hardware_access"] or r["provenance_verified"])
        with self.assertRaises(ValueError):
            t.verify(key, plan_id=p["plan_id"])

    def test_reject_stale(self):
        t = Transfers(self.ws, self.archive)
        for name in ["a.fpx", "../stale.fpx", "test.pro", "missing/output.fpx"]:
            with self.assertRaises(ValueError):
                t.prepare("b.fpx", uploaded="a.fpx", expected_readback=name)
        with self.assertRaises(ValueError):
            self.service.prepare("b.fpx", expected_readback="readback.fpx")
        p = t.prepare("b.fpx", uploaded="a.fpx", expected_readback="after.fpx")
        with (
            patch("fpwin_mcp.gr7_transfer.time.monotonic", return_value=float("inf")),
            self.assertRaisesRegex(ValueError, "过期"),
        ):
            t.verify(p["staged_id"], plan_id=p["plan_id"])
        Path(p["expected_readback"]).write_bytes(self.next[:-1])
        with self.assertRaises(ValueError):
            t.verify(p["staged_id"], plan_id=p["plan_id"])

    async def test_arrival_after_partial_write(self):
        ws = Workspace([self.root], read_only=True)
        srv = create_server(ws, self.archive, archive_only=True)
        p = (
            await srv.call_tool(
                "prepare_gr7_transfer",
                dict(uploaded="a.fpx", source="b.fpx", expected_readback="after.fpx"),
            )
        )[1]
        path = Path(p["expected_readback"])
        path.write_bytes(self.next[:100])

        def complete(seconds):
            if path.stat().st_size < len(self.next):
                path.write_bytes(self.next)

        with patch("fpwin_mcp.gr7_transfer.time.sleep", side_effect=complete):
            r = (
                await srv.call_tool(
                    "verify_gr7_transfer",
                    dict(plan_id=p["plan_id"], staged_id=p["staged_id"], wait_ms=2000),
                )
            )[1]
        self.assertTrue(r["planned_readback"] and r["exact_file_match"])
        self.assertIsNone(r["program_match"])

    def test_backup_changed_before_collection(self):
        t = Transfers(self.ws, self.archive)
        p = t.prepare("b.fpx", uploaded="a.fpx", expected_readback="after.fpx")
        Path(p["expected_readback"]).write_bytes(self.next)
        Path(p["backup_path"]).write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "归档内容已改变"):
            t.verify(p["staged_id"], plan_id=p["plan_id"])
