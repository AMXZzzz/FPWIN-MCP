"""Conservative offline matching under insertions, moves, duplicate names and large PBs."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from examples.verify_v021 import server
from fpwin_mcp import gr7_readback as rb
from fpwin_mcp.fpx import CELL, Native
from fpwin_mcp.fpx_defaults import MODELS, defaults
from fpwin_mcp.fpx_program import _compile
from fpwin_mcp.fpx_project import Block, _address_table, _assemble, _encode
from fpwin_mcp.gr7 import Gr7File
from fpwin_mcp.workspace import Workspace
from tests.test_gr7_readback import body


def rung(n):
    return dict(contacts=[f"R{n // 16:X}"], coil=f"R{n % 16:X}")


def pb(name, *rungs, enabled=True):
    return dict(name=name, networks=list(rungs) or [rung(0)], enabled=enabled)


def project(data):
    obj = Gr7File(bytes(data))
    obj.decoded = Native(bytes(data))
    return obj


def compare(a, b, offset=0, limit=100, alignment_offset=0):
    ws = Mock()
    ws.read.side_effect = [project(a), project(b)]
    return rb.compare(ws, "a.fpx", "b.fpx", offset, limit, alignment_offset)


def assemble(blocks):
    profile = MODELS["FP0R16"]
    return _assemble(profile, blocks, defaults(profile), _address_table({}))


def large_data(count):
    # Use native PB records to exceed the small JSON authoring limit.
    block = Block.new(dict(name="Long"))
    block.records = [
        _compile(dict(contacts=[f"R{i // 256:X}", f"R{(i // 16) % 16:X}"], coil=f"R{i % 16:X}"))
        for i in range(count)
    ]
    original = assemble([block])
    block.records.insert(0, _compile({}))
    return original, assemble([block])


class AlignmentTests(unittest.TestCase):
    def test_position_report_preserved_and_paging_independent(self):
        a = body(rung(1), rung(2), rung(3))
        b = body(rung(4), rung(1), rung(2), rung(3))
        report = compare(a, b)
        hint = report.pop("alignment")
        self.assertEqual(report, compare(a, b, alignment_offset=None))
        self.assertEqual(report["counts"]["network"], 4)
        self.assertTrue(hint["advisory_only"])
        self.assertEqual(hint["total"], 2)
        self.assertEqual(hint["items"][0]["kind"], "network_readback_only")
        self.assertEqual(hint["items"][0]["readback_position"], 1)
        self.assertEqual(hint["items"][0]["readback"]["steps"], 2)
        self.assertEqual(hint["items"][1]["kind"], "network_shifted")
        self.assertEqual(hint["items"][1]["length"], 3)
        self.assertEqual(hint["counts"]["network_reordered"], 0)
        for i in range(3):
            r = compare(a, b, offset=2, limit=1, alignment_offset=i)
            self.assertEqual(r["items"], report["items"][2:3])
            self.assertEqual(r["alignment"]["items"], hint["items"][i : i + 1])
            self.assertEqual(r["alignment"]["first_difference"], hint["items"][0])
            self.assertEqual(r["alignment"]["next_offset"], 1 if i == 0 else None)
        for invalid in [-1, True, 1.2]:
            self.assertRaises(ValueError, compare, a, b, alignment_offset=invalid)

    def test_deleted_net_and_reordered_runs(self):
        src = body(*(rung(i) for i in [1, 2, 3, 4, 5]))
        copy = body(*(rung(i) for i in [4, 5, 1, 2]))
        hint = compare(src, copy)["alignment"]
        self.assertTrue(hint["complete"])
        self.assertEqual(hint["counts"]["network_matched"], 4)
        self.assertEqual(hint["counts"]["network_reordered"], 4)
        self.assertEqual(hint["first_difference"]["reference_position"], 3)
        self.assertEqual(hint["first_difference"]["kind"], "network_reference_only")
        self.assertEqual(
            [(i["reference_position"], i["readback_position"], i["length"]) for i in hint["items"][1:]],
            [(1, 3, 2), (4, 1, 2)],
        )

    def test_block_changes_case_and_enable_flags(self):
        a = body(programs=[pb("Init"), pb("Run", rung(1), rung(2)), pb("Off")])
        b = body(programs=[pb("RUN", rung(2), enabled=False), pb("Init"), pb("New")])
        hint = compare(a, b)["alignment"]
        self.assertEqual(hint["counts"]["pb_reordered"], 2)
        self.assertEqual(hint["counts"]["pb_matched"], 2)
        self.assertEqual(hint["counts"]["network_matched"], 2)
        self.assertEqual(hint["counts"]["pb_metadata"], 1)
        self.assertEqual(hint["counts"]["network_reference_only"], 1)
        rows = {row["kind"]: row for row in hint["items"]}
        self.assertEqual(rows["pb_reference_only"]["reference"]["name"], "Off")
        self.assertEqual(rows["pb_readback_only"]["readback"]["name"], "New")
        self.assertEqual(rows["pb_metadata"]["readback"]["enable_flags"], [0, 0])
        self.assertEqual(
            (
                rows["network_reference_only"]["reference_pb"],
                rows["network_reference_only"]["readback_pb"],
            ),
            (2, 1),
        )

    def test_duplicate_names_and_words_are_never_paired(self):
        a = assemble([Block.new(pb("Main")), Block.new(pb("MAIN"))])
        hint = compare(a, body(programs=[pb("Main")]))["alignment"]
        self.assertFalse(hint["complete"])
        self.assertTrue(hint["ambiguous"])
        self.assertEqual(hint["counts"]["pb_matched"], 0)
        self.assertEqual(hint["networks_examined"], 0)
        self.assertEqual(hint["items"][0]["reference_positions"], [1, 2])
        a = body(*([rung(1)] * 25))
        b = body(rung(1))
        hint = compare(a, b)["alignment"]
        self.assertEqual(hint["total"], 1)
        self.assertEqual(hint["counts"]["network_matched"], 0)
        self.assertEqual(hint["items"][0]["reference_count"], 25)
        self.assertEqual(len(hint["items"][0]["reference_positions"]), rb.SAMPLE_POSITIONS)
        self.assertEqual(hint["items"][0]["readback_positions"], [1])

    def test_grid_change_after_shift(self):
        a = body(rung(1), rung(2))
        b = body(rung(3), rung(1), rung(2))
        grid = Native(bytes(b)).networks[0][1].grid + 12
        size = CELL.size
        b[grid : grid + 2 * size] = b[grid + size : grid + 2 * size] + b[grid : grid + size]
        hint = compare(a, b)["alignment"]
        row = next(r for r in hint["items"] if r["kind"] == "network_grid_changed")
        self.assertEqual((row["reference_position"], row["readback_position"]), (1, 2))
        self.assertEqual(row["first_cell"], dict(row=1, column=1))

    def test_comment_rows_and_opaque_records(self):
        a = body(dict(comment="甲"), dict(comment="乙"), rung(1))
        b = body(dict(comment="乙"), dict(comment="甲"), rung(1))
        hint = compare(a, b)["alignment"]
        self.assertEqual(hint["counts"]["network_matched"], 3)
        self.assertEqual(hint["counts"]["network_reordered"], 2)
        b[Native(bytes(b)).sections[62][0] + 8 + 4] = 1
        other = compare(a, b)["alignment"]
        self.assertTrue(other["ambiguous"])
        self.assertEqual(other["counts"]["network_matched"], 1)
        self.assertEqual(other["counts"]["network_reference_only"], 0)
        self.assertTrue(any(row.get("reason") == "unidentified" for row in other["items"]))

    def test_bounded_large_insert(self):
        a, b = large_data(4096)
        report = compare(a, b, limit=2)
        hint = report["alignment"]
        self.assertEqual(report["counts"]["network"], 4097)
        self.assertEqual(hint["total"], 2)
        self.assertEqual(hint["counts"]["network_shifted"], 4096)
        self.assertTrue(hint["complete"])
        for key in ("MAX_ALIGNMENT_PAIR", "MAX_ALIGNMENT_NETWORKS", "MAX_ALIGNMENT_BYTES"):
            with self.subTest(key=key), patch.object(rb, key, 10):
                limited = compare(a, b, limit=2)
                self.assertEqual(limited["counts"], report["counts"])
                self.assertTrue(limited["alignment"]["budget_exhausted"])
                self.assertFalse(limited["alignment"]["complete"])
                self.assertEqual(limited["alignment"]["first_difference"]["kind"], "skipped")

    def test_stdio_alignment(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        params = root / "local.fpxparam"
        params.write_bytes(os.urandom(32))
        ws = Workspace([root], read_only=True, fpx_profile=params)
        for name, data in [("left.fpx", body(rung(1))), ("right.fpx", body(rung(2), rung(1)))]:
            (root / name).write_bytes(_encode(bytes(data), ws.fpx_provider))
        args = dict(reference_path="left.fpx", readback_path="right.fpx", alignment_offset=1, limit=1)

        async def run():
            async with server(
                "fpwin_mcp", "--root", str(root), "--read-only", "--fpx-profile", str(params)
            ) as (_, call):
                self.assertEqual(await call("compare_gr7_readback", **args), rb.compare(ws, **args))

        asyncio.run(run())
