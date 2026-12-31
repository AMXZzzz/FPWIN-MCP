"""Offline coverage for a single-call snapshot and read-only external file diagnosis."""

import json
import struct
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

from fpwin_mcp.pro_diagnostics import diagnose
from fpwin_mcp.project import records
from fpwin_mcp.project_snapshot import snapshot
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace
from tests.samples import archive

DEMO = Path(__file__).resolve().parents[1] / "demo"


def changed_body(name, *, marker=False, bare=False):
    data = bytearray((DEMO / name).read_bytes())
    row = next(
        row
        for table, row in records(data)
        if table == 6 and row.unpack(16).find("DT100".encode("utf-16le")) >= 0
    )
    pos = row.offset
    if bare:
        body = row.unpack(16)[4:-1]
        compressed = zlib.compress(body)
        assert len(compressed) <= row.capacity - 34
        struct.pack_into("<I", data, pos + 6, len(compressed) + 16)
        struct.pack_into("<iI", data, pos + 26, -4 - len(compressed), len(body))
        data[pos + 34 : pos + row.capacity] = compressed.ljust(row.capacity - 34, b"\0")
    if marker:
        struct.pack_into("<i", data, pos + 26, 11 - len(row.data))
    return bytes(data), pos


class ProjectSnapshotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.ws = Workspace([DEMO, self.tmp], read_only=True)
        self.server = create_server(self.ws)

    async def query(self, tool, **args):
        return (await self.server.call_tool(tool, args))[1]

    async def test_one_call_all_sections(self):
        data = await self.query("get_project_snapshot", path="Sequence.pro")
        self.assertEqual(len(data["tree"]), data["overview"]["tree_nodes"])
        self.assertEqual(len(data["objects"]), 6)
        self.assertEqual(data["tasks"][0]["programs"], ["TraceCycle", "InspectCycle"])
        self.assertEqual(data["duts"][0]["fields"][0]["type"], "INT")
        self.assertTrue(any(e["kind"] == "GVL" for e in data["declarations"]))
        self.assertEqual(data["sfc"][0]["linked_transitions"], 7)
        self.assertEqual(len(data["sfc"][0]["items"]), 32)
        self.assertEqual(len(data["sources"]), 5)
        self.assertTrue(any("chart_id" in src for src in data["sources"]))
        self.assertIsNone(self.ws.project)
        json.dumps(data)

    async def test_zip_and_large_graph(self):
        path = self.tmp / "Input.zip"
        path.write_bytes(archive())
        data = await self.query("get_project_snapshot", path=str(path))
        self.assertEqual(data["overview"]["format"], "zip")
        self.assertEqual(len(data["tree"]), 4)
        self.assertTrue(data["sources"])
        p = self.ws.inspection("Sequence.pro")
        # A synthetic orphaned SFC action and more objects than one normal tree page.
        action = next(k for k, (n, _, _) in p.objects.items() if n == "RecordSample" and k in p.contents)
        _, parent, kind = p.objects[action]
        p.objects[10001] = ("Unused", parent, kind)
        p.contents[10001] = p.contents[action]
        for k in range(20000, 20600):
            p.objects[k] = (str(k), parent, 33)
        data = snapshot(p)
        self.assertEqual(len(data["tree"]), len(p.objects))
        unreferenced = [r for r in data["sources"] if r.get("referenced") is False]
        self.assertEqual([r["name"] for r in unreferenced], ["Unused"])

    def test_formats_and_filters(self):
        for name in ("Demo.sul", "Reference.asc", "Mixed.pro"):
            p = self.ws.inspection(name)
            result = snapshot(p, ["sources"])
            self.assertNotIn("tasks", result)
            self.assertTrue(result["sources"])
            for selection in ([], ["abc"], ["tree", "tree"]):
                with self.assertRaises(ValueError):
                    snapshot(p, selection)

    async def test_session_changes_visible_to_session_only(self):
        ws = Workspace([DEMO], self.tmp)
        self.server = create_server(ws)
        ws.load("Legacy.pro")
        previous = await self.query("get_project_snapshot")
        src = previous["sources"][0]
        await self.query(
            "set_pou_code",
            name="Program_1",
            code=src["code"].replace("1234", "2345"),
            expected_sha256=src["sha256"],
        )
        draft = await self.query("get_project_snapshot")
        saved = await self.query("get_project_snapshot", path="Legacy.pro")
        self.assertTrue(draft["dirty"])
        self.assertIn("2345", draft["sources"][0]["code"])
        self.assertEqual(previous["sources"], saved["sources"])
        self.assertTrue(ws.dirty)

    async def test_foreign_copies_no_repair(self):
        for file, fault, expected in (
            ("Mixed.pro", {"marker": True}, "body_length_marker"),
            ("Legacy.pro", {"bare": True}, "st_length_prefix_or_trailer"),
        ):
            original = diagnose((DEMO / file).read_bytes())
            self.assertEqual(original["status"], "readable")
            raw, at = changed_body(file, **fault)
            path = self.tmp / ("Other" + file)
            path.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.ws.inspection(path)
            info = await self.query("diagnose_pro7_file", path=str(path))
            self.assertEqual(info["status"], "incompatible_body", info)
            self.assertEqual(info["items"][0]["code"], expected)
            self.assertEqual(info["items"][0]["owner"], "Program_1")
            self.assertEqual(info["items"][0]["offset"], at)
            self.assertFalse(info["ide_verified"])
            self.assertEqual(raw, path.read_bytes())

    def test_unidentified_files_not_misdiagnosed(self):
        for data in (b"", b"x" * 8192):
            self.assertEqual(diagnose(data)["status"], "needs_review")
        with self.assertRaises(ValueError):
            diagnose(b"\0", limit=0)
