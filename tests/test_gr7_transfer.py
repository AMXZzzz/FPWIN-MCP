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

    def test_reject_archive_as_readback(self):
        ws = Workspace([self.base], read_only=True, fpx_profile=self.key)
        t = Transfers(ws, self.archive)
        p = t.prepare("source/a.fpx", uploaded="source/b.fpx")
        for key in ["staged_path", "backup_path"]:
            with self.assertRaisesRegex(ValueError, "独立另存"):
                t.verify(p["staged_id"], p[key])

    def test_file_handoff(self):
        t = Transfers(self.ws, self.archive)
        p = t.prepare("a.fpx", uploaded="b.fpx")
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
            self.assertEqual(len(names), 6 if source else 4)
            self.assertEqual("apply_simulated_gr7_transfer" in names, source is not None)
            self.assertFalse(
                (await server.call_tool("get_gr7_transfer_status", {}))[1]["hardware_access"]
            )
