"""Converted rung tests use generated grid text and a synthetic Pro7 container."""

import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import gr7_ladder as ld
from fpwin_mcp.project import Project, networks
from fpwin_mcp.workspace import Workspace, sha
from tests.samples import GR_BODY, native

RUNG = """    NET_WORK
        NETWORK_TYPE := NWTYPELDGR ;
        NETWORK_LABEL :=  ;
        NETWORK_TITLE := 合成测试 ;
        NETWORK_HEIGHT := 3 ;
        NETWORK_BODY
B(B_CONTACT,,X1,3,1,5,3,);
B(B_CONTACT,,R2,9,1,11,3,N);
B(B_COIL,,Y2,15,1,17,3,);
L(1,2,3,2);
L(5,2,9,2);
L(11,2,15,2);
L(1,0,1,3);
        END_NETWORK_BODY
    END_NET_WORK"""
MIXED = GR_BODY.replace("END_BODY", RUNG.replace("\n", "\r\n") + "\r\nEND_BODY")


class SeriesTests(unittest.TestCase):
    def test_exact_layout_and_heights(self):
        for sep in ("\n", "\r\n"):
            block = RUNG.replace("\n", sep)
            definition = ld.series(block)
            self.assertEqual(definition, dict(contacts=["X1", "/R2"], coil="Y2"))
            for count in (1, 3, 9):
                contacts = [f"/X{i}" for i in range(count)]
                new = ld.replace_series(block, contacts, "R9")
                self.assertEqual(ld.series(new), dict(contacts=contacts, coil="R9"))
                self.assertEqual(ld.replace_series(new, **definition), block)
                ld.verify_device_changes(block, new)
                self.assertIn("合成测试", new)

    def test_preserve_other_networks_and_titles(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            raw = native(hardware={"gr_body": MIXED})
            source = root / "gr.pro"
            source.write_bytes(raw)
            w = Workspace([root], output=root / "out")
            w.load(source)
            item, _, old = w.network("Main", 2)
            meta, _ = ld.network(w.current, item, 2, old[0], True)
            self.assertTrue(meta["series_editable"])
            token = sha(old[0])
            ws1 = w.network("Main", 1)[2][0]
            self.assertRaises(ValueError, w.set_ld_gr_rung, "Main", 1, ["X0"], "Y1", sha(ws1))
            result = w.set_ld_gr_rung("Main", 2, ["X2", "/R4", "X3"], "Y5", token)
            self.assertTrue(result["requires_full_compile"])
            self.assertRaisesRegex(ValueError, "摘要", w.set_ld_gr_rung, "Main", 2, ["X1"], "R0", token)
            w.set_ld_gr_device("Main", 1, 1, 3, "X3", sha(ws1))
            out = w.save("update", w.preview()["diff_sha256"])
            self.assertEqual(source.read_bytes(), raw)
            p = Project(Path(out["path"]).read_bytes())
            a, b = networks(p.sources[3])
            self.assertEqual(a[0], ws1.replace("XC,", "X3,"))
            self.assertEqual(ld.series(b[0]), dict(contacts=["X2", "/R4", "X3"], coil="Y5"))
            self.assertEqual(sha(b[0]), result["network_sha256"])
            self.assertEqual(p.address_comments, w.original.address_comments)

    def test_disallow_damaged_geometry_and_other_changes(self):
        for block in [
            RUNG.replace("L(5,", "L(4,"),
            RUNG.replace("3,1,", "4,1,"),
            RUNG.replace("3 ;", "4 ;"),
            RUNG.replace("17,3,);", "17,3,S);"),
            RUNG.replace("L(1,0,1,3);", ""),
            RUNG.replace("X1,", "DT1,"),
        ]:
            self.assertIsNone(ld.series(block))
            self.assertRaises(ValueError, ld.replace_series, block, ["X2"], "Y1")
        for contacts, coil in [
            ([], "Y1"),
            (["X0"] * 10, "R1"),
            (["X1"], "X1"),
            (["//R2"], "R4"),
            (["R1,\nL("], "Y2"),
            (["X1", "/R2"], "Y2"),
        ]:
            self.assertRaises(ValueError, ld.replace_series, RUNG, contacts, coil)
        new = ld.replace_series(RUNG, ["X1"], "Y0")
        for bad in [
            new.replace("合成", "改动"),
            new + "\ntext",
            new + "\n" + RUNG,
            new.replace("L(5,", "L(7,"),
        ]:
            self.assertRaises(ValueError, ld.verify_device_changes, RUNG, bad)
