import base64
import unittest
from pathlib import Path

from fpwin_mcp import downgrade, variable_edits
from fpwin_mcp import variable_csv as vc
from fpwin_mcp.additions import plan
from fpwin_mcp.project import Project
from tests.test_pro775 import mixed, sample


class Conversions(unittest.TestCase):
    def test_native_chinese_export(self):
        header = "区段 1;区段 2;区段 3;区段 4;区段 5;区段 6;区段 7\r\n"
        rows = 'VAR_GLOBAL;G_Demo;%MW5.3245;DT3245;INT;;""\r\nVAR_GLOBAL;G_Units;%MW5.100;DT100;INT;3;"测试,组"\r\n'
        p = Project((Path(__file__).resolve().parents[1] / "demo/Mixed.pro").read_bytes())
        _, q = plan(p, {}, variables_csv="\ufeff" + header + rows)
        report = vc.export(q, "GVL", dialect="pro7")
        self.assertEqual(report["csv_text"], rows)
        self.assertTrue(report["ide_import"]["current_project_name_conflict"])
        self.assertEqual(vc.read(header.replace("区段", "Field") + rows), vc.read(rows))
        _, auto = plan(p, {}, global_variables=[dict(name="G_Demo", type="INT")])
        report, updated = variable_edits.plan(
            auto, {}, "GVL", variables_csv=header + rows, add_missing=True
        )
        self.assertEqual(
            report["preserved_auto_addresses"], [dict(name="G_Demo", csv_address="%MW5.3245")]
        )
        self.assertEqual([v["address"] for v in updated.find("GVL")["variables"]], ["", "%MW5.100"])
        self.assertRaises(ValueError, vc.export, q, "Program_1", dialect="pro7")

    def test_ide_csv(self):
        p = Project((Path(__file__).resolve().parents[1] / "demo/Mixed.pro").read_bytes())
        text = 'VAR_GLOBAL;Unit01;%MW5.18;DT18;INT;-5;"注释;逗号,双""引"\r\n'
        _, q = plan(p, {}, variables_csv=text)
        for sep in (";", ","):
            report = vc.export(q, "GVL", dialect="pro7", delimiter=sep)
            data = base64.b64decode(report["file_base64"]).decode("utf-16")
            self.assertEqual(report["csv_text"], data)
            self.assertEqual(vc.read(data), vc.read(text))
            self.assertEqual(vc.read(sep.join(vc.HEADERS[2]) + "\r\n" + data), vc.read(text))
        self.assertRaises(ValueError, vc.read, text.replace("DT18", "DT19"))
        self.assertRaises(ValueError, vc.read, text.replace("%MW5.18", ""))
        self.assertRaises(ValueError, vc.read, text.replace("VAR_GLOBAL", "VAR_RETAIN"))

    def test_expression_preserves_order(self):
        code = "DT101 := (DT100 + 2) * (DT100 - 1) / 3; data[0].count := -DT101;"
        p = Project(sample(mixed(code)))
        report, q, _ = downgrade.plan(p, {}, None)
        self.assertTrue(report["can_save"])
        self.assertIn("B(B_VARIN,,(DT100 + 2) * (DT100 - 1) / 3,", q.sources[3])
        self.assertIn("B(B_VAROUT,,data[0].count,", q.sources[3])
        self.assertEqual(q.version, "7.7.4.0")

    def test_typed_literals_round_trip_to_legacy_operands(self):
        values = [
            "WORD#16#CA_FE",
            "2#0010_0110 OR 8#77",
            "INT#-23",
            "REAL#1.2E-3",
            "BOOL#TRUE",
            "16#7F AND 1_024",
        ]
        code = " ".join(f"out{i} := {value};" for i, value in enumerate(values))
        report, q, _ = downgrade.plan(Project(sample(mixed(code))), {}, None)
        self.assertTrue(report["can_save"])
        self.assertEqual(q.version, "7.7.4.0")
        for value in values:
            expected = "-23" if value == "INT#-23" else value
            self.assertIn(f"B(B_VARIN,,{expected},", q.sources[3])
        for target in ("ELSE", "TRUE", "END_FOR"):
            report, q, _ = downgrade.plan(Project(sample(mixed(f"{target} := 16#FF;"))), {}, None)
            self.assertFalse(report["can_save"])

    def test_unsupported_expressions(self):
        for value in [
            "16#",
            "2#102",
            "8#8",
            "16#FF_",
            "BOOL#2",
            "WORD#-1",
            "REAL#1.2E-",
            "INT#1.2",
            "INT#32768",
            "INT#-32769",
            "1__0",
            "16#AA,5",
            "f(x)",
            "(a+b",
            "(a)(b)",
            "a[b]",
            "a,,b",
            "()",
            "1+",
            "a+))",
            "a; Y := b",
            "x* / y",
            "a::b",
            "a + 'hello'",
        ]:
            self.assertFalse(downgrade._expression(value), value)
