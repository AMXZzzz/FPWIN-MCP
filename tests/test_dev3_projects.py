"""Stateful graph edits and GR7 application-only migrations on synthetic files."""

import itertools
import os
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fpwin_mcp import downgrade, fpx_project, gr7_migration, new_project, sfc, sfc_edit
from fpwin_mcp.project import Project, networks
from fpwin_mcp.workspace import Workspace
from tests.test_pro775 import mixed


def mux(version="7.7.5.0"):
    choices = [dict(when=f"X{i}", name=f"Lane{i}", condition=f"X{i + 1}") for i in (0, 2)]
    return new_project.plan(
        dict(
            version=version,
            charts=[
                dict(
                    name="Mux",
                    steps=[dict(name="Entry", choices=choices), dict(name="FinishMux", condition="X6")],
                )
            ],
        )
    )[1]


def chart(p):
    return sfc.decode(p.content(p.find("Mux")["body_id"]))[0]


def extended(version="7.7.5.0"):
    p = mux(version)
    return sfc_edit.plan(
        p,
        {},
        "Mux",
        [
            dict(op="insert_pair", id=8, name="Astep", condition="X7"),
            dict(op="insert_pair", id=8, name="Bstep", condition="X8"),
        ],
    )


class Charts(unittest.TestCase):
    def test_parallel_transfer_and_restore(self):
        lanes = [
            dict(
                steps=[
                    dict(name=k + "One", condition="X1"),
                    dict(name=k + "Two", condition="X2"),
                    dict(name=k + "End"),
                ]
            )
            for k in ["Alpha", "Beta"]
        ]
        steps = [
            dict(name="Entry", condition="X0"),
            dict(parallel=lanes, condition="X3"),
            dict(name="EndMux", condition="X4"),
        ]
        for version in ("7.7.4.0", "7.7.5.0"):
            p = new_project.plan(dict(version=version, charts=[dict(name="Mux", steps=steps)]))[1]
            step = dict(op="transfer_segment", id=9, count=1, after_step=15)
            _, other = sfc_edit.plan(p, {}, "Mux", [step])
            self.assertEqual(chart(other)[15]["next"], 9)
            self.assertEqual(chart(other)[8]["next"], 11)
            back = sfc_edit.plan(other, {}, "Mux", [step | dict(after_step=8)])[1]
            self.assertEqual(chart(back), chart(p))
            for change in [dict(after_step=19), dict(after_step=23), dict(count=2)]:
                self.assertRaises(ValueError, sfc_edit.plan, p, {}, "Mux", [step | change])

    def test_reopened_mixed_downgrade_truth_table(self):
        demo = Path(__file__).resolve().parents[1] / "demo" / "Mixed.pro"
        ld = Project(demo.read_bytes()).sources[57]
        blank, inline = networks(ld)[:2]

        def replace_code(code):
            return re.sub(
                r"(?s)(NETWORK_BODY\r?\n).*?(?=\s*END_NETWORK_BODY)", lambda m: m[1] + code, inline[0]
            )

        first = downgrade._moves(replace_code("OutWord := INT#7;"), 1)
        code = (
            "IF (ReadyA OR PermitB) AND NOT LockedC THEN "
            "IF PermitB THEN OutWord := INT#1; ELSE OutWord := INT#2; END_IF; "
            "AuxWord := OutWord; ELSIF ReadyA XOR LockedC THEN OutWord := INT#3; "
            "ELSE OutWord := INT#4; END_IF;"
        )
        ld = ld.replace(blank[0], first, 1).replace(inline[0], replace_code(code))
        conditions = ["ReadyA", "PermitB", "LockedC"]
        variables = [
            dict(name=k, type="BOOL" if k in conditions else "INT")
            for k in [*conditions, "OutWord", "AuxWord"]
        ]
        prg = dict(kind="PRG", name="MixedTest", language="LD", variables=variables, code=ld)
        raw = new_project.plan(dict(version="7.7.5.0", definitions=[prg]))[1].binary
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / "source.pro"
            path.write_bytes(raw)
            ws = Workspace([root], root / "copies")
            ws.load(path)
            plan = ws.downgrade_plan()[0]
            self.assertTrue(plan["can_save"], plan.get("blockers"))
            result = ws.save_downgrade("older", plan["plan_sha256"])
            older = Project(Path(result["path"]).read_bytes())
            self.assertEqual(older.version, "7.7.4.0")
            self.assertEqual(path.read_bytes(), raw)
            rows = networks(older.sources[57])
            self.assertEqual(len(rows), 14)
            # Read only rendered LD operands, independently of the boolean simplifier.
            for r, a, b in itertools.product([False, True], repeat=3):
                mem = dict(ReadyA=r, PermitB=a, LockedC=b, AuxWord=9)
                writes = []
                for net in rows:
                    terms = re.findall(r"B\(B_CONTACT,,(\w+),\d+,2,\d+,4,(N?)\);", net[0])
                    if not all(mem[k] != bool(flag) for k, flag in terms):
                        continue
                    if "B(B_F,E_MOVE!" not in net[0]:
                        continue
                    src = re.search(r"B\(B_VARIN,,([^,]+),", net[0])[1]
                    dst = re.search(r"B\(B_VAROUT,,([^,]+),", net[0])[1]
                    mem[dst] = int(src) if src.isdecimal() else mem[src]
                    writes.append(dst)
                passed = (r or a) and not b
                value = (1 if a else 2) if passed else (3 if r ^ b else 4)
                self.assertEqual((mem["OutWord"], mem["AuxWord"]), (value, value if passed else 9))
                self.assertEqual(writes, ["OutWord", "OutWord"] + (["AuxWord"] if passed else []))

    def test_sibling_transfer_restore(self):
        for version in ("7.7.4.0", "7.7.5.0"):
            report, source = extended(version)
            for count in (1, 2):
                move = dict(
                    op="transfer_segment",
                    id=report["edits"][1]["transition"],
                    count=count,
                    after_step=13,
                )
                audit, result = sfc_edit.plan(source, {}, "Mux", [move])
                self.assertEqual(audit["edits"][0]["source_lane"], 6)
                self.assertEqual(chart(result)[13]["next"], 22)
                restored = sfc_edit.plan(result, {}, "Mux", [move | dict(after_step=8)])[1]
                self.assertEqual(chart(source), chart(restored))
                for bad in [
                    {"after_step": 4},
                    {"after_step": 17},
                    {"after_step": 21},
                    {"count": 0},
                    {"count": 3},
                    {"count": True},
                ]:
                    with self.assertRaises(ValueError):
                        sfc_edit.plan(source, {}, "Mux", [move | bad])

    def test_nested_st_boolean_paths(self):
        st = "IF (Ready OR A) AND NOT B THEN IF A THEN D := INT#1; ELSE D := INT#2; END_IF; E := D; ELSIF Ready XOR B THEN D := INT#3; ELSE D := INT#4; END_IF;"
        args = dict(bools={"ready", "a", "b"}, local_names={"ready", "a", "b", "d", "e"})
        text = downgrade.lower(mixed(st), "LD", **args)[1]
        self.assertNotIn("NWTYPEST", text)
        rows = list(downgrade._statements(st, **args))
        for r, a, b in itertools.product([True, False], repeat=3):
            bits = dict(Ready=r, A=a, B=b)
            actual = [v for terms, v in rows if all(bits[k] != (flag == "N") for k, flag in terms)]
            want = (
                [("D := INT#1" if a else "D := INT#2"), "E := D"]
                if (r or a) and not b
                else [("D := INT#3" if r ^ b else "D := INT#4")]
            )
            self.assertEqual(actual, want)
        for bad in [
            "IF Ready OR B THEN B := TRUE; END_IF;",
            st.replace("OR A", "OR X0"),
            st.replace("END_IF;", ""),
            st.replace("XOR", "OR OR"),
            st.replace("E := D", "E := D / B"),
        ]:
            with self.assertRaises(ValueError):
                downgrade.lower(mixed(bad), "LD", **args)


class Migrate(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        key = self.root / "generated.fpxparam"
        key.write_bytes(os.urandom(32))
        self.enterContext(patch("fpwin_mcp.fpx_codec.transform", side_effect=AssertionError))
        self.ws = Workspace([self.root], self.root / "copies", fpx_profile=key)

    def create(self, model, output=None):
        net = dict(stages=["X0"], outputs=[output or dict(coil="R0")])
        spec = dict(
            model=model,
            programs=[
                dict(name="Main", networks=[dict(comment="合成"), net]),
                dict(name="Extra", enabled=False, networks=[{}]),
            ],
            io_comments={"X0": "测试"},
        )
        result = self.ws.create_gr7(model, fpx_project.plan(spec)[0]["plan_sha256"], spec)
        self.ws.load(result["path"])
        return Path(result["path"])

    def test_opaque_descriptors_roundtrip_never_enables_normal_edits(self):
        from tests.test_gr7_process import variant

        for nonempty in (True, False):
            doc = variant(nonempty)
            before = fpx_project._encode(doc.padded_data(), self.ws.fpx_provider)
            path = self.root / f"variant{nonempty}.fpx"
            path.write_bytes(before)
            self.ws.load(path)
            result = fpx_project.verify_file_roundtrip(self.ws.opened)
            self.assertTrue(result["exact_match"])
            self.assertEqual(result["opaque_pb_descriptors"], [1])
            self.assertTrue(result["read_only_reason"])
            self.assertIsNone(self.ws.fpx().programs[0]["enabled"])
            self.assertRaises(ValueError, fpx_project._blocks, self.ws.fpx())
            self.assertRaises(
                ValueError, gr7_migration.plan, self.ws, dict(model="FP0R16", migrate_current=True)
            )
            self.assertEqual(path.read_bytes(), before)

    def test_file_roundtrip(self):
        for model in fpx_project.MODELS:
            path = self.create(model)
            before = path.read_bytes()
            result = fpx_project.verify_file_roundtrip(self.ws.opened)
            self.assertTrue(result["exact_match"])
            self.assertFalse(result["ide_verified"])
            self.assertEqual(path.read_bytes(), before)
            with patch.object(fpx_project, "_encode", return_value=before[:-1]):
                self.assertRaisesRegex(
                    ValueError, "重编码", fpx_project.verify_file_roundtrip, self.ws.opened
                )

    def test_six_by_five(self):
        for src in fpx_project.MODELS:
            path = self.create(src)
            before = path.read_bytes()
            blocks = fpx_project._blocks(self.ws.fpx())
            for dst, code in fpx_project.MODELS.items():
                args = dict(model=dst, migrate_current=True)
                if src == dst:
                    self.assertRaises(ValueError, gr7_migration.plan, self.ws, args)
                    continue
                preview = gr7_migration.plan(self.ws, args)[0]
                self.assertFalse(preview["hardware_configuration_copied"])
                result = self.ws.create_gr7(src + "_" + dst, preview["plan_sha256"], args)
                saved = self.ws.read(result["path"], gr7=True).native()
                self.assertEqual(saved.profile, code)
                self.assertEqual(blocks, fpx_project._blocks(saved))
                self.assertEqual(saved.comment_digest(), self.ws.fpx().comment_digest())
                self.assertEqual(before, path.read_bytes())

    def test_explicit_target_serial_and_retention_migration(self):
        from fpwin_mcp import gr7_settings

        self.create("FP_XH_T", dict(function="F73", operands=["IADT18", "H2", "IDDT120"]))
        original = self.ws.fpx()
        target = dict(
            model="FP0R16",
            migrate_current=True,
            serial_ports={
                "COM1": dict(protocol="MEWTOCOL-COM", baud_rate=115200, station=31),
                "TOOL": dict(station=17),
            },
        )
        report = gr7_migration.plan(self.ws, target)[0]
        self.assertEqual(report["indexed_operands"], ["IADT18", "IDDT120"])
        self.assertEqual(report["max_checked_dt"], 121)
        self.assertFalse(report["hardware_configuration_copied"])
        self.assertEqual(report["hardware_configuration"], "target_overrides")
        with self.assertRaises(ValueError):
            self.ws.create_gr7(
                "Stale", report["plan_sha256"], target | dict(serial_ports={"TOOL": dict(station=18)})
            )
        for bad in (
            dict(retention=dict(dt_start=0)),
            dict(serial_ports={"COM2": dict(station=1)}),
            dict(serial_ports={"TOOL": dict(baud_rate=230400)}),
            dict(raw={}),
        ):
            with self.assertRaises(ValueError):
                gr7_migration.plan(self.ws, target | bad)
        saved = self.ws.create_gr7("Converted", report["plan_sha256"], target)
        self.ws.load(saved["path"])
        self.assertEqual(gr7_settings.typed(self.ws.fpx())["COM1"]["station"], 31)
        self.assertEqual(gr7_settings.typed(self.ws.fpx())["TOOL"]["station"], 17)
        self.assertEqual(fpx_project._blocks(self.ws.fpx()), fpx_project._blocks(original))
        xh = dict(
            model="FP_XH_T",
            migrate_current=True,
            retention={"dt_start": 32000},
            serial_ports={"COM3": dict(station=44)},
        )
        preview = gr7_migration.plan(self.ws, xh)[0]
        result = self.ws.create_gr7("Back", preview["plan_sha256"], xh)
        n = self.ws.read(result["path"], gr7=True).native()
        self.assertEqual(gr7_settings.typed(n)["COM3"]["station"], 44)
        self.assertEqual(gr7_settings.typed(n)["COM1"]["station"], 1)
        self.assertEqual(gr7_settings.inspect(n, True)["retention"]["dt_start"], 32000)

    def test_plan_binding_and_unsupported_targets(self):
        args = dict(model="FP0R16", migrate_current=True)
        self.create("FP_XH_T", dict(function="F381", operands=["H0", "K0"]))
        with self.assertRaisesRegex(ValueError, "FP-XH"):
            gr7_migration.plan(self.ws, args)
        self.create("FP0R_C32", dict(function="F1", operands=["DT12314", "DT1"]))
        with self.assertRaisesRegex(ValueError, "DT12315"):
            gr7_migration.plan(self.ws, args)
        path = self.create("FP0R_T32")
        preview = gr7_migration.plan(self.ws, args)[0]
        self.assertRaises(
            ValueError, self.ws.create_gr7, "Bad", preview["plan_sha256"], args | dict(model="FP0R_F32")
        )
        path.write_bytes(path.read_bytes() + b"x")
        self.assertRaises(ValueError, self.ws.create_gr7, "Bad", preview["plan_sha256"], args)
