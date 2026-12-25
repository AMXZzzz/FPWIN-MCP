"""Exercise user library framing and copy-only edits without distributing Panasonic data."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from examples.sul import DUT, FB, FUN, GVL, OBJECTS
from fpwin_mcp import sul_codec as codec
from fpwin_mcp.analysis import fingerprint, library_fingerprint
from fpwin_mcp.sul import GUID, SulLibrary, identifiers
from fpwin_mcp.workspace import Workspace, sha
from tests.samples import LD


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.root / "原库.sul"
        self.ws = Workspace([self.root], self.root / "out")

    def test_formats_comments_and_noop(self):
        for fmt in (99, 101):
            p = SulLibrary.create(fmt, OBJECTS)
            self.assertEqual(p.info()["counts"], dict(FB=1, DUT=1, FUN=1, GVL=1))
            self.assertEqual(p.find("F_McpAdd")["return_type"], "INT")
            self.assertEqual(p.find("ST_McpState")["variables"][0]["comment"], "计数值")
            self.assertEqual(p.guid_count, 8 if fmt == 101 else 0)
            self.assertNotIn("{", p.definition(1))
            self.assertEqual(p.definition(4).strip(), GVL.replace("\n", "\r\n"))
            self.assertEqual(codec.encode(p.text, fmt), p.binary)
            self.assertEqual(SulLibrary(p.binary).entries, p.entries)
            self.assertRaises(ValueError, p.edit, "replace", "F_McpAdd", p.definition(2))

    def test_cached_library_equivalence_only_default_pins(self):
        p = SulLibrary.create(objects=[FB])
        obj = p.find("FB_McpInvert")
        body = p.sources[1]
        expected = fingerprint(obj | {"variables": obj["variables"][2:]}, body.rstrip("\r\n"))
        self.assertEqual(library_fingerprint(p, obj, body), expected)
        self.assertNotEqual(fingerprint(obj, body), expected)
        self.assertNotEqual(library_fingerprint(p, obj, body.replace("NOT ", "")), expected)
        obj["variables"][0]["comment"] = "explicit"
        self.assertNotEqual(library_fingerprint(p, obj, body), expected)

    def test_guid_preservation(self):
        p = SulLibrary.create(objects=OBJECTS)
        old = identifiers(p.raw(1))[1]
        definition = p.definition(1).replace(
            "iCount: INT:=0;", "bReady: BOOL;\r\n            iCount: INT:=1;"
        )
        q = p.edit("replace", "ST_McpState", definition)
        new = identifiers(q.raw(1))[1]
        self.assertEqual(q.guid_count, p.guid_count + 1)
        self.assertEqual(new, old | {"bready": new["bready"]})
        self.assertEqual([p.raw(i) for i in (2, 3, 4)], [q.raw(i) for i in (2, 3, 4)])
        r = q.edit("replace", "GVL", GVL.replace(":=0", ":=1"))
        self.assertEqual(identifiers(r.raw(4))[1], identifiers(q.raw(4))[1])
        self.assertEqual(r.find("GVL")["variables"][0]["initial"], "1")
        with self.assertRaises(ValueError):
            SulLibrary.from_text(101, p.text.replace(old["icount"], old["@object"].lower()))
        with self.assertRaises(ValueError):
            SulLibrary.from_text(101, p.text.replace(old["icount"], ""))

    def test_guid_like_literals_preserved(self):
        value = "{00000000-ABCD-0000-0000-123456789ABC}"
        gvl = GVL.replace("INT:=0", f"STRING[40]:='{value}'")
        p = SulLibrary.create(objects=[gvl])
        self.assertEqual(p.guid_count, 1)
        self.assertIn(value, p.definition(1))
        self.assertEqual(p.find("GVL")["variables"][0]["initial"], f"'{value}'")

    def test_add_remove_restore_and_bad_edits(self):
        p = SulLibrary.create()
        self.assertEqual(p.info()["counts"], {"GVL": 1})
        q = p.edit("add", "F_McpAdd", FUN)
        self.assertEqual(q.edit("remove", "F_McpAdd").raw(1), p.raw(1))
        for op, n, definition in [
            ("remove", "GVL", ""),
            ("remove", "F_McpAdd", FUN),
            ("add", "F_McpAdd", FUN),
            ("replace", "F_McpAdd", FB),
            ("replace", "F_McpAdd", q.raw(1)),
            ("add", "Fake", DUT),
            ("replace", "F_McpAdd", FUN + "\n" + FB),
            ("replace", "GVL", GVL.replace("END_VAR", "")),
            ("replace", "GVL", GVL.replace("scConfiguration", "Other")),
        ]:
            with self.subTest(operation=op, name=n), self.assertRaises(ValueError):
                q.edit(op, n, definition)
        for objects in [
            [FUN, FUN],
            [GVL, GVL],
            [""],
            ["PROGRAM Test\nEND_PROGRAM"],
            [FUN.replace(": INT\n", "\n")],
            [DUT.replace("iCount:", "iCount: INT;\niCount:")],
            [DUT + "\x00"],
            [FUN.replace("END_BODY", "")],
        ]:
            with self.subTest(objects=objects), self.assertRaises(ValueError):
                SulLibrary.create(objects=objects)
        self.assertRaises(ValueError, SulLibrary.create, 71)

    def test_invalid_envelopes(self):
        p = SulLibrary.create(objects=OBJECTS)
        b = p.binary
        for data in [
            b"",
            b[:7],
            b[2:],
            b[:-1],
            b + b"z",
            b[:2] + b"\x47\x00" + b[4:],
            b[:8] + b"\xff" * 4 + b[12:],
            b[:12] + bytes(8) + b[20:],
            b.replace(b"\xff\xfe", b"\x00\x00", 1),
        ]:
            with self.assertRaises(ValueError):
                SulLibrary(data)
        with patch.dict(codec.HEADERS, {"invalid": "unrecognized\r\n"}):
            bad = codec.encode("unrecognized\r\n" + p.text, 101)
        self.assertRaisesRegex(ValueError, "不支持受保护", SulLibrary, bad)
        with patch.object(codec, "_transport") as transport:
            self.assertRaises(ValueError, SulLibrary, b[:2] + b"\x47\x00" + b[4:])
            transport.assert_not_called()

    def test_session_transaction(self):
        ws = self.ws
        info = ws.create_sul([FUN])
        self.assertIsNone(info["project"])
        self.assertTrue(info["new_library"])
        self.assertRaises(ValueError, ws.create_sul)
        self.assertRaises(ValueError, ws.close)
        before = ws.preview()["diff_sha256"]
        ws.edit_sul("add", "FB_McpInvert", info["staged_sha256"], FB)
        self.assertRaises(ValueError, ws.edit_sul, "remove", "FB_McpInvert", info["staged_sha256"])
        self.assertRaises(ValueError, ws.save, "stale", before)
        self.assertRaises(ValueError, ws.save, "../src", ws.preview()["diff_sha256"])
        result = ws.save("新库", ws.preview()["diff_sha256"])
        target = Path(result["path"])
        self.assertTrue(ws.verify_saved(target)["same_library_content"])
        self.assertNotIn("iValue", target.with_name("review.json").read_text(encoding="utf-8"))
        ws.close()
        self.assertEqual(ws.load(target)["sha256"], result["sha256"])
        ws.edit_sul("remove", "F_McpAdd", ws.sul().sha256)
        self.assertEqual(ws.current.find("FB_McpInvert")["id"], 1)
        code = ws.source("FB_McpInvert")[1]
        ws.set_st("FB_McpInvert", "bOut := bIn;", sha(code))
        self.assertEqual(set(ws.status()["dirty"]), {"F_McpAdd", "FB_McpInvert"})
        self.assertRaises(ValueError, ws.set_st, "FB_McpInvert", code, sha(code))
        self.assertRaises(ValueError, ws.save, "新库", ws.preview()["diff_sha256"])
        self.assertIn("bOut := bIn;", ws.preview()["diff"])
        copy = ws.save("修订", ws.preview()["diff_sha256"])
        self.assertTrue(ws.verify_saved(copy["path"])["same_library_content"])
        self.assertTrue(ws.verify_saved(target)["same_binary"])
        self.assertEqual(len(ws.compare(target)["differences"]), 2)

    def test_revert_and_no_overwrite(self):
        self.file.write_bytes(SulLibrary.create(99, [FUN]).binary)
        ws = self.ws
        ws.create_sul()
        self.assertIsNone(ws.discard()["project"])
        ws.load(self.file)
        self.assertIn(str(self.file), ws.paths())
        copy = ws.review_copy("review", ws.sul().sha256)
        self.assertEqual(self.file.read_bytes(), Path(copy["path"]).read_bytes())
        ws.edit_sul("add", "FB_McpInvert", ws.sul().sha256, FB)
        ws.edit_sul("remove", "FB_McpInvert", ws.sul().sha256)
        self.assertFalse(ws.dirty)
        prev = ws.current
        self.assertRaises(ValueError, ws.edit_sul, "replace", "F_McpAdd", prev.sha256, FUN + FB)
        self.assertIs(ws.current, prev)
        ws.edit_sul("remove", "F_McpAdd", prev.sha256)
        self.assertRaises(ValueError, ws.load, self.file)
        self.file.write_bytes(SulLibrary.create().binary)
        self.assertRaises(ValueError, ws.save, "edited", ws.preview()["diff_sha256"])
        ws.discard()
        self.assertIs(ws.current, prev)
        readonly = Workspace([self.root], read_only=True)
        readonly.load(self.file)
        self.assertRaises(ValueError, readonly.create_sul)
        self.assertRaises(ValueError, readonly.edit_sul, "add", "F_McpAdd", readonly.sul().sha256, FUN)

    def test_ladder_network(self):
        ld = LD.replace("PROGRAM", "FUNCTION_BLOCK")
        ws = self.ws
        ws.create_sul([ld])
        _, _, net = ws.network("Ladder", 1)
        ws.set_network("Ladder", 1, net[0].replace("计数测试", "修改标题"), sha(net[0]))
        self.assertIn("修改标题", ws.source("Ladder")[1])
        self.assertEqual(ws.current.guid_count, 2)
        self.assertRaises(ValueError, ws.set_st, "Ladder", "stub", sha(ws.source("Ladder")[1]))

    def test_manifest_detects_guid_only_change(self):
        ws = self.ws
        ws.create_sul([DUT])
        path = Path(ws.save("guide", ws.preview()["diff_sha256"])["path"])
        meta = json.loads(path.with_name("review.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["snapshot"]["sul"]["guid_count"], 2)
        path.write_bytes(SulLibrary.create(objects=[DUT]).binary)
        result = ws.verify_saved(path)
        self.assertTrue(result["same_objects"])
        self.assertFalse(result["same_binary"])
        self.assertFalse(result["same_library_content"])


class NativeLibraryTests(unittest.TestCase):
    def test_vendor_reference_vectors(self):
        # Generated from bytes 0x00..0x12 with the Pro7 7.7.4.0 file component.
        payload = bytes(range(19))
        for fmt, expected in [
            (99, "028a55a945bf9f6b488008342fd8687564886c14aaba6721"),
            (101, "2947b4b94ba5ddaceb538a71ca5335c17f8730d1b7ff8c19"),
        ]:
            stored = bytes.fromhex(expected)
            self.assertEqual(codec._transport(payload, fmt, 19, encode=True), stored)
            self.assertEqual(codec._transport(stored, fmt, 19, encode=False), payload)
            with self.assertRaisesRegex(ValueError, "末尾填充"):
                codec._transport(stored, fmt, 18, encode=False)

    def test_reference_across_2k_boundary(self):
        # Independent Pro7 outputs for every byte value and a partial final block.
        payload = bytes(range(256)) * 8 + b"abc"
        for fmt, digest in [
            (99, "fbf9b63de4e7caebe2b8d468ab3715cf530160ce0a397e53b4ba11b656d97b9a"),
            (101, "ff53b614a5cf0ec09aa2387eef7d1dfe6e9589589117cab8c02ed0b2ca126a86"),
        ]:
            stored = codec._transport(payload, fmt, len(payload), encode=True)
            self.assertEqual(hashlib.sha256(stored).hexdigest(), digest)
            self.assertEqual(codec._transport(stored, fmt, len(payload), encode=False), payload)

    def test_every_tail_length(self):
        for fmt in (99, 101):
            for n in (1, 7, 8, 9, *range(2045, 2054), 8192):
                payload = hashlib.shake_256(str(n).encode()).digest(n)
                stored = codec._transport(payload, fmt, n, encode=True)
                self.assertEqual(len(stored), (n + 7) & ~7)
                self.assertEqual(codec._transport(stored, fmt, n, encode=False), payload)
            for data, n in [(b"", 0), (b"012345", 4), (b"x" * 8, 9)]:
                with self.assertRaises(ValueError):
                    codec._transport(data, fmt, n, encode=False)

    def test_no_native_bridge_or_child_process(self):
        with (
            patch("fpwin_mcp.native_bridge.component", side_effect=AssertionError),
            patch("fpwin_mcp.native_bridge.build", side_effect=AssertionError),
            patch("fpwin_mcp.native_bridge.run", side_effect=AssertionError),
            patch("subprocess.Popen", side_effect=AssertionError),
        ):
            state = codec.status()
            self.assertTrue(state["available"])
            self.assertFalse(state["vendor_dll"])
            self.assertFalse(state["ide_required"])
            for fmt in (99, 101):
                p = SulLibrary.create(fmt, OBJECTS)
                q = p.edit("replace", "F_McpAdd", FUN.replace("+ 1", "+ 5"))
                self.assertIn("+ 5", SulLibrary(q.binary).sources[2])

    def test_no_native_fallback(self):
        with patch.dict("sys.modules", {"cryptography.hazmat.decrepit.ciphers.algorithms": None}):
            result = codec.status()
            self.assertFalse(result["available"])
            self.assertFalse(result["vendor_dll"])
            self.assertIn("cryptography", result["reason"])
            with self.assertRaisesRegex(ValueError, "cryptography"):
                SulLibrary.create()

    def test_status_detects_incompatible_but_reversible_encoding(self):
        with patch.object(codec, "_blocks", side_effect=lambda data, fmt, encode: data):
            result = codec.status()
            self.assertFalse(result["available"])
            self.assertIn("自检失败", result["reason"])

    def test_native_multiblock(self):
        marker = "".join(hashlib.sha256(str(i).encode()).hexdigest() for i in range(140))
        for fmt in (99, 101):
            p = SulLibrary.create(fmt, [FUN.replace("(**)", "(*" + marker + "*)", 1), FB, DUT, GVL])
            self.assertGreater(len(p.binary), 4096)
            self.assertEqual(codec.encode(p.text, fmt), p.binary)
            q = p.with_source(1, "F_McpAdd := iValue + 5;\r\n")
            self.assertEqual(GUID.findall(p.text), GUID.findall(q.text))
            self.assertIn(marker, q.definition(1))
            self.assertIn("+ 5", SulLibrary(q.binary).sources[1])
