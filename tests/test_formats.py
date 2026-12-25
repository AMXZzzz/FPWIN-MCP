import codecs
import random
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from zipfile import ZipFile

from fpwin_mcp.analysis import address_issues, calls, validate
from fpwin_mcp.asc import AscProject, clean
from fpwin_mcp.project import Project, address, digest
from fpwin_mcp.workspace import Workspace, diff, sha
from tests.samples import GLOBALS, HEADER, LD, ST, archive, asc, native


class FormatTests(unittest.TestCase):
    def test_tight_st_can_fit_without_moving_or_resizing_the_record(self):
        text = "".join(f"x{i} := a{i} + {i} * {i % 10};\r\n" for i in range(95))
        p = Project(native(room=0, hardware={"source": text}))
        original = p.contents[5]
        edited = "(* SAMPLE *)\r\n" + text
        encoded = edited.encode("utf-16le")
        raw = struct.pack("<I", len(encoded) // 2) + encoded + b"\x01"
        self.assertGreater(len(zlib.compress(raw, 9)), original.capacity - 34)
        output = p.render({3: edited})
        p.verify(output, {3: edited})
        new = Project(output)
        self.assertEqual(new.content(5), raw)
        self.assertEqual(new.contents[5].offset, original.offset)
        self.assertEqual(new.contents[5].capacity, original.capacity)

    def test_diff_without_final_newline(self):
        lines = diff("old", "new", "Main").splitlines()
        self.assertIn("-old", lines)
        self.assertIn("+new", lines)
        self.assertEqual(lines.count(r"\ No newline at end of file"), 2)

    def test_header_and_object_boundaries(self):
        for data in (
            asc(ST.replace("END_FUNCTION_BLOCK", "")),
            asc(ST + ST),
            asc(ST.replace("END_BODY", "")),
            asc(ST.replace("END_PROGRAM", "") + LD),
            asc("(* unclosed"),
            asc(GLOBALS.replace("flag AT", "flag ? AT")),
            b"untagged",
            HEADER.replace("7.7.4.0", "7.7.6.0").encode() + ST.encode(),
        ):
            with self.subTest(data=data[:20]), self.assertRaises(ValueError):
                AscProject(data, ".asc")

    def test_utf16be_and_nested_comments(self):
        src = HEADER + ST
        p = AscProject(codecs.BOM_UTF16_BE + src.encode("utf-16be"), ".asc")
        self.assertEqual(p.find("#1")["name"], "FB_Count")
        self.assertEqual(p.find("main")["id"], 2)
        self.assertEqual(clean("'(*' // xyz"), "'(*'       ")
        self.assertEqual(clean("a (* (* b *) c *) d").split(), ["a", "d"])
        self.assertEqual(len(calls(p, p.sources)), 1)
        self.assertEqual(p.render({2: p.sources[2]}), p.binary)

    def test_zip_rejects_unsafe_or_ambiguous_members(self):
        for name in ("../bad.asc", r"C:\temp\a.asc", "/bad.asc", "A.ASC", "x:alt", "folder./a.asc"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                AscProject(archive([("a.asc", asc()), (name, asc())]), ".zip")
        with self.assertRaises(ValueError):
            AscProject(archive([("readme.txt", b"hi")]), ".zip")
        with self.assertRaises(ValueError):
            AscProject(archive([(str(i), b"") for i in range(257)]), ".zip")

    def test_addresses(self):
        for loc, expected in {
            "%IX0.12": "XC",
            "%QX1.10": "Y1A",
            "%MX0.25.15": "R25F",
            "%MW5.16": "DT16",
            "%MD5.34": "DDT34",
            "%IX0.16": "",
            "NaN.0": "",
            "%MX1.24.5": "",
        }.items():
            self.assertEqual(address(loc), expected)

    def test_call_graph_and_static_diagnostics(self):
        p = AscProject(asc(), ".asc")
        self.assertEqual([i["code"] for i in validate(p, p.sources, {})], ["invalid_address"])
        edges = calls(p, p.sources)
        self.assertEqual(
            [(i["caller"], i["callee"]) for i in edges], [("Main", "FB_Count"), ("Ladder", "FB_Count")]
        )
        self.assertEqual(edges[0]["line"], 2)
        self.assertEqual(edges[1]["network"], 1)
        p = AscProject(
            asc(GLOBALS.replace("NaN.0", "%MW5.13") + ST + LD.replace("?Avalue", "?Bvalue")), ".asc"
        )
        self.assertEqual({i["code"] for i in validate(p, p.sources, {})}, {"address_overlap", "pin_set"})

    def test_array_span_and_unknown_width(self):
        p = AscProject(
            asc(
                GLOBALS.replace("%MW5.10 : INT", "%MW5.10 : ARRAY [1..3] OF INT").replace(
                    "NaN.0 : INT", "%MW5.25 : Unknown"
                )
            ),
            ".asc",
        )
        self.assertEqual(
            {i["code"] for i in address_issues(p)}, {"address_overlap", "unknown_word_span"}
        )

    def test_native_truncation_version_and_invariant(self):
        data = native()
        p = Project(data)
        self.assertEqual(p.sources[3], "a := 1;\r\n")
        changed = {3: "(* 标注 *)\r\n" + p.sources[3]}
        result = p.render(changed)
        self.assertEqual(p.verify(result, changed), digest(result))
        self.assertEqual(len(result), len(data))
        for bad in (data[:40], data[:-1], data.replace(b"7.7.4.0", b"7.7.6.0")):
            with self.assertRaises(ValueError):
                Project(bad)
        with self.assertRaises(ValueError):
            p.verify(result[:-1] + b"!", changed)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        self.root = home / "原始"
        self.root.mkdir()
        self.out = home / "副本"
        self.ws = Workspace([self.root], self.out)
        self.a = self.root / "sample.asc"
        self.a.write_bytes(asc())
        self.z = self.root / "sample.zip"
        self.z.write_bytes(archive())
        self.p = self.root / "sample.pro"
        self.p.write_bytes(native())
        self.ws.load(self.a)

    def stage(self):
        source = self.ws.source("Main")[1]
        return self.ws.set_st("Main", "(* 新增 *)\n" + source, sha(source))

    def save(self, name="check"):
        return Path(self.ws.save(name, self.ws.preview()["diff_sha256"])["path"])

    def test_read_only(self):
        ws = Workspace([self.root], read_only=True)
        ws.load(self.a)
        with self.assertRaises(ValueError):
            ws.set_st("Main", "test", sha(ws.source("Main")[1]))
        with self.assertRaises(ValueError):
            ws.save("candidate", "")
        with self.assertRaises(ValueError):
            Workspace([self.root])
        self.assertFalse(self.out.exists())

    def test_paths_and_labels(self):
        sibling = self.root.parent / "outside.asc"
        sibling.write_bytes(asc())
        self.assertEqual(len(self.ws.paths()), 3)
        for path in (
            "../outside.asc",
            "sample.zip:evil.asc",
            "CON.asc",
            r"\\host\folder\a.asc",
            "s.lib",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.ws.load(path)
        self.stage()
        for label in ("", "../escape", "CON", "dir/name", "try.pro", "A" * 65):
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.save(label)
        self.assertTrue(self.ws.dirty)
        self.assertFalse(self.out.exists())

    def test_optimistic_edit_and_paged_preview(self):
        src = self.ws.source("Main")[1]
        self.stage()
        token = self.ws.preview()["diff_sha256"]
        with self.assertRaises(ValueError):
            self.ws.set_st("Main", "code", sha(src))
        self.ws.set_address("Globals", "bad", "%MW5.99", "NaN.0")
        with self.assertRaises(ValueError):
            self.ws.save("stale", token)
        full = self.ws.preview()
        first = self.ws.preview(100)
        self.assertTrue(first["truncated"])
        self.assertEqual(
            first["diff"] + self.ws.preview(offset=first["next_offset"])["diff"], full["diff"]
        )
        self.assertEqual(full["diff_sha256"], first["diff_sha256"])
        for fn in (self.ws.close, lambda: self.ws.load(self.z)):
            with self.assertRaises(ValueError):
                fn()
        self.assertFalse(self.ws.discard()["dirty"])
        self.assertEqual(self.ws.source("Main")[1], src)
        self.assertIsNone(self.ws.close()["project"])

    def test_failure_keeps_prior_draft(self):
        self.stage()
        current = self.ws.preview()
        for addr, old in (
            ("%MW5.13", "NaN.0"),
            ("%MX0.1.0", "NaN.0"),
            ("%MW5.4", "old"),
            ("abc", "NaN.0"),
        ):
            with self.assertRaises(ValueError):
                self.ws.set_address("Globals", "bad", addr, old)
        src = self.ws.source("Main")[1]
        with self.assertRaises(ValueError):
            self.ws.set_st("Main", "END_BODY\nEND_PROGRAM\n", sha(src))
        self.assertEqual(self.ws.preview(), current)

    def test_zip_edit_and_reopen(self):
        self.ws.load(self.z)
        self.stage()
        self.ws.set_address("Globals", "bad", "%MW5.14", "NaN.0")
        net = self.ws.network("Ladder", 1)[2][0]
        with self.assertRaises(ValueError):
            self.ws.set_network("Ladder", 1, net + "\n" + net, sha(net))
        self.ws.set_network("Ladder", 1, net.replace("计数测试", "计数"), sha(net))
        saved = self.save()
        self.assertEqual(self.ws.path, saved)
        self.assertEqual(len(self.ws.compare(self.z)["differences"]), 3)
        with ZipFile(saved) as z:
            self.assertEqual(z.comment, b"fixture")
            self.assertEqual(z.read("readme.txt"), b"preserve me")
            self.assertEqual(z.read("xml/声明.asc"), asc(GLOBALS.replace("NaN.0", "%MW5.14")))
            self.assertTrue(z.read("program.asc").startswith(codecs.BOM_UTF8))
        self.assertFalse(self.ws.dirty)
        self.assertTrue(self.ws.verify_saved(saved)["same_objects"])

    def test_save_detects_external_change_and_destination_conflict(self):
        self.stage()
        self.a.write_bytes(asc() + b"!")
        with self.assertRaises(ValueError):
            self.save()
        self.a.write_bytes(asc())
        first = self.save()
        data = first.read_bytes()
        self.stage()
        with self.assertRaises(ValueError):
            self.save()
        self.assertEqual(first.read_bytes(), data)
        self.assertEqual(self.a.read_bytes(), asc())

    def test_manifest_detects_post_save_drift(self):
        self.stage()
        saved = self.save()
        self.assertTrue(self.ws.verify_saved(saved)["same_binary"])
        saved.write_bytes(
            saved.read_bytes().replace("flag".encode("utf-16le"), "flag0".encode("utf-16le"))
        )
        diff = self.ws.verify_saved(saved)
        self.assertFalse(diff["same_binary"])
        self.assertEqual([i["name"] for i in diff["changed_objects"]], ["Globals"])
        self.assertTrue(diff["same_libraries"])
        with self.assertRaises(ValueError):
            self.ws.verify_saved(self.a)

    def test_native_limits(self):
        self.ws.load(self.p)
        src = self.ws.source("Main")[1]
        with self.assertRaisesRegex(ValueError, "压缩后"):
            self.ws.set_st("Main", random.Random(1).randbytes(2000).hex(), sha(src))
        self.assertFalse(self.ws.dirty)
        self.stage()
        saved = self.save()
        self.assertEqual(self.p.read_bytes(), native())
        self.assertEqual(self.p.stat().st_size, saved.stat().st_size)
        self.assertTrue(self.ws.verify_saved(saved)["same_objects"])

    def test_native_library_drift(self):
        self.p.write_bytes(native(r".\lib\mock.sul"))
        lib = self.root / "lib" / "mock.sul"
        lib.parent.mkdir()
        lib.write_bytes(b"demo")
        self.ws.load(self.p)
        self.stage()
        lib.write_bytes(b"different")
        with self.assertRaises(ValueError):
            self.save()
        lib.write_bytes(b"demo")
        saved = self.save()
        copy_lib = saved.parent / "lib" / lib.name
        self.assertEqual(copy_lib.read_bytes(), lib.read_bytes())
        copy_lib.write_bytes(b"new")
        self.assertFalse(self.ws.verify_saved(saved)["same_libraries"])

    def test_invalid_library_reference_never_copied(self):
        self.p.write_bytes(native(r"..\other.sul"))
        self.assertEqual(list(self.ws.load(self.p)["libraries"].values()), [None])
        self.stage()
        with self.assertRaises(ValueError):
            self.save()
        self.assertFalse(self.out.exists())
