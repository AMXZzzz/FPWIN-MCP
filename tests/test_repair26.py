"""Two external writer defects. Only generated demo copies are used."""

import struct
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

from fpwin_mcp.pro_repair import repair
from fpwin_mcp.project import Project
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace
from tests.test_project_snapshot import DEMO, changed_body


def broken(name, change=None, marker=-1):
    original = Project((DEMO / name).read_bytes())
    row = original.contents[59]
    data = bytearray(original.binary)
    pos = row.offset
    source = original.sources[57]
    source = change(source) if change else source.replace("1234", "2345")
    body = source.encode("utf-16le")
    packed = zlib.compress(body)
    size = len(packed)
    assert size <= row.capacity - 34
    struct.pack_into("<I", data, pos + 6, 16 + size)
    struct.pack_into("<iI", data, pos + 26, -4 - size + marker, len(body))
    data[pos + 34 : pos + row.capacity] = packed.ljust(row.capacity - 34, b"\0")
    return bytes(data)


class Repair(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.ws = Workspace([DEMO, self.root], self.root / "out")
        self.file = self.root / "external.pro"

    async def test_mcp_preview_save_and_reread(self):
        self.ws.load("Sequence.pro")
        old = self.ws.current
        server = create_server(self.ws)
        for name in ("Mixed.pro", "Legacy.pro"):
            with self.subTest(name=name):
                data = broken(name, marker=-1 if name == "Mixed.pro" else 0)
                self.file.write_bytes(data)
                args = dict(path=str(self.file), reference_path=name)
                info = (await server.call_tool("inspect_pro7_repair", args))[1]
                self.assertEqual(info["changed"], [59])
                self.assertFalse(info["saved"])
                self.assertEqual(info["records"][0]["networks"], [2] if name == "Mixed.pro" else [])
                with self.assertRaises(ValueError):
                    repair(self.ws, **args, save=("bad", "stale"))
                after = (
                    await server.call_tool(
                        "save_pro7_repair",
                        args | dict(name=Path(name).stem, plan_sha256=info["plan_sha256"]),
                    )
                )[1]
                dest = Path(after["path"])
                p = Project(dest.read_bytes())
                ref = Project((DEMO / name).read_bytes())
                self.assertEqual(p.sources[57], ref.sources[57].replace("1234", "2345"))
                self.assertEqual(self.file.read_bytes(), data)
                self.assertEqual(info["sha256"], p.sha256)
                self.assertTrue(after["requires_full_compile"])
                self.assertTrue(dest.with_name("review.json").exists())
                self.assertIs(self.ws.current, old)
                with self.assertRaises(ValueError):
                    repair(self.ws, **args, save=(dest.stem, info["plan_sha256"]))

    def test_noop_recovery_and_scope(self):
        ws = Workspace([DEMO, self.root], read_only=True)
        for name in ("Mixed.pro", "Legacy.pro"):
            raw, _ = changed_body(name, marker=name == "Mixed.pro", bare=name == "Legacy.pro")
            self.file.write_bytes(raw)
            info = repair(ws, self.file, name)
            self.assertEqual(info["changed"], [])
            self.assertEqual(info["reference_sha256"], info["sha256"])
            with self.assertRaises(ValueError):
                repair(ws, self.file, name, save=("bad", info["plan_sha256"]))
        self.assertFalse(self.ws.output.exists())

    def test_unrelated_changes_opaque_or_invalid_inputs(self):
        raw = broken("Mixed.pro")
        for name, bad in (
            ("Mixed.pro", raw[:-1]),
            ("Mixed.pro", raw[:-1] + bytes([raw[-1] ^ 1])),
            ("Mixed.pro", (DEMO / "Mixed.pro").read_bytes()),
            ("Mixed.pro", broken("Mixed.pro", marker=-2)),
            (
                "Mixed.pro",
                broken("Mixed.pro", lambda s: s.replace("ACTIVE_NETWORK := 1", "ACTIVE_NETWORK := 2")),
            ),
            ("Legacy.pro", broken("Legacy.pro", lambda s: "\0" + s)),
            ("Legacy.pro", broken("Legacy.pro", lambda s: "\ufeff" + s)),
        ):
            self.file.write_bytes(bad)
            with self.assertRaises(ValueError):
                repair(self.ws, self.file, name)
        self.file.write_bytes(raw)
        with self.assertRaises(ValueError):
            repair(self.ws, self.file, "Sequence.pro")
        self.assertFalse(self.ws.output.exists())
