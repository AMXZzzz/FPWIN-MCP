"""Synthetic Pro7 7.7.5 fixtures. No IDE, third-party projects or external libraries needed."""

import struct
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp.analysis import calls
from fpwin_mcp.compatibility import symbols
from fpwin_mcp.pmx_usage import runtime_writes
from fpwin_mcp.pro7 import diagnostics
from fpwin_mcp.project import PRO775, VERSION, Project, Record, networks, st_code, uint
from fpwin_mcp.slots import LEAF, PAGE, grow_body
from fpwin_mcp.sul import SulLibrary
from fpwin_mcp.workspace import Workspace, sha
from tests.samples import HEADER, LD, ST, archive, native

CODE = "(* 赋值 *) DT100 := 1234;\nDT101 := DT100 + 2;"
NET = """    NET_WORK
        NETWORK_TYPE := NWTYPEST ;
        NETWORK_LABEL :=  ;
        NETWORK_TITLE := 内嵌 ;
        NETWORK_BODY
{code}
        END_NETWORK_BODY
    END_NET_WORK
"""


def mixed(code=CODE, blank=False, lang="LD"):
    program = LD.replace("'LD'", f"'{lang}'").replace("NWTYPELD", "NWTYPE" + lang)
    if blank:
        program = program.replace(next(x for x in LD.splitlines() if "B(B_FB," in x), "L(1,0,1,5);")
    return program.replace("END_BODY", NET.format(code=code) + "END_BODY")


def sample(text=None, suffix=b"\x00", lib=None, room=1600):
    text = mixed() if text is None else text
    body = text[text.index("BODY\n") : text.index("END_PROGRAM")].replace("\n", "\r\n")
    raw = native(lib, room, {"graphic": (7 if "'FBD'" in text else 6, body, suffix)})
    return b"SC!VERS\0\0\0" + PRO775.encode() + b"\0" + raw.replace(VERSION.encode(), PRO775.encode())


def export(text):
    return (HEADER.replace(VERSION, PRO775) + text).encode("utf-8-sig")


class MixedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.out = self.root / "out"
        self.w = Workspace([self.root], self.out)

    def opened(self, data, name="original.pro"):
        path = self.root / name
        path.write_bytes(data)
        self.w.load(name)
        return path

    def test_native_body_and_wrapper_preservation(self):
        for lang, suffix in (("LD", b"\0"), ("FBD", b"\1"), ("LD", b"")):
            with self.subTest(lang=lang, suffix=suffix):
                data = sample(mixed(lang=lang), suffix)
                path = self.opened(data)
                w = self.w
                obj, src, old = w.network("Main", 2)
                self.assertEqual(
                    (w.current.version, obj["language"], obj["networks"]), (PRO775, lang, 2)
                )
                self.assertEqual(st_code(old[0]), (CODE + "\n").replace("\n", "\r\n"))
                w.set_st_network("Main", 2, "IF TRUE THEN\n DT100 := 888;\nEND_IF;", sha(old[0]))
                updated = w.network("Main", 2)[2][0]
                self.assertEqual(updated.replace(st_code(updated), st_code(old[0])), old[0])
                self.assertEqual(networks(src)[0][0], w.network("Main", 1)[2][0])
                self.assertEqual(w.current.ladder_suffixes[3], suffix or b"\0")
                self.assertEqual(w.current.tasks, w.original.tasks)
                self.assertEqual(w.current.sources[7], w.original.sources[7])
                self.assertEqual(path.read_bytes(), data)
                w.discard()

    def test_insert_positions_and_network_digest(self):
        w = self.w
        self.opened(sample(LD, b""))
        _, src = w.source("Main")
        first = w.insert_st_network("Main", 0, "DT1 := 1;", sha(src), "前置")
        with self.assertRaises(ValueError):
            w.insert_st_network("Main", 1, "DT1 := 2;", sha(src))
        w.insert_st_network("Main", 2, "DT2 := 3;", first["sha256"])
        self.assertEqual(w.current.find("Main")["networks"], 3)
        self.assertEqual(networks(src)[0][0], w.network("Main", 2)[2][0])
        self.assertEqual(first["network_sha256"], sha(w.network("Main", 1)[2][0]))
        self.assertEqual(st_code(w.network("Main", 3)[2][0]), "DT2 := 3;\r\n")
        result = w.save("copy", w.preview()["diff_sha256"])
        self.assertTrue(w.verify_saved(result["path"])["same_objects"])

    def test_reject_stale_malformed_or_ambiguous_edits(self):
        self.opened(sample())
        w = self.w
        _, src, old = w.network("Main", 2)
        graph = w.network("Main", 1)[2][0]
        for code in ("", "(* unfinished", "\0", "END_NETWORK_BODY\nEND_NET_WORK", "A;\nNET_WORK"):
            with self.assertRaises(ValueError):
                w.set_st_network("Main", 2, code, sha(old[0]))
        with self.assertRaises(ValueError):
            w.set_st_network("Main", 1, CODE, sha(graph))
        with self.assertRaises(ValueError):
            w.set_network("Main", 2, old[0].replace("内嵌", "改名"), sha(old[0]))
        with self.assertRaises(ValueError):
            w.set_network("Main", 1, old[0], sha(graph))
        with self.assertRaises(ValueError):
            w.insert_st_network("Main", 0, CODE, sha(src), "a;\nEND_BODY")
        self.assertFalse(w.dirty)
        w.set_network("Main", 2, old[0].replace("1234", "2345"), sha(old[0]))
        with self.assertRaises(ValueError):
            w.set_st_network("Main", 2, CODE, sha(old[0]))
        with self.assertRaises(ValueError):
            w.downgrade_plan()
        self.assertIn("2345", w.source("Main")[1])

    def test_legacy_versions_unchanged(self):
        for version in (VERSION, "7.7.4.1"):
            data = sample(LD, b"").replace(PRO775.encode(), version.encode())
            self.opened(data)
            w = self.w
            _, src, net = w.network("Main", 1)
            with self.assertRaises(ValueError):
                w.insert_st_network("Main", 0, CODE, sha(src))
            with self.assertRaises(ValueError):
                w.downgrade_plan()
            w.set_network("Main", 1, net[0].replace("计数测试", "可用"), sha(net[0]))
            self.assertEqual(w.current.version, version)
            self.assertEqual(w.current.ladder_suffixes, {})
            w.discard()
            with self.assertRaises(ValueError):
                Project(sample(suffix=b"").replace(PRO775.encode(), version.encode()))
        with self.assertRaises(ValueError):
            Project(sample(suffix=b"\2"))
        with self.assertRaises(ValueError):
            Project(sample(mixed().replace("NWTYPEST", "NWTYPEFBD")))

    def test_asc_zip_sul(self):
        text = mixed()
        asc = export(text)
        lib = SulLibrary.create(101, [text.replace("PROGRAM", "FUNCTION_BLOCK")], PRO775)
        for ext, data in [("asc", asc), ("zip", archive([("test.asc", asc)])), ("sul", lib.binary)]:
            with self.subTest(ext=ext):
                path = self.opened(data, f"mixed.{ext}")
                w = self.w
                _, _, old = w.network("Ladder", 2)
                change = w.set_st_network("Ladder", 2, "DT10 := 8;", sha(old[0]))
                w.insert_st_network("Ladder", 1, CODE, change["sha256"])
                result = w.save("copy_" + ext, w.preview()["diff_sha256"])
                self.assertEqual(w.current.version, PRO775)
                self.assertEqual(w.current.find("Ladder")["networks"], 3)
                self.assertTrue(w.verify_saved(result["path"])["same_binary"])
                self.assertEqual(path.read_bytes(), data)
        with self.assertRaises(ValueError):
            self.opened(
                archive([("mixed.asc", asc), ("legacy.asc", (HEADER + ST).encode("utf-8-sig"))]),
                "bad.zip",
            )

    def test_network_line_locations(self):
        code = "(* fb() *)\nfb(bRun := sys_bIsFirstScan);\nF385_POS_WRITE_DATA();"
        self.opened(export(ST + mixed(code)), "symbols.asc")
        p = self.w.current
        obj = p.find("Ladder")
        refs = [r for r in calls(p, p.sources) if r["caller"] == "Ladder"]
        self.assertEqual([(r["network"], r.get("line")) for r in refs], [(1, None), (2, 2)])
        found = list(symbols(obj, p.sources[obj["id"]], {}, {}))
        self.assertIn(("variable", "sys_bIsFirstScan", dict(network=2, line=2)), found)
        writes = runtime_writes(p)
        self.assertEqual([(r["network"], r["line"]) for r in writes], [(2, 3)])
        for msg in (
            "<Ladder: 本体>\n警告 C1234 (网格2, 行3)",
            "<Ladder: Body>\nWarning C1234 (Network 2, Line 3)",
        ):
            d = diagnostics(msg.encode("utf-16"), p)[0]
            self.assertEqual((d["network_type"], d["network"], d["line"]), ("ST", 2, 3))

    def test_downgrade_st_keep_source_and_require_rebuild(self):
        data = sample(mixed("IF TRUE THEN\n DT1 := 1;\nEND_IF;", True))
        src = self.opened(data)
        w = self.w
        plan, p, _ = w.downgrade_plan()
        self.assertTrue(plan["can_save"], plan)
        self.assertEqual(plan["conversions"][0]["method"], "standalone_st")
        self.assertEqual(p.version, VERSION)
        self.assertEqual(p.objects[5][2], 26)
        self.assertEqual(p.entries[3]["language"], "ST")
        self.assertIn("END_IF;", p.sources[3])
        self.assertEqual(p.tasks, w.current.tasks)
        self.assertNotIn(PRO775.encode(), p.binary)
        with self.assertRaises(ValueError):
            w.save_downgrade("legacy", "invalid")
        self.assertFalse(self.out.exists())
        result = w.save_downgrade("legacy", plan["plan_sha256"])
        self.assertTrue(result["requires_full_compile"])
        self.assertFalse(result["verified_in_target_ide"])
        self.assertFalse(result["compiled_by_mcp"])
        self.assertEqual(result["candidate_sha256"], result["sha256"])
        self.assertEqual(Path(result["path"]).read_bytes(), p.binary)
        self.assertEqual(w.path, src)
        self.assertEqual(src.read_bytes(), data)
        self.assertTrue(w.verify_saved(result["path"])["same_objects"])
        with self.assertRaises(ValueError):
            w.save_downgrade("legacy", plan["plan_sha256"])

    def test_downgrade_mixed_simple_assignments(self):
        self.opened(sample())
        plan, p, _ = self.w.downgrade_plan()
        self.assertTrue(plan["can_save"], plan)
        self.assertEqual(plan["conversions"][0]["method"], "ld_e_move")
        self.assertEqual(p.entries[3]["networks"], 3)
        self.assertFalse(p.ladder_suffixes)
        first, second, third = networks(p.sources[3])
        self.assertEqual(first[0], self.w.network("Main", 1)[2][0])
        self.assertIn("B(B_VARIN,,1234,", second[0])
        self.assertIn("B(B_VAROUT,,DT100,", second[0])
        self.assertIn("B(B_VARIN,,DT100 + 2,", third[0])
        self.assertIn("B(B_VAROUT,,DT101,", third[0])
        self.assertNotIn("NWTYPEST", p.sources[3])

    def test_downgrade_blockers(self):
        for text, reason in [
            (mixed("IF TRUE THEN a := 1; END_IF;"), "manual_conversion"),
            (mixed(lang="FBD"), "manual_conversion"),
            (mixed().replace("NETWORK_LABEL :=  ;", "NETWORK_LABEL := L1 ;"), "manual_conversion"),
            (
                mixed().replace("NETWORK_LABEL", "NETWORK_DISABLED := TRUE ;\nNETWORK_LABEL"),
                "manual_conversion",
            ),
            (mixed("a := EQ_REAL(x, y);", True), "new_instruction"),
            (mixed("IF IsPLCType16Bit() THEN a := 1; END_IF;", True), "new_instruction"),
            (LD.replace("B_FB,FB_Count!", "B_F,E_EQ_EPSILON-2!"), "new_instruction"),
            (mixed("s := '中文';", True), "non_ascii_literal"),
            (mixed("s := '$EF';", True), "non_ascii_literal"),
        ]:
            with self.subTest(text=text[-220:]):
                self.opened(sample(text))
                report, p, _ = self.w.downgrade_plan()
                self.assertIn(reason, {r["code"] for r in report["blockers"]})
                self.assertFalse(report["can_save"])
                self.assertIsNone(p)
                with self.assertRaises(ValueError):
                    self.w.save_downgrade("fail", report["plan_sha256"])
        self.assertFalse(self.out.exists())
        self.opened(sample(mixed("(* EQ_REAL() *) s := 'EQ_REAL()';", True)))
        self.assertTrue(self.w.downgrade_plan()[0]["can_save"])

    def test_downgrade_handles_only_known_trailer_and_complete_code(self):
        for data, reason in [
            (sample(suffix=b"\1"), "layout"),
            (sample(mixed("(* unfinished", True)), "invalid_source"),
        ]:
            self.opened(data)
            report, candidate, _ = self.w.downgrade_plan()
            self.assertIn(reason, {item["code"] for item in report["blockers"]})
            self.assertIsNone(candidate)

    def test_downgrade_with_library(self):
        lib = self.root / "lib" / "shared.sul"
        lib.parent.mkdir()
        data = sample(LD, lib=r".\lib\shared.sul")
        for content in (
            None,
            b"unknown",
            SulLibrary.create(101, [mixed().replace("PROGRAM", "FUNCTION_BLOCK")], PRO775).binary,
        ):
            if content is not None:
                lib.write_bytes(content)
            self.opened(data)
            self.assertFalse(self.w.downgrade_plan()[0]["can_save"])
        shared = SulLibrary.create(101, [LD.replace("PROGRAM", "FUNCTION_BLOCK")], PRO775)
        lib.write_bytes(shared.binary)
        self.opened(data)
        plan, copy, _ = self.w.downgrade_plan()
        self.assertTrue(plan["can_save"], plan)
        self.assertEqual(plan["normalized_graphic_records"], 1)
        self.assertEqual(copy.sources, self.w.current.sources)
        result = self.w.save_downgrade("older", plan["plan_sha256"])
        older = SulLibrary((self.out / "older" / "lib" / "shared.sul").read_bytes())
        self.assertEqual(older.version, VERSION)
        self.assertEqual(older.sources, shared.sources)
        self.assertEqual(shared.binary, lib.read_bytes())
        self.assertTrue(self.w.verify_saved(result["path"])["same_libraries"])
        lib.write_bytes(SulLibrary.create().binary)
        with self.assertRaises(ValueError):
            self.w.save_downgrade("stale", plan["plan_sha256"])

    def test_readonly_and_changed_inputs(self):
        src = self.opened(sample())
        ro = Workspace([self.root], read_only=True)
        ro.load(src)
        plan = ro.downgrade_plan()[0]
        self.assertTrue(plan["can_save"])
        with self.assertRaises(ValueError):
            ro.save_downgrade("unknown", plan["plan_sha256"])
        src.write_bytes(sample(LD))
        with self.assertRaises(ValueError):
            self.w.save_downgrade("stale", plan["plan_sha256"])
        self.assertFalse(self.out.exists())
        self.opened(
            sample().replace(b"SC!VERS\0\0\0" + PRO775.encode(), b"SC!VERS\0\0\0" + VERSION.encode())
        )
        self.assertFalse(self.w.downgrade_plan()[0]["can_save"])


class BodyGrowthTests(unittest.TestCase):
    def fixture(self):
        data = bytearray(b"\xff" * PAGE * 15)
        header = PAGE * 9 + 18
        data[header : header + 14] = b"SCCONT_TAB.dat"
        page = PAGE * 10
        start = PAGE * 12
        struct.pack_into("<III", data, 0, len(data) - 1, 0, start + 3 * 64 - 1)
        struct.pack_into("<IIIII", data, header + 255, 2029, 0, 2029, start, start + 128)
        struct.pack_into("<HIIII", data, page, 0xFAFA, PAGE, PAGE - 18, 7, 0)
        struct.pack_into("<HH", data, page + 26, 3, 36)
        data[page + 30 : page + 36] = LEAF
        rows = []
        for i in range(3):
            pos = start + 64 * i
            struct.pack_into("<III", data, page + 36 + 12 * i, pos, i + 1, 0)
            payload = struct.pack("<IIII", i + 1, 0, 0, 0)
            struct.pack_into("<HIIII", data, pos, 0xFAFA, 64, len(payload), 6, pos - 64 if i else 0)
            data[pos + 18 : pos + 34] = payload
            rows.append(Record(pos, 64, payload))
        return data, rows

    def test_relocate_middle_and_grow_tail(self):
        data, (prev, mid, last) = self.fixture()
        end = uint(data, 8) + 1
        pos = grow_body(data, mid, 98)
        self.assertEqual(pos, end)
        self.assertEqual(uint(data, prev.offset + 2), 128)
        self.assertEqual(uint(data, last.offset + 14), prev.offset)
        self.assertEqual(uint(data, PAGE * 10 + 48), pos)
        self.assertEqual(uint(data, pos + 14), last.offset)
        self.assertEqual(uint(data, 8), end + 97)
        self.assertEqual(len(data), PAGE * 15)
        data, (_, _, last) = self.fixture()
        self.assertEqual(grow_body(data, last, 90), last.offset)
        self.assertEqual(uint(data, 8), last.offset + 89)

    def test_bad_index_nonempty_tail_or_insufficient_space(self):
        for offset, required in [(PAGE * 10 + 48, 98), (PAGE * 12 + 192, 98), (0, 98), (None, 10000)]:
            data, (_, mid, _) = self.fixture()
            if offset is not None:
                data[offset] ^= 1
            original = bytes(data)
            with self.assertRaises(ValueError):
                grow_body(data, mid, required)
            self.assertEqual(data, original)
