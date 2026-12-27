"""Published demo fixtures must be self-contained and match the copyable prompts."""

import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from fpwin_mcp import fpx_codec
from fpwin_mcp.analysis import calls, library_fingerprint
from fpwin_mcp.demo import SAMPLE
from fpwin_mcp.gr7 import Gr7File
from fpwin_mcp.project import PRO775, VERSION, network_type, networks, st_code
from fpwin_mcp.workspace import Workspace, sha
from release import DEMO_SHA256, PREFIX, package_demo

DEMO = Path(__file__).resolve().parents[1] / "demo"


class DemoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Workspace([DEMO], Path(tmp.name) / "copies")

    def test_asc_matches_cli_and_call_graph(self):
        for filename, step in (("Reference.asc", 1), ("Line_B.asc", 2)):
            text = (DEMO / filename).read_text(encoding="utf-8-sig")
            self.assertEqual(text, SAMPLE.format(version=VERSION, step=step))
            self.ws.load(filename)
            p = self.ws.current
            (call,) = calls(p, p.sources)
            self.assertEqual(
                (call["callee"], call["caller"], call["instance"], call["network"]),
                ("FB_Count", "Main", "counter", 1),
            )

    def test_demo_library_matches_reference(self):
        def fb(filename):
            self.ws.load(filename)
            p = self.ws.current
            obj = p.find("FB_Count")
            return library_fingerprint(p, obj, p.sources[obj["id"]])

        self.assertEqual(fb("Reference.asc"), fb("Demo.sul"))
        self.assertIn("iValue + 1", self.ws.source("F_Add")[1])
        self.assertNotEqual(fb("Reference.asc"), fb("Line_B.asc"))

    def test_mixed_and_compatibility_copy(self):
        self.ws.load("Mixed.pro")
        p = self.ws.current
        self.assertEqual(p.version, PRO775)
        self.assertFalse(p.libraries)
        self.assertEqual(p.tasks, {"Programs": ["Program_1"]})
        self.assertEqual(len(p.sources), 1)
        report, old, _ = self.ws.downgrade_plan()
        self.assertTrue(report["can_save"])
        self.assertEqual(old.version, VERSION)
        self.assertEqual(old.binary, (DEMO / "Legacy.pro").read_bytes())
        self.assertEqual(old.find("Program_1")["language"], "ST")
        self.assertEqual(p.config.fields["system:330"]["group"], "COM1")
        self.assertEqual(p.config.fields["system:330"]["value"], "1")
        self.assertIn("connection:SerialComPortNumber", p.config.fields)
        _, src, net = self.ws.network("Program_1", 2)
        self.assertEqual([network_type(n[0]) for n in networks(src)], ["LD", "ST", "LD", "LD"])
        code = st_code(net[0])
        self.assertIn("DT100 := 1234;", code)
        self.ws.set_st_network("Program_1", 2, code.replace("1234", "2345"), sha(net[0]))
        out = self.ws.save("copy", self.ws.preview()["diff_sha256"])
        self.assertTrue(self.ws.verify_saved(out["path"])["same_objects"])
        self.assertIn("DT100 := 2345;", self.ws.source("Program_1")[1])
        self.assertEqual(p.binary, (DEMO / "Mixed.pro").read_bytes())

    @unittest.skipUnless(fpx_codec.status()["available"], "GR7 local component unavailable")
    def test_process_demo_matches_json(self):
        import json

        from fpwin_mcp.fpx_program import inspect_body

        native = Gr7File((DEMO / "Process.fpx").read_bytes()).native()
        expected = inspect_body(
            networks=json.loads((DEMO.parent / "examples/process.json").read_text(encoding="utf8")),
            include_bytes=True,
        )
        actual = inspect_body(name="PB1", native=native, include_bytes=True)
        self.assertEqual(actual["body"], expected["body"])
        self.assertEqual(actual["steps"], 47)

    @unittest.skipUnless(fpx_codec.status()["available"], "GR7 local component unavailable")
    def test_gr7_parallel_uses_only_internal_coils(self):
        native = Gr7File((DEMO / "Parallel.fpx").read_bytes()).native()
        self.assertEqual([p["name"] for p in native.programs], ["PB1"])
        refs = native.devices("", "coil")
        self.assertEqual(
            {r["operand"]: r["reference"]["network"] for r in refs},
            {"R10": 1, "R11": 1, "R12": 1, "R24": 2},
        )
        for num in (1, 2):
            self.assertTrue(native.network("PB1", num, False)[0]["topology"])

    def archive(self, extra=None):
        stream = io.BytesIO()
        content = {name: (DEMO / name).read_bytes() for name in (*DEMO_SHA256, "README.md")}
        with zipfile.ZipFile(stream, "w") as source:
            for name, data in (content | (extra or {})).items():
                source.writestr(PREFIX + "demo/" + name, data)
        return zipfile.ZipFile(stream)

    def test_separate_demo_zip(self):
        buf = io.BytesIO()
        with self.archive() as source:
            package_demo(source, buf)
        with zipfile.ZipFile(buf) as z:
            self.assertEqual(set(z.namelist()), {"demo/" + k for k in (*DEMO_SHA256, "README.md")})
            for name in DEMO_SHA256:
                self.assertEqual(z.read("demo/" + name), (DEMO / name).read_bytes())

    def test_never_package_unreviewed_projects(self):
        for name in ("customer.pro", "Mixed.pro", "lib/local.sul", "other.asc", "notes.md"):
            with self.subTest(name=name), self.archive({name: b"unknown"}) as source:
                output = io.BytesIO()
                with self.assertRaises(SystemExit):
                    package_demo(source, output)
                self.assertFalse(output.getvalue())
