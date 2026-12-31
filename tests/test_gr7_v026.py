"""Offline GR7 checks for serial layouts, compound edits and indexed instructions."""

import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fpwin_mcp import gr7_settings as cfg
from fpwin_mcp.fpx_batch import apply_edits
from fpwin_mcp.fpx_defaults import MODELS, defaults
from fpwin_mcp.fpx_instructions import decode
from fpwin_mcp.fpx_project import _prepare, export_spec
from fpwin_mcp.fpx_trace import requirements, trace_project
from fpwin_mcp.project import Project
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace
from tests.samples import GR_BODY, native
from tests.test_gr7_indexed23 import function
from tests.test_gr7_v025 import op, spec


class IndexedData(unittest.TestCase):
    def test_every_supported_index_register(self):
        for i in range(14):
            key = f"I{i:X}"
            with self.subTest(key=key):
                src = spec(
                    op("F81", "DT2", key),
                    op("F11", "K3", key + "DT10", key + "DT11"),
                    op("F10", key + "DT10", key + "DT11", key + "DT100"),
                    op("F80", key, "DT104"),
                )
                n = _prepare(src)[1]
                self.assertTrue(export_spec(n)["matching_except_timestamps"])
                self.assertEqual(
                    trace_project(n, dict(X0=True), dt_values=dict(DT2=0x14))["final_dt"],
                    {"DT2": 20, key: 14, "DT24": 3, "DT25": 3, "DT114": 3, "DT115": 3, "DT104": 20},
                )

    def test_authoring_matches_independently_coded_grid_and_stream(self):
        cases = [
            (
                op("F81", "DT2", "ID"),
                function(81, [(2, 21, 0), (13, 29, 0)], "F851 FA02 FB00 FA00 FADF"),
            ),
            (
                op("F11", "K3", "IDDT10", "IDDT11"),
                function(
                    11,
                    [(3, 40, 8192), (10, 21, 0x1D0), (11, 21, 0x1D0)],
                    "F80B FA03 FC00 DB0A D900 DB0B D900",
                ),
            ),
            (
                op("F10", "ICDT0", "ICDT2", "DT3"),
                function(
                    10,
                    [(0, 21, 0x1C0), (2, 21, 0x1C0), (3, 21, 0)],
                    "F80A DB00 FB00 DB02 FB00 FA03 FB00",
                ),
            ),
        ]
        for row, reference in cases:
            with self.subTest(row=row):
                new = _prepare(spec(row))[1].select("Main", 1)
                self.assertEqual(new.words, reference.words)
                self.assertEqual(new.image[12:], reference.image[12:])

    def test_combined_scan_and_rewrite(self):
        rows = [
            op("F81", "DT2", "ID"),
            op("F11", "K3", "IDDT10", "IDDT11"),
            op("F10", "IDDT10", "IDDT11", "ICDT100"),
            op("F80", "ID", "DT104"),
        ]
        n = _prepare(spec(*rows))[1]
        before = trace_project(n, dict(X0=True), dt_values=dict(IC=2, DT2=0x14))["final_dt"]
        self.assertEqual(before, dict(IC=2, DT2=20, ID=14, DT24=3, DT25=3, DT102=3, DT103=3, DT104=20))
        edits = [
            dict(operation="operand", name="Main", number=i, offset=1, index=index, operand=value)
            for i, index, value in [(1, 2, "IA"), (2, 3, "IDDT12"), (3, 3, "ICDT110"), (4, 1, "IC")]
        ]
        new, _ = apply_edits(n, edits)
        for project in (n, new):
            self.assertTrue(export_spec(project)["matching_except_timestamps"])
        after = trace_project(new, dict(X0=True), dt_values=dict(IC=12, ID=1, DT2=0x14))["final_dt"]
        self.assertEqual(
            after, dict(IC=12, ID=1, DT2=20, IA=14, DT11=3, DT12=3, DT13=3, DT122=3, DT123=3, DT104=0x12)
        )

    def test_indexed_range_guards(self):
        for row in [
            op("F10", "I0DT0", "I1DT2", "DT4"),
            op("F10", "DT0", "DT2", "DT2"),
            op("F10", "DT0", "DT2", "I3DT12313"),
            op("F11", "K-1", "IDDT0", "IDDT1"),
            op("F11", "K1", "IDDT0", "IDDT256"),
            op("F80", "I1", "I2"),
            op("F81", "I1DT0", "I2"),
            op("F80", "I2", "DT12315"),
        ]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                _prepare(spec(row, model="FP0R16"))
        for row in [
            op("F11", "K3", "IDDT0", "IDDT1"),
            op("F10", "IDDT0", "IDDT1", "DT100"),
            op("F10", "DT0", "DT1", "IDDT0"),
        ]:
            n = _prepare(spec(row, model="FP0R16"))[1]
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "DT12315"):
                trace_project(
                    n, dict(X0=True), dt_values=dict(ID=12314, DT12314=0, DT12315=0, DT0=1, DT1=2)
                )

    def test_invalid_edit_does_not_change_source(self):
        n = _prepare(
            spec(
                op("F10", "IDDT0", "IDDT1", "DT100"),
                op("F11", "K3", "IDDT0", "IDDT1"),
                op("F10", "DT0", "DT2", "DT10"),
                model="FP0R16",
            )
        )[1]
        for num, index, value in [
            (1, 2, "IDDT256"),
            (1, 3, "DT12314"),
            (2, 3, "IDDT256"),
            (2, 2, "I1DT1"),
            (3, 3, "DT2"),
        ]:
            with self.subTest(number=num, value=value), self.assertRaises(ValueError):
                apply_edits(
                    n,
                    [
                        dict(
                            operation="operand",
                            name="Main",
                            number=num,
                            offset=1,
                            index=index,
                            operand=value,
                        )
                    ],
                )
        self.assertTrue(export_spec(n)["matching_except_timestamps"])


class Serial(unittest.TestCase):
    def test_imported_fixture_with_tool_port(self):
        # Imported to a separate .pro using Control FPWIN Pro 7.7.5.0.
        profile = MODELS["FP0R16"]
        before = defaults(profile)[1]
        ports = dict(
            TOOL=dict(station=12, baud_rate=38400, parity="even"),
            COM1=dict(
                station=23,
                baud_rate=115200,
                parity="none",
                protocol="general_purpose",
                rx_start=7000,
                rx_words=41,
                header="STX",
                terminator="ETX",
            ),
        )
        after, _ = cfg.configure(profile, before, ports)
        self.assertEqual(cfg.words(after)[410:418], [0x170C, 1, 0x0020, 0x7107, 3, 0x0264, 7000, 41])
        self.assertEqual(after[:852], before[:852])
        self.assertEqual(after[868:], before[868:])
        self.assertEqual(cfg.configure(profile, after, ports)[0], after)

    def test_rebuild_and_batch(self):
        for model in ("FP0R16", "FP0R_C32", "FP0R_T32", "FP0R_F32"):
            with self.subTest(model=model):
                _, n, _ = _prepare(spec(model=model))
                updated, batch = apply_edits(
                    n,
                    [
                        dict(
                            operation="serial",
                            serial_ports={"COM1": cfg.PRESETS["ky_2_28"], "TOOL": {"station": 12}},
                        )
                    ],
                )
                self.assertEqual(batch["changed_sections"], [1])
                self.assertEqual(cfg.typed(n)["TOOL"]["station"], 1)
                self.assertEqual(cfg.typed(updated)["TOOL"]["station"], 12)
                self.assertTrue(
                    cfg.check_link(updated, "COM1", None, "ky_2_28", 0, 10)["parameters_match"]
                )
                self.assertTrue(export_spec(updated)["matching_except_timestamps"])
                view = cfg.inspect(updated, False)
                self.assertEqual(set(view["editable_by_port"]), {"TOOL", "COM1"})
                self.assertNotIn("rx_start", view["editable_by_port"]["TOOL"])
                self.assertFalse(view["editable_retention"])
                self.assertFalse(cfg.inspect(updated, True)["editable_by_port"])

    def test_capacity_and_profile_guards(self):
        good = dict(protocol="general_purpose", rx_start=12313, rx_words=2)
        _, n, _ = _prepare(spec(model="FP0R16", serial_ports={"COM1": good}))
        for port, invalid in (
            ("COM2", good),
            ("COM0", good),
            ("TOOL", good),
            ("COM1", dict(rx_timeout_10us=10)),
            ("COM1", dict(baud_rate=230400)),
            ("COM1", dict(rx_start=12314)),
            ("COM1", dict(protocol="Modbus RTU", data_bits=7)),
        ):
            with self.assertRaises(ValueError):
                cfg.configure(n.profile, cfg.payload(n), {port: invalid})
        for model in ("FP0R_C32CTT23", "FP_XH_T", "FP0R_C32", "FP0R16"):
            profile = MODELS[model]
            data = bytearray(defaults(profile)[1])
            if model != "FP0R_C32CTT23":
                struct.pack_into(">H", data, 32, 48)
            with self.assertRaises(ValueError):
                cfg.configure(profile, data, {"COM1": {"station": 42}})


class ConvertedPorts(unittest.IsolatedAsyncioTestCase):
    def fixture(self):
        fields = [
            (521, 524, 525, 528, 532, 598, 4096),
            (330, 333, 334, 335, 338, 339, 0),
            (350, 354, 355, 356, 359, 360, 2048),
            (603, 606, 607, 608, 611, 612, 6144),
        ]
        extra = []
        for station, data, parity, stop, baud, start, dt in fields:
            if station != 330:
                extra.extend(
                    [(station, "站号", "1"), (station + 1, "通信模式", "#0"), (baud, "通信速度", "#5")]
                )
            extra.extend(
                [
                    (data, "数据位", "#0"),
                    (parity, "校验", "#1"),
                    (stop, "停止位", "#0"),
                    (start, "起始", str(dt)),
                    (start + 1, "字数", "2048"),
                ]
            )
        return native(hardware={"gr_body": GR_BODY, "baud": "#5", "extra_settings": extra})

    async def test_mcp_compares_every_port_and_preserves_snapshot(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        f = root / "converted.pro"
        f.write_bytes(self.fixture())
        ws = Workspace([root], read_only=True)
        ws.load(f)
        initial = ws.opened
        service = create_server(ws)

        async def compare(src):
            result = await service.call_tool(
                "check_gr7_communication",
                dict(port="COM1", spec=src, converted_path=f.name, expected=dict(station=1)),
            )
            self.assertTrue(result[1]["parameters_match"])
            return result[1]["conversion"]

        same = await compare(spec())
        self.assertEqual(same["source"], "spec")
        self.assertIsNone(same["fpx_sha256"])
        self.assertTrue(same["model_matches"] and same["fields_match"])
        self.assertEqual(same["compared_fields"], 32)
        self.assertEqual(same["missing"], [])
        self.assertFalse(same["program_equivalence_checked"])
        changed = await compare(spec(serial_ports={"COM3": {"station": 17}}))
        self.assertFalse(changed["fields_match"])
        self.assertEqual(changed["differences"], [dict(port="COM3", field="station", fpx=17, pro=1)])
        wrong = await compare(spec(model="FP0R16"))
        self.assertFalse(wrong["model_matches"])
        self.assertIsNone(wrong["fields_match"])
        self.assertEqual(wrong["compared_fields"], 0)
        self.assertIs(ws.opened, initial)
        self.assertEqual(initial.binary, f.read_bytes())

    def test_missing_fields_and_empty_conversion(self):
        n = _prepare(spec(serial_ports={"COM1": {"baud_rate": 115200}}))[1]
        result = cfg.compare_conversion(n, Project(native(hardware={"gr_body": GR_BODY})))
        self.assertEqual(result["compared_fields"], 3)
        self.assertEqual(len(result["missing"]), 29)
        self.assertIsNone(result["fields_match"])
        for invalid in ({}, {"gr_body": GR_BODY, "main_name": "GR_1_README"}):
            with self.assertRaisesRegex(ValueError, "LD_GR"):
                cfg.compare_conversion(n, Project(native(hardware=invalid)))


def branch_edit():
    original = spec(dict(contacts=["R3"], coil="R1"), dict(comment="keep"))
    original["programs"].append(dict(name="Logic", networks=[dict(contacts=["R4"], coil="R2")]))
    edit = dict(
        operation="control_splice",
        ranges=[
            dict(
                name="Main",
                number=1,
                remove_count=1,
                networks=[dict(stages=["X0"], call=7), dict(end_main=True)],
            ),
            dict(name="Logic", number=1, remove_count=0, networks=[dict(sub=7)]),
            dict(name="Logic", number=2, remove_count=0, networks=[{"return": True}]),
        ],
    )
    return original, edit


class ControlSplice(unittest.TestCase):
    def setUp(self):
        base, self.edit = branch_edit()
        self.original = _prepare(base)[1]

    def test_link_subroutine_and_restore(self):
        edited, report = apply_edits(self.original, [self.edit])
        linked = report["operations"][0]["change"]["after"]
        self.assertEqual((linked["calls"], linked["subroutines"], linked["max_call_depth"]), (1, 1, 1))
        exported = export_spec(edited)
        self.assertTrue(exported["matching_except_timestamps"])
        self.assertEqual(exported["spec"]["programs"][0]["networks"][2], {"comment": "keep"})
        for active in (False, True):
            result = trace_project(edited, points=["R2"], bit_values=dict(X0=active, R4=True, R2=False))
            self.assertEqual(result["items"][0]["values"], {"R2": active})
        undone, _ = apply_edits(
            edited,
            [
                dict(
                    operation="control_splice",
                    ranges=[
                        dict(name="Logic", number=3, remove_count=1, networks=[]),
                        dict(
                            name="Main",
                            number=1,
                            remove_count=2,
                            networks=[dict(contacts=["R3"], coil="R1")],
                        ),
                        dict(name="Logic", number=1, remove_count=1, networks=[]),
                    ],
                )
            ],
        )
        self.assertEqual(self.original.snapshot(), undone.snapshot())

    def test_atomic_failures(self):
        original = self.original.snapshot()
        a, b, c = self.edit["ranges"]
        for parts in (
            [],
            [a],
            [a, b],
            [a, c],
            [a, b, c, b],
            [a, b, c, b | dict(number=2, networks=[dict(sub=7)])],
            [a, b, c, a | dict(number=2)],
            [a | dict(number=True), b, c],
            [a | dict(networks=[dict(stages=["X0"], call=9), dict(end_main=True)]), b, c],
            [b | dict(networks=[dict(contacts=["R2"], coil="R2")])],
            [
                b
                | dict(
                    networks=[
                        dict(stages=["X0"], next_process=21),
                        dict(process=22, coil="R12"),
                        dict(end_processes=True),
                    ]
                )
            ],
            [b | dict(networks=[dict(stages=["X0"], loop=77, counter="DT100")])],
        ):
            with self.subTest(parts=parts), self.assertRaises(ValueError):
                apply_edits(self.original, [dict(operation="control_splice", ranges=parts)])
            self.assertEqual(original, self.original.snapshot())

    def test_step_and_loop(self):
        for control, rows in (
            (
                "processes",
                [
                    dict(stages=["X0"], next_process=12),
                    dict(process=12, coil="R12"),
                    dict(end_processes=True),
                ],
            ),
            (
                "loops",
                [
                    dict(stages=["X0"], loop=1, counter="DT0"),
                    dict(contacts=["R1"], coil="R3"),
                    dict(label=1),
                ],
            ),
        ):
            edit = self.edit | dict(ranges=[self.edit["ranges"][0] | dict(networks=rows)])
            changed, report = apply_edits(self.original, [edit])
            self.assertTrue(export_spec(changed)["matching_except_timestamps"])
            self.assertEqual(report["operations"][0]["change"]["after"][control], 1)


class TextInstructions(unittest.TestCase):
    def test_read_only_form_survives_unrelated_changes_but_cannot_be_cloned(self):
        original = _prepare(spec(op("F73", "DT10", "H2", "DT20")))[1]
        net = original.select("Main", 1)
        # Simulate a legacy control word outside the modeled 1..4 byte range.
        _, doc = original.rewrite(
            [
                (net.code + 16 + 8, 2, bytes.fromhex("FA05")),
                (net.grid + 12 + 8 * 20, 8, struct.pack(">Q", 5)),
            ],
            {3, 40},
        )
        before = doc.select("Main", 1)
        self.assertEqual(decode(before)[-1]["fields"], [])
        _, edited, _ = doc.set_device("Main", 1, 1, 1, "X2")
        rename = dict(operation="program", action="rename", name="Main", new_name="Revised")
        new, _ = apply_edits(edited, [rename])
        after = new.select("Revised", 1)
        self.assertEqual(before.words[2:], after.words[2:])
        self.assertEqual(before.image[32:], after.image[32:])
        with self.assertRaisesRegex(ValueError, "F73"):
            apply_edits(edited, [rename | dict(action="clone")])

    def test_indexed_spans_and_partial_target(self):
        n = _prepare(
            spec(
                op("F73", "I0DT100", "H2", "I5DT200"),
                op("F74", "I5DT200", "H4", "I8DT300"),
                op("F73", "ICDT400", "H1", "DT500"),
                op("F74", "DT500", "H2", "IDDT600"),
            )
        )[1]
        self.assertTrue(export_spec(n)["matching_except_timestamps"])
        initial = {x["address"] for x in requirements(n)["items"] if x.get("initial")}
        self.assertTrue({"I0", "I5", "I8", "IC", "ID"} <= initial)
        data = dict(I0=2, I5=3, I8=5, IC=0, ID=6, DT102=0x1234, DT400=0x82, DT606=0x4600)

        def run(**changes):
            return trace_project(
                n, points=["DT305", "DT606"], bit_values={"X0": True}, dt_values=data | changes
            )

        values = run()["final_dt"]
        self.assertEqual(
            (values["DT203"], values["DT204"], values["DT305"], values["DT606"]),
            (0x3433, 0x3231, 0x1234, 0x4682),
        )
        for changes in (dict(DT102=0x1A), dict(I0=-101), dict(ID=32764)):
            with self.assertRaises(ValueError):
                run(**changes)
        with self.assertRaises(ValueError):
            del data["ID"]
            run()

    def test_limit_and_patch(self):
        original = _prepare(spec(op("F73", "I1DT10", "H2", "I2DT120"), model="FP0R16"))[1]
        edit = dict(operation="operand", name="Main", number=1, offset=1, index=3, operand="I2DT12313")
        patched, _ = apply_edits(original, [edit])
        self.assertTrue(export_spec(patched)["matching_except_timestamps"])
        for operand in ("I3DT100", "DT100", "I2DT12314"):
            with self.assertRaises(ValueError):
                apply_edits(original, [edit | dict(operand=operand)])
        with self.assertRaisesRegex(ValueError, "12314"):
            trace_project(
                patched, points=["DT12314"], bit_values=dict(X0=True), dt_values=dict(I1=0, I2=1, DT10=9)
            )
        with self.assertRaisesRegex(ValueError, "12314"):
            _prepare(spec(op("F74", "I1DT12314", "H4", "DT20"), model="FP0R16"))
