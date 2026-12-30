"""Cross-check generated LD_GR rungs against both Pro7 7.7.5 offline imports."""

import hashlib
import unittest

from examples.verify_v023 import catalog_networks
from fpwin_mcp import gr7_ladder, ld_gr_catalog, ld_gr_redraw
from fpwin_mcp.fpx_catalog import FORMATS


def make(spec):
    height, body = ld_gr_redraw._draw(**spec, newline="\r\n")
    return (
        "    NET_WORK\r\n"
        "        NETWORK_TYPE := NWTYPELDGR ;\r\n"
        "        NETWORK_LABEL :=  ;\r\n"
        "        NETWORK_TITLE :=  ;\r\n"
        f"        NETWORK_HEIGHT := {height} ;\r\n"
        "        NETWORK_BODY\r\n" + body + "        END_NETWORK_BODY\r\n    END_NET_WORK"
    )


def examples():
    for spec in catalog_networks():
        out = spec["outputs"][0]
        if out["function"] == "F309":
            out["operands"][0] = "REAL#3.5"
        yield out["function"], spec


class ImportedCatalog(unittest.TestCase):
    def test_measured_rungs(self):
        # SHA256 of all 55 application networks joined as UTF-8 with native CRLF.
        # Identical for FP0R16 / FP-XH T before and after both full rebuilds.
        source = "".join(make(spec) for _, spec in examples())
        self.assertEqual(
            hashlib.sha256(source.encode()).hexdigest(),
            "f3e7f85ad6884e80ac707f374b36ba5c7ce013c6da08a24071476d43f3c4b7ad",
        )
        self.assertEqual(set(ld_gr_catalog.PINS), {f"F{n}" for n in FORMATS})

    def test_reversible(self):
        for name, spec in examples():
            with self.subTest(name=name):
                original = make(spec)
                self.assertEqual(ld_gr_redraw.definition(original), spec)
                (row,) = [v for v in gr7_ladder.scan(original) if v["kind"] == "B_F"]
                self.assertEqual(row["pins"][0]["name"], "EN")
                new = ld_gr_redraw.replace(original, ["/R1", "X2"], spec["outputs"])
                gr7_ladder.verify_device_changes(original, new)
                self.assertEqual(ld_gr_redraw.replace(new, **spec), original)
                self.assertIsNone(ld_gr_redraw.definition(original.replace("?DEN", "?Dz")))

    def test_range_and_literal(self):
        rungs = {k: make(v) for k, v in examples()}
        for code, index, first, last in [
            (8, -1, 16, 19),
            (90, -1, 16, 17),
            (92, 0, 0, 1),
            (93, 0, 0, 3),
            (94, -1, 16, 19),
            (96, -1, 4, 8),
            (97, -1, 4, 9),
            (109, -1, 16, 19),
            (111, -1, 16, 19),
            (314, 0, 0, 1),
        ]:
            with self.subTest(code=code):
                entry = gr7_ladder.dt_ranges(rungs[f"F{code}"])[index]
                self.assertEqual((entry["start"], entry["last"]), (first, last))
        bad = rungs["F97"].replace("DDT4", "DT4")
        self.assertIsNone(ld_gr_redraw.definition(bad))
        self.assertEqual(len(gr7_ladder.dt_ranges(bad)), 3)
        self.assertIsNone(ld_gr_redraw.definition(rungs["F89"].replace("DDT16", "DDT18")))
        out = dict(function="F309", operands=["REAL#-0.2", "DT20"])
        change = ld_gr_redraw.replace(rungs["F309"], ["X0"], [out])
        self.assertIn("B(B_VARIN,,-0.2000000,", change)
        self.assertEqual(ld_gr_redraw.definition(change)["outputs"], [out])
