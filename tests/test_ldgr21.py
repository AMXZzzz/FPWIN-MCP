"""Restricted address edits in Pro7 converted ladders."""

import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import gr7_ladder
from fpwin_mcp.project import Project
from fpwin_mcp.workspace import Workspace, sha
from tests.samples import GR_BODY, native


class ImportedEdits(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.src = folder / "Imported.pro"
        self.data = native(hardware={"gr_body": GR_BODY})
        self.src.write_bytes(self.data)
        self.ws = Workspace([folder], output=folder / "out")
        self.ws.load(self.src)
        self.item, _, net = self.ws.network("Main", 1)
        self.text = net[0]
        self.token = sha(self.text)

    def test_roundtrip(self):
        ws = self.ws
        _, items = gr7_ladder.network(ws.current, self.item, 1, self.text, False)
        self.assertEqual(
            [(r["row"], r["column"]) for r in items if r.get("device_editable")], [(1, 3), (1, 30)]
        )
        r = ws.set_ld_gr_device("Main", 1, 1, 3, "X1A", self.token)
        with self.assertRaisesRegex(ValueError, "摘要"):
            ws.set_ld_gr_device("Main", 1, 1, 30, "R1", self.token)
        ws.set_ld_gr_device("Main", 1, 1, 30, "R1", r["network_sha256"])
        out = ws.save("Edited", ws.preview()["diff_sha256"])
        self.assertEqual(self.src.read_bytes(), self.data)
        p = Project(Path(out["path"]).read_bytes())
        self.assertEqual(p.sources[3], GR_BODY.replace("XC,", "X1A,").replace("R12,", "R1,"))
        self.assertEqual(p.address_comments, ws.original.address_comments)

    def test_reject_other_kinds_or_wire_mutations(self):
        for col, target in [(3, "R1"), (30, "R1,"), (30, "X1"), (30, "R12"), (11, "DT1"), (13, "X2")]:
            with self.assertRaises(ValueError):
                self.ws.set_ld_gr_device("Main", 1, 1, col, target, self.token)
        for change in [
            ("XC,", "XD,1,"),
            ("XC,", "Y1,"),
            ("L(5,", "L(3,"),
            ("文本", "文字"),
            ("DT1,", "DT2,"),
        ]:
            with self.assertRaises(ValueError):
                self.ws.current.render({3: GR_BODY.replace(*change)})
        self.assertFalse(self.ws.dirty)
        self.ws.read_only = True
        with self.assertRaisesRegex(ValueError, "只读"):
            self.ws.set_ld_gr_device("Main", 1, 1, 3, "XD", self.token)
