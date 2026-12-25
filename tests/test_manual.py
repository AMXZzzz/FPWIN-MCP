"""Tiny synthetic manuals. Do not redistribute help files, sample projects or an index."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fpwin_mcp.compatibility import check_project
from fpwin_mcp.manual import index_status, manual
from fpwin_mcp.manual_index import MATRICES, build_index, discover, discover_gr7, open_index
from fpwin_mcp.project import Project
from tests.samples import native

XH = "FP-XH 32k C30T/P,C40T,C60T/P"
ET = "FP-XH 32k C40ET,C60ET"
FP7 = "FP7 CPS3RE/CPS31E"
TOPIC = "t-0000012345"


def make_gr7(root, title="FPWIN GR7 WUME-FPWINGR7-99"):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    pdf = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for label in (title, "", "2.1 Example Project .fpx"):
        p = pdf.add_blank_page(width=500, height=500)
        if not label:
            continue
        p[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 12 Tf 30 460 Td ({label}) Tj ET".encode("ascii"))
        p[NameObject("/Contents")] = content
    pdf.write(root / "GR7ENU.pdf")


def make_help(root, language="zh"):
    folder = root / "OfflineHelp" / "src" / "data" / "fpwin" / language / "topics"
    folder.mkdir(parents=True)

    def write(tid, title, body=""):
        (folder / (tid + ".html")).write_text(
            f"<html><title>{title}</title><body>{body}</body></html>", encoding="utf8"
        )

    write("toc", "Local 7.7.4.0")
    write(
        TOPIC,
        "测试通信" if language == "zh" else "Test communication",
        """<h1>F999_DEMO</h1><script>IgnoreHiddenText</script><style>IgnoreStyle</style>
    <p>站号 串行端口 通信速度 系统寄存器 No. 44</p>
    <p class="p inoutput">IN</p><dt><span class="parmname">n</span> (INT)</dt><dd>端口</dd>
    <pre class="pre codeblock stcode">x := n &lt; 5;<br/>y := 9;</pre>
    <pre class="pre codeblock ldcode">TEST</pre>""",
    )
    write("t-0000012346", "首扫 sys_bIsFirstScan", "<p>测试通信 脉冲</p>")
    header = f'<td><span id="dPLC1">{XH}<br/>{ET}</span><span id="dPLC2">{FP7}</span></td>'
    tail = '<td id="hPLC1">1</td><td id="hPLC2">2</td></tr>'

    def linked(symbol, extra="", span=1, tid=TOPIC):
        return f'<td rowspan="{span}"><p><a href="../{tid}.html">{symbol}</a></p>{extra}</td>'

    inst = [
        (linked("F999_DEMO", f"<p>Except {XH}</p>"), "○", "Δ"),
        (linked("F999_BACKUP"), "●", ""),
        (linked("TON"), "●", "●"),
        (linked("Unclear", "<p>special condition</p>"), "○", "●"),
        (linked("Missing", tid="t-0000099999"), "●", "●"),
    ]

    def row(start, a, b):
        return (
            "<tr>" + start + "".join(f"<td>{val}</td>" if val else "<td />" for val in (a, b)) + "</tr>"
        )

    write(MATRICES["instruction"], "Commands", "<tr>" + header + tail + "".join(row(*r) for r in inst))
    var = linked("sys_bIsFirstScan", span=2, tid="t-0000012346")
    write(
        MATRICES["variable"],
        "Vars",
        "<tr>"
        + header
        + "<td>Addr</td>"
        + tail
        + row(var + "<td>R9013</td>", "●", "")
        + row("<td>SR13</td>", "", "●")
        + row(linked("sys_test") + f"<td>DT9000 (not {XH})</td>", "o", "")
        + row(linked("sys_const", span=2) + "<td>16#2</td>", "●", "")
        + row("<td>3</td>", "", "●"),
    )
    return folder


class ManualTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "知识 库 #"
        self.path = self.root / "out" / "index.sqlite3"
        self.zh = make_help(self.root)
        self.en = make_help(self.root, "en")
        self.folders = discover(self.root)
        self.info = build_index(self.path, self.folders)

    def test_gr7_only_and_invalid_rebuild(self):
        self.assertRaises(ValueError, discover_gr7, self.root)
        make_gr7(self.root)
        guides = discover_gr7(self.root)
        info = build_index(self.path, {}, guides)
        self.assertEqual(info["gr7"]["en"]["indexed_pages"], 2)
        self.assertEqual(info["gr7"]["en"]["pages"], 3)
        with manual(self.path) as kb:
            hit = kb.search(".fpx", product="gr7")["items"][0]
            self.assertEqual(hit["pdf_page"], 3)
            self.assertEqual(hit["version"], "WUME-FPWINGR7-99")
            self.assertTrue(hit["uri"].endswith("GR7ENU.pdf#page=3"))
            self.assertIn(".fpx", kb.topic(hit["topic_id"])["text"])
            self.assertEqual(kb.search(".fpx", product="pro7")["total"], 0)
            self.assertRaises(ValueError, kb.catalog, "instruction")
            self.assertRaises(ValueError, kb.search, "abc", product="other")
        old = self.path.read_bytes()
        make_gr7(self.root, "Another PDF")
        self.assertRaises(ValueError, build_index, self.path, {}, guides)
        self.assertEqual(self.path.read_bytes(), old)
        guides["en"].unlink()
        self.assertTrue(index_status(self.path)["gr7"]["en"]["rebuild_recommended"])

    def test_discovery_and_health(self):
        self.assertEqual(discover(self.zh), {"zh": self.zh})
        self.assertEqual(discover(self.zh.parent), {"zh": self.zh})
        self.assertEqual(discover(self.root / "OfflineHelp"), self.folders)
        with self.assertRaises(ValueError):
            discover(self.root / "absent")
        info = index_status(self.path)
        self.assertTrue(info["ready"])
        self.assertEqual(info["languages"]["zh"]["missing_topics"], ["t-0000099999"])
        self.assertFalse(info["languages"]["en"]["rebuild_recommended"])
        (self.en / "toc.html").write_text("<title>8.0.0.0</title>")
        self.assertTrue(index_status(self.path)["languages"]["en"]["rebuild_recommended"])

    def test_search_and_details(self):
        with manual(self.path) as kb:
            self.assertEqual(kb.search("波特率 串口")["total"], 1)
            self.assertEqual(kb.search("测试通信", limit=1)["next_offset"], 1)
            self.assertEqual(kb.search("测试通信", offset=1)["total"], 2)
            self.assertEqual(kb.search("R9013")["items"][0]["title"], "首扫 sys_bIsFirstScan")
            self.assertEqual(kb.search("IgnoreHiddenText")["total"], 0)
            self.assertEqual(kb.search('demo" OR "*')["total"], 0)
            self.assertEqual(kb.topic(TOPIC, "st")["text"], "x := n < 5;\ny := 9;")
            self.assertEqual(kb.topic(TOPIC, "ld", limit=2)["next_offset"], 2)
            self.assertEqual(kb.topic(TOPIC, "ld", offset=2)["text"], "ST")
            self.assertEqual(
                kb.lookup("instruction", "F999_DEMO")["items"][0]["parameters"][0]["name"], "n"
            )
            self.assertFalse(kb.lookup("instruction", "Missing")["items"][0]["detail_available"])
            self.assertEqual(kb.system_register("44")["total"], 1)
            self.assertEqual(kb.system_register("4")["total"], 0)
            self.assertEqual(kb.system_register("站号")["evidence"], "manual_search")
            self.assertRaises(ValueError, kb.topic, "../secrets")
            self.assertRaises(ValueError, kb.topic, TOPIC, "pou")
            self.assertRaises(ValueError, kb.search, " ", 0, 0)
        with manual(self.path, "en") as kb:
            self.assertEqual(kb.topic(TOPIC)["title"], "Test communication")

    def test_matrix_exceptions_and_variants(self):
        with manual(self.path) as kb:
            self.assertEqual(kb.support("f999_demo", "FP-XH C60P")["status"], "excluded")
            self.assertEqual(kb.support("f999_demo", "FP-XH C60ET")["status"], "available")
            self.assertEqual(kb.support("f999_demo", "FP7 CPS31E")["status"], "compile_only")
            self.assertEqual(kb.support("F999_BACKUP", FP7)["status"], "not_listed")
            self.assertEqual(kb.support("F999", FP7)["status"], "ambiguous")
            self.assertEqual(kb.support("F9999", FP7)["status"], "unknown")
            self.assertEqual(kb.support("Unclear", ET)["status"], "review")
            self.assertRaises(ValueError, kb.support, "TON", "FP-XH")
            self.assertRaises(ValueError, kb.support, "TON", "")
            a = kb.lookup("variable", "r9013", FP7)["items"][0]
            self.assertFalse(a["address_matches_target"])
            self.assertEqual(a["support"]["addresses"], ["SR13"])
            self.assertEqual(
                kb.lookup("variable", "sys_test", XH)["items"][0]["support"]["status"], "excluded"
            )
            self.assertEqual(
                kb.lookup("variable", "sys_test", ET)["items"][0]["support"]["status"],
                "conditional_address",
            )
            self.assertEqual(
                kb.lookup("variable", "sys_const", XH)["items"][0]["support"]["values"], ["16#2"]
            )

    def test_rebuild_failure_leaves_original(self):
        old = self.path.read_bytes()
        (self.zh / (MATRICES["variable"] + ".html")).write_text("<title>Vars</title><tr><td /></tr>")
        with self.assertRaises(ValueError):
            build_index(self.path, self.folders)
        self.assertEqual(self.path.read_bytes(), old)
        with patch("fpwin_mcp.manual_index.os.replace", side_effect=PermissionError):
            self.assertRaises(PermissionError, build_index, self.path, {"en": self.en})
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_missing_corrupt_and_foreign_index(self):
        bad = self.root / "wrong.db"
        self.assertFalse(index_status(bad)["ready"])
        bad.write_bytes(b"other database")
        self.assertFalse(index_status(bad)["ready"])
        self.assertRaises(sqlite3.Error, build_index, bad, self.folders)
        self.assertEqual(bad.read_bytes(), b"other database")
        self.assertRaises(ValueError, build_index, self.root / "a.pro", self.folders)
        db = open_index(self.path)
        self.addCleanup(db.close)
        with self.assertRaises(sqlite3.Error):
            db.execute("DELETE FROM topics")

    def test_no_fts_and_partial_language(self):
        class SimpleConnection(sqlite3.Connection):
            def execute(self, sql, *args):
                if "CREATE VIRTUAL" in sql:
                    raise sqlite3.OperationalError("no such module: fts5")
                return super().execute(sql, *args)

        connect = sqlite3.connect
        with patch(
            "fpwin_mcp.manual_index.sqlite3.connect",
            lambda *a, **k: connect(*a, **k, factory=SimpleConnection),
        ):
            self.assertEqual(build_index(self.path, {"zh": self.zh})["search"], "substring")
        with manual(self.path) as kb:
            self.assertEqual(kb.search("通信速度")["total"], 1)
        with self.assertRaises(ValueError), manual(self.path, "en"):
            pass

    def test_scan_skips_comments_strings_and_user_blocks(self):
        def entry(k, kind, lang="", variables=None, library=None):
            return dict(
                name=k, id=k, kind=kind, language=lang, variables=variables or [], library=library
            )

        entries = [
            entry("Main", "PRG", "ST", [dict(name="timer", type="TON", initial="sys_const")]),
            entry("User", "FB"),
            entry("Ladder", "PRG", "LD", library="Lib"),
        ]
        sources = {
            "Main": "(* F999_Backup() (* sys_fake *) *)\nIF (sys_bIsFirstScan) THEN timer(); END_IF;\n"
            "F999_DEMO(n:=1); a := 'F999_BACKUP()'; // sys_fake\nUser(); F100_Unknown();",
            "Ladder": """NET_WORK
NETWORK_TYPE := NWTYPELD ;
NETWORK_TITLE := sys_fake ;
NETWORK_BODY
B(B_CONTACT,,sys_bIsFirstScan,1,2,3,4,);
B(B_COMMENT,,sys_fake,1,2,3,4,);
B(B_F,E_F999_DEMO!,,1,2,3,4,,);
B(B_F,@EQ-2!,,1,2,3,4,,);
B(B_FB,TON!,tm,1,2,3,4,,);
END_NETWORK_BODY
END_NET_WORK""",
        }
        p = SimpleNamespace(
            entries={x["id"]: x for x in entries}, sources=sources, plc=XH, version="7.7.4.0"
        )
        with manual(self.path) as kb:
            report = check_project(kb, p, FP7)
            items = {i["name"]: i for i in report["items"]}
            self.assertEqual(report["counts"], {"available": 3, "compile_only": 1, "unknown": 1})
            self.assertEqual(items["TON"]["occurrences"], 2)
            self.assertEqual(items["F999_DEMO"]["locations"][0]["line"], 3)
            self.assertEqual(items["F999_DEMO"]["locations"][1]["network"], 1)
            self.assertEqual(report["address_changes"], 1)
            self.assertEqual(report["value_changes"], 1)
            self.assertEqual(report["unrated_operators"], {"EQ": 1})
            self.assertEqual(check_project(kb, p, FP7, issues_only=True)["total"], 4)
            self.assertEqual(check_project(kb, p, include_libraries=False)["scanned_objects"], 2)
            p.plc = None
            self.assertRaises(ValueError, check_project, kb, p)

    def test_native_target(self):
        p = Project(native(hardware={"source": "F999_DEMO(n:=sys_const);\r\n"}))
        with manual(self.path) as kb:
            report = check_project(kb, p, name="Main")
            self.assertFalse(report["compiled"])
            self.assertEqual(report["counts"], {"excluded": 1, "available": 1})
            self.assertEqual(check_project(kb, p, ET, issues_only=True)["total"], 0)
