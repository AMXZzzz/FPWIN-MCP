"""Only generated records. Real Panasonic samples stay on the workstation."""

import json
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from struct import pack

from fpwin_mcp.asc import AscProject
from fpwin_mcp.project import Project
from fpwin_mcp.sfc import decode, read_chart
from fpwin_mcp.structure import LISTED_75, StructureProject, dut, inspect
from fpwin_mcp.workspace import Workspace
from tests.samples import asc

ROOT = Path(__file__).resolve().parents[1]

DUTS = """TYPE Leaf:
 STRUCT
   value: DINT := 2;
 END_STRUCT;
END_TYPE
TYPE Branch:
 STRUCT
   data: ARRAY [-1..2, 0..9] OF Leaf;
   more: ARRAY [0..7] OF ARRAY [1..N] OF leaf;
 END_STRUCT;
END_TYPE
"""


def counted(s):
    b = s.encode("utf-16le")
    return pack("<I", len(b) // 2) + b


def chart(rows, legacy=False):
    header = bytearray(60)
    header[16:20] = pack("<I", max(rows) - 1)
    for i in range(2, max(rows) + 1):
        link = rows[i][2] if i in rows else ()
        header += pack("<5I", *link, *([0] * (5 - len(link))))
    if legacy:
        header += bytes(4)
    marker = pack("<I", 0x467312AA) + (pack("<IIH", 1, 1, 0) if legacy else bytes(4))
    for i, (kind, name, _, *details) in rows.items():
        header += marker + pack("<II", i, kind) + counted(name + "\0")
        header += details[0] if details else bytes(8)
    if legacy:
        header += marker + pack("<II", 0, 8)
    return bytes(header)


def fixture(legacy=True, old_body=False):
    def record(t, b):
        return pack("<H4I", 0xFAFA, 18 + len(b), len(b), t, 0) + b

    def obj(k, parent, t, s):
        return record(2, pack("<III", k, parent, t) + bytes(11) + counted(s))

    def data(k, b):
        comp = zlib.compress(b)
        return record(6, pack("<IIiI", k, 0, -4 - len(comp), len(b)) + comp)

    graph = chart(
        {
            3: (1, "", (0, 6)),
            6: (2, "起始", (3, 7), pack("<II", 0, 1) + counted("run\tN\t\r\n\0")),
            7: (8, "ready", (6, 8), pack("<II", 1, 10) + counted("LD\0") + bytes(4)),
            8: (6, "完成", (7, 0)),
        },
        legacy or old_body,
    )
    prefix = b"SC!VERS\0ab6.00.00\0" if legacy else b"Pro!Vers:\x007.7.5.0\0PLC!Type:\0Mock\0"
    return b"".join(
        [
            prefix,
            obj(1, 0, 0, "Demo"),
            obj(2, 1, 4, "POUs"),
            data(2, pack("<II", 1, 3)),
            obj(3, 2, 15, "Chart"),
            data(3, bytes(0 if legacy else 84) + pack("<II", 4, 5)),
            obj(4, 3, 11, "Declaration"),
            data(4, bytes(8)),
            obj(5, 3, 8, "Body"),
            data(5, graph),
            obj(6, 5, 9, "Actions"),
            obj(7, 5, 10, "Transitions"),
            obj(8, 5, 33, "Steps"),
            obj(9, 6, 6, "run"),
            data(9, "BODY\r\nEND_BODY".encode("utf-16le")),
            obj(10, 7, 6, "ready"),
            data(10, "BODY\r\nEND_BODY".encode("utf-16le")),
        ]
    )


def sc_fixture(version="7.5.1.0"):
    def tag(key, nxt, prev):
        return (
            pack("<H5IHHI", 0xFEFE, 50, 28, 0, nxt, prev, key, 1, 1)
            + b"SC!VERS\0\x30\x84"
            + version.encode("ascii")
            + b"\0\xa2\x0f"
        )

    body = fixture().removeprefix(b"SC!VERS\0ab6.00.00\0")
    return bytes(32) + tag(4, 82, 0) + tag(5, 0, 32) + body


class StructureTests(unittest.TestCase):
    def test_old_directory_all_75_labels_and_controls(self):
        for version in (*LISTED_75, "7.2.3.0", "7.6.0.0"):
            with self.subTest(version=version):
                raw = sc_fixture(version)
                p = StructureProject(raw)
                meta = inspect(p)
                self.assertEqual(meta["version_source"], "SC!VERS")
                self.assertEqual(meta["version"], version)
                self.assertIsNone(meta["plc"])
                self.assertTrue(meta["inspection_only"])
                self.assertEqual(meta.get("listed_release", False), version in LISTED_75)
                self.assertTrue(
                    read_chart(p, p.find("Chart"), transitions_only=True)["items"][0]["linked"]
                )
                self.assertEqual(inspect(p, "source", "#9")["items"][0], "BODY\r\n")
                self.assertFalse(hasattr(p, "render"))
                with self.assertRaises(ValueError):
                    Project(raw)

    def test_reject_incomplete_or_inconsistent_old_directory(self):
        raw = sc_fixture()
        for invalid in (
            raw.replace(b"7.5.1.0", b"7.5.0.1", 1),
            raw.replace(b"7.5.1.0", b"6.00.00", 1),
            raw.replace(b"7.5.1.0", b"7.7.5.0"),
            raw.replace(b"SC!VERS", b"missing", 1),
            raw[:46] + pack("<I", 81) + raw[50:],
            raw[:100] + pack("<I", 33) + raw[104:],
            raw[:82] + raw[132:],
            raw + raw[32:82],
            b"SC!VERS\0ab7.5.1.0\0" + raw[132:],
        ):
            with self.assertRaises(ValueError):
                StructureProject(invalid)

    def test_upgraded_sfc_can_keep_legacy_body(self):
        p = StructureProject(fixture(False, old_body=True))
        self.assertEqual(p.version, "7.7.5.0")
        report = read_chart(p, p.find("Chart"), transitions_only=True)
        self.assertEqual(report["resolved_conditions"], 1)
        self.assertEqual(report["items"][0]["condition"], dict(kind="body", body_id=10))

    def test_direct_boolean_and_unresolved_transitions(self):
        from fpwin_mcp.sfc import _condition

        var = dict(name="Ready", type="BOOL", id=20, scope="VAR")
        node = dict(name="ready", body_resolved=False)
        result = _condition(node, {"ready": [var]})
        self.assertEqual((result["kind"], result["variable_id"]), ("variable", 20))
        for matches in ([], [var, var], [var | {"type": "WORD"}]):
            self.assertEqual(_condition(node, {"ready": matches})["kind"], "unresolved")
        self.assertEqual(_condition(node | dict(body_id=9), {"ready": [var]})["reason"], "missing_body")
        for name, kind in (
            ("%IX0.0", "address"),
            ("R0", "address"),
            ("FALSE", "constant"),
            ("a AND b", "unresolved"),
        ):
            self.assertEqual(_condition(node | dict(name=name), {})["kind"], kind)

    def test_legacy_and_current_sfc(self):
        for legacy in (True, False):
            data = fixture(legacy)
            p = StructureProject(data)
            self.assertEqual(inspect(p)["languages"], {"SFC": 1})
            with self.assertRaises(ValueError):
                Project(data)
            self.assertFalse(hasattr(p, "render"))
            r = read_chart(p, p.find("Chart"))
            self.assertEqual(r["items"][1]["actions"][0]["body_id"], 9)
            t = r["items"][2]
            self.assertEqual((t["from_steps"], t["to_steps"], t["body_resolved"]), ([6], [8], True))
            self.assertEqual(inspect(p, "source", "#10")["items"][0], "BODY\r\n")
            self.assertEqual(read_chart(p, p.find("#3"), transitions_only=True)["total"], 1)
            with self.assertRaises(ValueError):
                inspect(p, "source", "#1")

    def test_split_join_and_jump(self):
        rows = {
            2: (2, "A", (0, 3)),
            3: (8, "T1", (2, 4)),
            4: (11, "", (3, 0, 5)),
            5: (13, "", (0, 6, 7, 4)),
            6: (6, "B", (5, 9)),
            7: (13, "", (0, 8, 0, 5)),
            8: (6, "C", (7, 10)),
            9: (14, "", (6, 0, 10)),
            10: (14, "", (8, 0, 11, 9)),
            11: (12, "", (0, 12, 0, 10)),
            12: (8, "T2", (11, 13)),
            13: (9, "A", (12, 0)),
        }
        nodes, _ = decode(chart(rows))
        self.assertEqual(nodes[3]["to_steps"], [6, 8])
        self.assertEqual(nodes[12]["from_steps"], [6, 8])
        self.assertEqual(nodes[12]["to_steps"], [2])
        rows[13] = (9, "missing", (12, 0))
        self.assertFalse(decode(chart(rows))[0][12]["linked"])

    def test_chart_rejects_damage(self):
        data = chart({2: (2, "A", (0, 3)), 3: (8, "T", (2, 4)), 4: (3, "", (3, 0))}, True)
        for blob in (b"", data[:-1], data[:16] + bytes([255]) * 4 + data[20:], data + b"?"):
            with self.assertRaises(ValueError):
                decode(blob, True)

    def test_task_details_and_tree(self):
        p = StructureProject((ROOT / "demo/Mixed.pro").read_bytes())
        r = inspect(p, "tasks", limit=1)
        self.assertEqual((r["total"], r["next_offset"]), (27, 1))
        first = r["items"][0]
        self.assertEqual(first["programs"], ["Program_1"])
        self.assertEqual(first["bindings"][0]["program"], "Program_1")
        self.assertEqual(first["priority"], "31")
        self.assertEqual(inspect(p, "tree", "Program_1")["items"][0]["parent_id"], 7)

    def test_dut_arrays_and_depth(self):
        p = AscProject(asc(DUTS), ".asc")
        result = dut(p, "Branch")
        self.assertEqual(
            [v["path"] for v in result["items"]], ["data", "data[].value", "more", "more[].value"]
        )
        self.assertEqual(result["items"][0]["dimensions"][0]["lower"], "-1")
        self.assertEqual(result["items"][2]["dimensions"][1]["upper"], "N")
        self.assertTrue(dut(p, "Branch", 1)["incomplete"])
        self.assertEqual(dut(p, "Branch", offset=1, limit=1)["next_offset"], 2)

    def test_cycle(self):
        p = AscProject(asc(DUTS.replace("DINT := 2", "Branch")), ".asc")
        r = dut(p, "Leaf")
        self.assertTrue(r["incomplete"])
        self.assertEqual(r["items"][1]["resolution"], "cycle")

    def test_isolated_path(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "test.pro").write_bytes(fixture())
            (folder / "source.asc").write_bytes(asc())
            w = Workspace([folder], read_only=True)
            w.load("source.asc")
            self.assertEqual(inspect(w.inspection("test.pro"))["version"], "6.00.00")
            self.assertEqual(w.path.name, "source.asc")
            with self.assertRaises(ValueError):
                w.inspection("../outside.pro")
            with self.assertRaises(ValueError):
                inspect(w.current, "tasks")

    def test_without_site_packages(self):
        out = subprocess.check_output(
            [
                sys.executable,
                "-B",
                "-S",
                "-X",
                "utf8",
                "-m",
                "fpwin_mcp.structure",
                "demo/Mixed.pro",
                "--view",
                "tasks",
                "--limit",
                "1",
            ],
            cwd=ROOT,
        )
        self.assertEqual(json.loads(out)["items"][0]["programs"], ["Program_1"])
