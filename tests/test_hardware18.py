"""PMX, input allocation and user connection checks using synthetic projects."""

import struct
import tempfile
import unittest
from pathlib import Path

from fpwin_mcp import hardware, pro7
from fpwin_mcp.catalog import Catalog
from fpwin_mcp.configuration import config_delta
from fpwin_mcp.new_project import blank, plan
from fpwin_mcp.pmx import AXIS, channels_plan
from fpwin_mcp.pmx_usage import runtime_impact
from fpwin_mcp.project import PRO775, VERSION, Project
from fpwin_mcp.workspace import Workspace
from tests.samples import native, positioning


def raw_copy(project, values):
    """Construct unsupported values to exercise reads and imports."""
    db = Catalog(project.binary)
    for code, value in values.items():
        row = project.config.rows[code]
        db.replace_declaration(project.sysrows[row.key], row.patch(value))
    return Project(db.finish())


def network():
    return {
        "system:596": "9",
        "system:1400": "#1",
        "system:1560": "#2",
        "system:1464": "#2",
        "system:1496": "#1",
        "system:1592": "0",
        "system:1688": "192.168.1.45",
        "system:1624": "12005",
        "system:3776": "21000",
        "system:3992": "200",
        "system:1408": "#1",
        "system:1568": "#2",
        "system:1600": "12009",
        "system:3784": "21200",
        "system:4000": "30",
    }


class Pmx18Tests(unittest.TestCase):
    def test_named_bits_preserve_reserved_bits_and_manifest(self):
        raw = bytearray(positioning())
        struct.pack_into("<H", raw, 380, 0xFA85)
        p = Project(native(hardware={"pmx": bytes(raw), "pmx_room": 100}))
        changes = {
            "pmx:CH5.axis.pulse_output_mode": 0,
            "pmx:CH5.axis.positive_rotation": 1,
            "pmx:CH5.axis.home_nc": 0,
            "pmx:CH5.axis.near_home_nc": 1,
            "pmx:CH5.axis.limit_plus_nc": 1,
            "pmx:CH5.axis.limit_minus_nc": 1,
            "pmx:CH5.axis.repeat_count": 254,
        }
        out = p.render({}, settings=changes)
        self.assertEqual(out, p.render({}, settings=dict(reversed(changes.items()))))
        p.verify(out, {}, settings=changes)
        cfg = Project(out).config
        struct.pack_into("<H", raw, 380, 0xFABA)
        struct.pack_into("<H", raw, 26, 254)
        self.assertEqual(cfg.pmx.raw, raw)
        axis = cfg.pmx.axis(5, True)
        self.assertEqual(axis["pulse_output"], "Pulse/Sign")
        self.assertEqual(axis["positive_rotation"], "CCW")
        self.assertEqual(
            axis["inputs"], dict(home="NO", near_home="NC", limit_plus="NC", limit_minus="NC")
        )
        self.assertEqual(axis["repeat_mode"], "finite")
        self.assertEqual(AXIS["limit_minus_nc"].describe()["bit"], 5)
        self.assertEqual(AXIS["repeat_count"].describe()["area"], "COMMON_DATA")
        previous, current = p.config.pmx.snapshot(), cfg.pmx.snapshot()
        self.assertEqual(len(current), 2 + 6 * (16 + 20 * 7))
        self.assertEqual(
            {i for i in current if previous[i] != current[i]}, {"CH5.axis.control_code", "repeat_counts"}
        )
        self.assertIn("pmx:CH5.axis.home_nc", {row["key"] for row in config_delta(p.config, cfg)})
        with self.assertRaisesRegex(ValueError, "只读"):
            p.render({}, settings={"pmx:CH5.axis.control_code": 63})

    def test_repeat_count_and_runtime_common_data(self):
        source = (
            "F385_Positioning_WriteData(0, x, 1, 0, 1);\n"
            "F385_Positioning_WriteData(0, x, 1, SYS_POSITIONING_AREA_COMMON_DATA, 6);\n"
            "F385_Positioning_WriteData(5, x, 1, 2, 0);"
        )
        p = Project(native(hardware={"pmx": positioning(), "source": source, "pmx_room": 100}))
        settings = {"pmx:CH5.axis.repeat_count": 255, "pmx:CH5.axis.home_nc": 0}
        hits = runtime_impact(p, settings)["possible_overrides"]
        self.assertEqual([call["line"] for call in hits], [2, 3])
        self.assertEqual(hits[0]["fields"], ["pmx:CH5.axis.repeat_count"])
        self.assertEqual(hits[1]["fields"], ["pmx:CH5.axis.home_nc"])
        cfg = Project(p.render({}, settings=settings)).config
        self.assertEqual(cfg.pmx.axis(5, True)["repeat_mode"], "infinite")
        self.assertEqual(cfg.pmx.info()["infinite_repeat_channels"], [5])
        for count in (True, -1, 256, "3"):
            with self.subTest(count=count), self.assertRaises(ValueError):
                p.render({}, settings={"pmx:CH0.axis.repeat_count": count})

    def test_third_pair_roundtrip_and_group_copy(self):
        for version in (VERSION, PRO775):
            _, p = plan(dict(version=version, model="T", channels={"4": True, "5": True}))
            r, paired = channels_plan(p, {}, {}, {"4+5": True})
            self.assertTrue(r["requires_six_axes"])
            pmx = paired.config.pmx
            self.assertEqual(pmx.mask, 0x430)
            self.assertEqual(pmx.info()["interpolation_groups"], [[4, 5]])
            self.assertEqual(pmx.table(5, 1)["pattern_channel"], 4)
            self.assertEqual(pmx.table(5, 1)["interpolation_speed_mode"], "composite")
            self.assertFalse(pmx.axis(4, True)["editable"])
            with self.assertRaisesRegex(ValueError, "解除插补"):
                channels_plan(paired, {}, {"5": False})
            with self.assertRaisesRegex(ValueError, "插补轴组"):
                paired.render({}, settings={"pmx:CH5.axis.repeat_count": 5})
            _, copied = hardware.plan(p, {}, paired, ["motion"])
            self.assertEqual(copied.config.pmx.raw, pmx.raw)
            _, restored = channels_plan(copied, {}, {}, {"4+5": False})
            self.assertEqual(restored.config.stamp, p.config.stamp)

    def test_f385_dut_matches_control_word_and_common_offset(self):
        _, p = plan(
            {
                "definitions": [
                    dict(
                        kind="DUT",
                        name="Entry",
                        variables=[dict(name="First", type="WORD"), dict(name="Second", type="WORD")],
                    ),
                    dict(
                        kind="PRG",
                        name="Main",
                        variables=[dict(name="cfg", type="Entry")],
                        code="F385_Positioning_WriteData(0, Adr_Of_Var(cfg), 2, 0, 5);\n"
                        "F385_Positioning_WriteData(1, Adr_Of_Var(cfg), 2, 2, 0);",
                    ),
                ],
                "channels": {"1": True, "5": True},
            }
        )
        hits = runtime_impact(p, {"pmx:CH5.axis.repeat_count": 3, "pmx:CH1.axis.home_nc": 1})
        self.assertEqual(
            [
                [(m["source_member"], m["pmx_field"]) for m in row["source_fields"]]
                for row in hits["possible_overrides"]
            ],
            [[("Second", "CH5.axis.repeat_count")], [("First", "control_code")]],
        )

    def test_f385_backup_still_writes_when_backup_disabled(self):
        source = (
            "F385_Positioning_WriteData_Backup(0, x, 1, 2, 0, TRUE);\n"
            "E_F385_Positioning_WriteData_Backup(0, x, 1, 2, 0, s1_WriteToPersistentMemory:=FALSE);\n"
            "F385_Positioning_WriteData_Backup(0, x, 1, 2, 0, doSave);\n"
            "(* F385_Positioning_WriteData_Backup(0, x, 1, 2, 0, TRUE); *)"
        )
        p = Project(native(hardware={"pmx": positioning(), "source": source}))
        hits = runtime_impact(p, {"pmx:CH0.axis.home_nc": 1})["possible_overrides"]
        self.assertEqual([row["backup_requested"] for row in hits], [True, False, None])
        self.assertEqual(hits[2]["backup_expression"], "doSave")

    def test_interpolation_rechecks_both_axes_and_leading_pattern(self):
        spec = dict(channels={"0": True, "1": True})
        _, good = plan(
            spec
            | dict(
                settings={
                    "pmx:CH0.axis.home_coordinate": -8388608,
                    "pmx:CH1.table20.movement": 8388607,
                }
            )
        )
        channels_plan(good, {}, {}, {"0+1": True})
        for key, value in (
            ("pmx:CH1.axis.home_coordinate", -8388609),
            ("pmx:CH0.table20.movement", 8388608),
            ("pmx:CH0.table2.control_pattern", 3),
        ):
            _, bad = plan(spec | {"settings": {key: value}})
            with self.assertRaisesRegex(ValueError, "插补"):
                channels_plan(bad, {}, {}, {"0+1": True})


class Hardware18Tests(unittest.TestCase):
    def test_motion_import_and_channel_edits_agree_on_all_six_assignments(self):
        _, paired = plan(dict(channels={"0": True, "1": True}, interpolation={"0+1": True}))
        target = blank()
        self.assertEqual(paired.config.pmx.mask, 0x103)
        for changes in (
            {622: "#0", 454: "#0"},
            {622: "#0"},
            {454: "#0"},
            {618: "#1"},
            *({code: "#2"} for code in (454, 455, 456, 457, 617, 618)),
        ):
            donor = raw_copy(paired, changes)
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, "PMX"):
                    hardware.plan(target, {}, donor, ["motion"])
                with self.assertRaisesRegex(ValueError, "PMX"):
                    channels_plan(donor, {}, {"2": True})
        _, active = plan(dict(channels={"5": True}))
        with self.assertRaisesRegex(ValueError, "622"):
            hardware.plan(target, {}, raw_copy(active, {622: "#0"}), ["motion"])
        _, copied = hardware.plan(target, {}, paired, ["motion"])
        self.assertEqual(copied.config.pmx.raw, paired.config.pmx.raw)
        _, cleared = hardware.plan(copied, {}, target, ["motion"])
        self.assertEqual(cleared.config.pmx.mask, 0)

    def test_ethernet_import_checks_stored_enums_addresses_and_ports(self):
        target = blank()
        for code, value in (
            (596, "99"),
            (596, "7"),
            (1400, "#2"),
            (1464, "#9"),
            (1496, "#7"),
            (1568, "#3"),
            (554, "#2"),
            (1592, "00000"),
            (1600, "65536"),
            (1624, "invalid"),
            (1632, "-1"),
            (1096, "65536"),
            (1112, "00000"),
            (1688, "192.168.1.999"),
        ):
            donor = raw_copy(target, {1400: "#1", 1464: "#0", code: value})
            with self.subTest(code=code, value=value):
                self.assertIn(str(code), " ".join(donor.config.ethernet()["warnings"]))
                with self.assertRaisesRegex(ValueError, str(code)):
                    hardware.plan(target, {}, donor, ["ethernet"])
        with self.assertRaisesRegex(ValueError, "SNTP"):
            hardware.plan(target, {}, raw_copy(target, {542: "#1"}), ["ethernet"])
        _, donor = plan(dict(settings=network() | {"system:1624": "65535", "system:1600": "1"}))
        _, saved = hardware.plan(target, {}, donor, ["ethernet"])
        self.assertEqual(saved.config.rows[1592].value, "0")
        self.assertEqual(saved.config.rows[1600].value, "1")
        self.assertEqual(saved.config.rows[1624].value, "65535")

    def test_pc_link_and_ethernet_error_policy_are_independent(self):
        for version in (PRO775, VERSION):
            _, target = plan(dict(version=version, model="ET"))
            donor = raw_copy(target, {159: "8", 166: "7", 498: "#1", 499: "#1", 596: "9"})
            for group, expected in (("serial.pc_link", {159, 166}), ("ethernet.errors", {498, 499})):
                report, saved = hardware.plan(target, {}, donor, [group])
                self.assertEqual({c["id"] for c in report["changes"]}, expected)
                for key, row in saved.config.rows.items():
                    original = donor if key in expected else target
                    self.assertEqual(row.raw, original.config.rows[key].raw)
                self.assertEqual(saved.sources, target.sources)
                self.assertEqual(saved.tasks, target.tasks)

    def test_buffer_preflight_warning_is_not_a_compilation_error(self):
        _, p = plan(dict(settings=network()))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        src = root / "network.pro"
        src.write_bytes(p.binary)
        ws = Workspace([root], root / "out")
        ws.load(src)
        matrix = pro7.build_matrix(ws, dict(enabled=True, version=PRO775))
        self.assertTrue(matrix["ready_for_local_build"])
        self.assertEqual(
            [r["level"] for r in matrix["issues"] if r["code"] == "ethernet_buffer"],
            ["warning", "warning"],
        )
        with self.assertRaisesRegex(ValueError, "接收缓冲区"):
            blank().render({}, settings={"system:3776": "32764", "system:3992": "2"})

    def test_missing_and_declared_receive_arrays(self):
        _, missing = plan(dict(settings=network()))
        report = missing.config.ethernet()
        self.assertFalse(report["warnings"])
        self.assertFalse(report["compiler_reservation_checked"])
        self.assertEqual(len(report["advisories"]), 2)
        self.assertIn("DT21000", report["advisories"][0])
        self.assertIn("GVL", report["advisories"][1])
        arrays = [
            dict(name="Rx1", type="ARRAY [0..199] OF WORD", address="%MW5.21000"),
            dict(name="Rx9", type="ARRAY [1..30] OF WORD", address="%MW5.21200"),
        ]
        _, declared = plan(dict(settings=network(), global_variables=arrays))
        self.assertEqual(declared.config.ethernet()["advisories"], [])
        self.assertEqual(
            declared.config.ethernet("user9")["matching_globals"],
            [declared.find("GVL")["variables"][1]["id"]],
        )
        result, copied = hardware.plan(blank(), {}, declared, ["ethernet"])
        self.assertEqual(result["advisories"], report["advisories"])
        self.assertFalse(copied.find("GVL")["variables"])
        _, shifted = plan(
            dict(settings=network(), global_variables=[arrays[0] | {"address": "%MW5.21001"}])
        )
        self.assertEqual(len(shifted.config.ethernet()["advisories"]), 2)

    def test_fixed_word_array_boundaries_and_overlap(self):
        rx = dict(name="Rx1", type="ARRAY [0..9] OF WORD", address="%MW5.32755")
        _, p = plan(dict(global_variables=[rx]))
        self.assertEqual(p.find("GVL")["variables"][0]["fp"], "DT32755")
        for extra in (
            {"address": "%MW5.32756"},
            {"address": "%MD5.100"},
            {"type": "ARRAY [10..9] OF WORD"},
            {"type": "ARRAY [0..10] OF BOOL"},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                plan(dict(global_variables=[rx | extra]))
        with self.assertRaisesRegex(ValueError, "重叠"):
            plan(dict(global_variables=[rx, dict(name="Last", type="WORD", address="%MW5.32764")]))

    def test_user_socket_fields_and_buffer_ranges(self):
        _, p = plan(dict(settings=network()))
        summary = p.config.ethernet()
        self.assertEqual(summary["settings"]["user_connection_count"]["value"], "9")
        self.assertEqual(len(summary["user_connections"]), 9)
        self.assertEqual(summary["warnings"], [])
        self.assertTrue(summary["settings"]["time_zone"]["editable"])
        first = p.config.ethernet("user1")
        self.assertEqual(first["buffer"], dict(start=21000, last=21199, words=200))
        self.assertEqual(first["settings"]["open_method"]["value"], "#2")
        self.assertTrue(first["settings"]["auto_open"]["editable"])
        self.assertTrue(first["settings"]["transport"]["editable"])
        last = p.config.ethernet("user9", True)
        self.assertEqual(last["buffer"]["start"], 21200)
        self.assertFalse(any(item["editable"] for item in last["settings"].values()))
        self.assertFalse(blank().config.ethernet("user9")["within_configured_count"])
        _, q = hardware.plan(blank(), {}, p, ["ethernet"])
        self.assertEqual(q.config.ethernet()["user_connections"], summary["user_connections"])

    def test_socket_validation_does_not_replace_draft(self):
        _, p = plan(dict(settings=network()))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        src = root / "source.pro"
        src.write_bytes(p.binary)
        ws = Workspace([root], root / "out")
        ws.load(src)
        ws.set_settings("system", {"3776": "21230", "3784": "21000"}, p.config.sha256)
        prior = ws.current
        for changes in (
            {"596": "5"},
            {"596": "15"},
            {"4000": "2049"},
            {"3784": "32740"},
            {"3784": "21201"},
            {"1568": "#3"},
            {"1624": "0"},
            {"1688": "0.0.0.0"},
            {"1600": "0"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ws.set_settings("system", changes, prior.config.sha256)
            self.assertIs(ws.current, prior)
        ws.set_settings("system", {"1408": "#0", "596": "5"}, prior.config.sha256)
        saved = ws.save("Copy", ws.preview()["diff_sha256"])
        self.assertTrue(ws.verify_saved(saved["path"])["same_configuration"])
        self.assertEqual(src.read_bytes(), p.binary)

    def test_unknown_fields_and_imported_conflict(self):
        p = blank()
        source = raw_copy(p, {1560: "#9", 539: "#0", 172: "#2"})
        for code in (1560, 3776, 3992, 172):
            self.assertFalse(source.config.public(f"system:{code}")["editable"])
        invalid = raw_copy(p, {1400: "#1", 1464: "#2"})
        self.assertTrue(invalid.config.ethernet("user1")["warnings"])
        with self.assertRaisesRegex(ValueError, "目标端口"):
            hardware.plan(p, {}, invalid, ["ethernet"])
        conflicting = raw_copy(p, {172: "#1", 240: "#1"})
        rows = conflicting.config.summary()["input_assignments"]
        self.assertEqual([r["input"] for r in rows if r["conflict"]], ["X0"])
        self.assertEqual(
            rows[7]["system_ids"], dict(counter=179, pulse_catch=217, interrupt=247, filter=417)
        )
        with self.assertRaisesRegex(ValueError, "X0"):
            hardware.plan(p, {}, conflicting, ["inputs"])
        with self.assertRaisesRegex(ValueError, "X0"):
            conflicting.render({}, settings={"system:172": "#1"})
        cleared = Project(conflicting.render({}, settings={"system:172": "#0"}))
        self.assertFalse(cleared.config.input_assignments()[0]["conflict"])
