"""v0.17 checks on fresh project data, serial mocks and loopback only."""

import asyncio
import json
import random
import string
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fpwin_mcp import __main__ as cli
from fpwin_mcp import pro7, sfc, sfc_edit
from fpwin_mcp.catalog import Catalog
from fpwin_mcp.fpx_instructions import decode, matches
from fpwin_mcp.mewtocol import Monitor, Target, probe, serial_inventory
from fpwin_mcp.new_project import blank, plan
from fpwin_mcp.pmx import channels_plan
from fpwin_mcp.project import CONTENT_PAGE, PRO775, VERSION, Project, uint
from fpwin_mcp.workspace import Workspace
from tests.test_gr7_native import fields, network
from tests.test_new_project import application


def sequence():
    return dict(
        name="Sequence",
        variables=[dict(name=k, type="BOOL") for k in ("Ready", "Done")],
        steps=[
            dict(name="Idle", actions=["ClearDone"], condition="Ready"),
            dict(name="Working", actions=["SetDone"], condition="FinishStep"),
        ],
        actions={"ClearDone": "Done := FALSE;", "SetDone": "Done := TRUE;"},
        transitions={"FinishStep": "FinishStep := Done;"},
    )


def branches():
    return dict(
        name="Cycle",
        variables=[dict(name=k, type="BOOL") for k in ("LeftBranch", "RightBranch", "Done", "AllReady")],
        steps=[
            dict(
                name="Idle",
                choices=[
                    dict(when="LeftBranch", name="LoadLeft", condition="Done"),
                    dict(when="RightBranch", name="LoadRight", condition="Done"),
                ],
            ),
            dict(name="WaitReady", condition="AllReady"),
            dict(
                parallel=[dict(name="StepA", actions=["SetDone"]), dict(name="StepB")], condition="Done"
            ),
            dict(name="FinishStep", condition="AllReady"),
        ],
        actions={"SetDone": "Done := TRUE;"},
    )


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ws = Workspace([self.root], self.root / "dest")

    def test_free_index_has_upper_key_for_ide(self):
        _, p = plan(application(serial={"COM1": {"station": 12}}))
        db = Catalog(p.binary)
        for table in (4, 6):
            for page, upper in db.pages[table]:
                at = page + 36 + 166 * 12
                self.assertEqual(p.binary[at : at + 12], upper)

    def test_gateway_conflict_blocks_static_build_readiness(self):
        path = self.root / "invalid.pro"
        path.write_bytes(blank().render({}, settings={"system:556": "192.168.2.10"}))
        self.ws.load(path)
        result = pro7.build_matrix(self.ws, dict(enabled=True, version=PRO775))
        self.assertFalse(result["ready_for_local_build"])
        self.assertEqual(result["local_blockers"], ["project_errors"])
        self.assertIn("ethernet_network", [d["code"] for d in result["issues"]])

    def test_doctor_checks_actual_server_version(self):
        init = SimpleNamespace(serverInfo=SimpleNamespace(name="fpwin", version="0.14.0"))
        connection = MagicMock()
        connection.__aenter__.return_value = ()
        session = MagicMock()
        client = session.__aenter__.return_value
        client.initialize = AsyncMock(return_value=init)
        with (
            patch("mcp.client.stdio.stdio_client", return_value=connection),
            patch("mcp.ClientSession", return_value=session),
            self.assertRaisesRegex(RuntimeError, r"0\.14\.0"),
        ):
            asyncio.run(cli.doctor(dict(command="fake")))
        client.list_tools.assert_not_called()

    def test_environment_evidence_and_local_blockers(self):
        for name in ("sc_app.dll", "sc_base.dll", "fp2asc.dll"):
            (self.root / name).write_bytes(b"fixture")
        versions = {"sc_app.dll": VERSION, "sc_base.dll": None, "fp2asc.dll": PRO775}
        with (
            patch.object(pro7, "locate", return_value=(self.root / "fpwinpro.exe", VERSION)),
            patch.object(pro7, "idle", return_value=False),
            patch.object(pro7, "_file_version", side_effect=lambda path: versions[path.name]),
            patch.object(pro7, "launch") as start,
        ):
            info = pro7.Jobs(Workspace([self.root], read_only=True)).status()
            start.assert_not_called()
        self.assertEqual(info["blockers"], ["read_only", "ide_busy"])
        self.assertFalse(info["enabled"])
        self.assertEqual(
            [x["state"] for x in info["components"]],
            ["match", "unreadable", "missing", "different", "missing"],
        )
        self.assertEqual(len(info["component_warnings"]), 4)
        (self.root / "app.pro").write_bytes(blank().binary)
        self.ws.load("app.pro")
        result = pro7.build_matrix(self.ws, info)
        self.assertEqual(result["local_blockers"], ["read_only", "ide_busy", "older_ide"])
        self.assertFalse(result["ready_for_local_build"])
        self.assertEqual(result["component_warnings"], info["component_warnings"])

    def test_no_ide_can_still_inspect_both_targets(self):
        (self.root / "app.pro").write_bytes(blank().binary)
        self.ws.load("app.pro")
        with patch.object(pro7, "locate", side_effect=ImportError("pywin32")):
            info = pro7.Jobs(self.ws).status()
        result = pro7.build_matrix(self.ws, info)
        self.assertEqual(result["local_blockers"], ["ide_unavailable"])
        self.assertEqual(len(result["targets"]), 2)
        self.assertEqual(info["reason"], "pywin32")

    def test_first_program_after_function_block(self):
        from fpwin_mcp import additions

        _, p = plan({"definitions": [dict(kind="FB", name="Worker", code="(* no state *)")]})
        _, q = additions.plan(p, {}, programs=[dict(name="FirstProgram", code="(* new *)")])
        self.assertEqual(q.find("FirstProgram")["kind"], "PRG")
        self.assertEqual(q.find("Worker")["kind"], "FB")

    def test_three_parts_grow_shrink_and_tamper(self):
        text = "(*" + "".join(random.Random(174).choices(string.ascii_letters, k=94000)) + "*)"
        _, p = plan({"definitions": [dict(kind="PRG", name="Large", code=text)]})
        e = p.find("Large")
        k = e["body_id"]
        parts = p.contents[k].parts
        self.assertGreaterEqual(len(parts), 3)
        self.assertEqual(len(parts[0].data), CONTENT_PAGE)
        self.assertEqual(p.sources[e["id"]], text)
        self.assertEqual([uint(x.data, 4) for x in parts], list(range(len(parts))))
        changes = {e["id"]: "(* cropped *)"}
        data = p.render(changes)
        p.verify(data, changes)
        self.assertFalse(Project(data).contents[k].parts)
        self.assertEqual(len(Catalog(data).rows[7]), len(Catalog(p.binary).rows[7]) - len(parts) + 1)
        for ordinal in (0, 1, 65535):
            buf = bytearray(p.binary)
            struct.pack_into("<I", buf, parts[2].offset + 22, ordinal)
            with self.assertRaises(ValueError):
                Project(bytes(buf))

    def test_multi_chart_with_branch_topology_and_edit(self):
        spec = application(charts=[sequence(), branches()])
        r, p = plan(spec)
        self.assertEqual(p.tasks["Programs"], ["MainCycle", "Sequence", "Cycle"])
        self.assertEqual(len(r["charts"]), 2)
        entry = p.find("Cycle")
        view = sfc.read_chart(p, entry)
        self.assertEqual(view["linked_transitions"], 7)
        self.assertEqual(view["resolved_conditions"], 7)
        self.assertTrue(any(len(n.get("to_steps", [])) == 2 for n in view["items"]))
        self.assertTrue(any(len(n.get("from_steps", [])) == 2 for n in view["items"]))
        self.assertFalse("(* SFC *)" in p.sources.values())
        other = p.charts[entry["id"]]
        _, q = sfc_edit.plan(p, {}, "Sequence", [dict(op="rename_step", id=4, name="StartCycle")])
        self.assertEqual(q.charts[entry["id"]], other)
        self.assertNotEqual(q.charts, p.charts)
        result = self.ws.create_pro7("两张图", r["plan_sha256"], spec)
        self.assertTrue(self.ws.verify_saved(result["path"])["same_objects"])
        self.ws.load(result["path"])
        self.assertEqual(pro7.build_matrix(self.ws, {})["targets"][0]["route"], "downgrade_copy")
        report, earlier, _ = self.ws.downgrade_plan()
        self.assertEqual([item["st_bodies"] for item in report["sfc_charts"]], [3, 1])
        self.assertEqual(earlier.charts, p.charts)
        copied = self.ws.save_downgrade("Older", report["plan_sha256"])
        self.assertTrue(self.ws.verify_saved(copied["path"])["same_metadata"])
        self.assertFalse(report["verified_in_target_ide"])

    def test_sfc_downgrade_inspects_action_and_transition_code(self):
        from fpwin_mcp.downgrade import plan as downgrade

        chart = sequence()
        chart["actions"]["ClearDone"] = "Done := EQ_REAL(x, y);"
        chart["transitions"]["FinishStep"] = "FinishStep := IS_VALID_REAL(x);"
        _, p = plan(dict(charts=[chart]))
        report, earlier, _ = downgrade(p, {}, None)
        self.assertIsNone(earlier)
        self.assertEqual({r["child"] for r in report["blockers"]}, {"ClearDone", "FinishStep"})

    def test_incomplete_charts_rejected(self):
        for partial in (
            dict(repeat=True),
            dict(steps=[]),
            dict(actions={}),
            dict(transitions={}),
            dict(steps=[dict(name="Start", condition="Missing")]),
            dict(steps=[dict(name="Astep", condition="TRUE"), dict(name="astep", condition="TRUE")]),
            dict(steps=[dict(name="Start", choices=[])]),
            dict(steps=[dict(parallel=[dict(name="Astep")], condition="TRUE")]),
        ):
            with self.subTest(partial=partial), self.assertRaises(ValueError):
                plan(dict(charts=[sequence() | partial]))

    def test_no_inheritance_and_no_raw_settings_in_manifest(self):
        old = blank()
        src = self.root / "initial.pro"
        src.write_bytes(old.binary)
        self.ws.load(src)
        self.ws.set_settings("system", {"330": "12"}, old.config.sha256)
        prior = self.ws.current.sha256
        spec = {"settings": {"system:556": "192.168.1.25"}}
        r, _ = plan(spec)
        saved = self.ws.create_pro7("New", r["plan_sha256"], spec)
        self.assertTrue(self.ws.dirty)
        self.assertEqual(self.ws.current.sha256, prior)
        self.assertEqual(src.read_bytes(), old.binary)
        review = Path(saved["path"]).with_name("review.json").read_text(encoding="utf-8")
        self.assertNotIn("192.168.1.25", review)
        self.assertEqual(json.loads(review)["settings"], ["system:556"])
        with self.assertRaises(ValueError):
            plan({"settings": {"system:556": "192.168.2.10"}})

    def test_interp_and_counters(self):
        _, default = plan({"channels": {"0": False}, "interpolation": {"0+1": False}})
        self.assertEqual(default.binary, blank().binary)
        with self.assertRaisesRegex(ValueError, "无通道变更"):
            channels_plan(default, {}, {"0": False})
        _, p = plan(
            dict(
                channels={str(i): True for i in range(4)},
                interpolation={"0+1": True, "2+3": True},
                settings={f"system:{j}": "#1" for j in range(172, 180)},
            )
        )
        self.assertEqual(p.config.pmx.mask, 0x30F)
        self.assertTrue(all(p.config.rows[j].value == "#1" for j in range(172, 180)))
        with self.assertRaises(ValueError):
            channels_plan(p, {}, {"0": False})
        with self.assertRaises(ValueError):
            channels_plan(p, {}, {}, {"1+2": True})
        _, q = channels_plan(p, {}, {"0": False}, {"0+1": False})
        self.assertEqual(q.config.pmx.mask, 0x20E)
        self.assertEqual(q.config.pmx.raw[16:], p.config.pmx.raw[16:])
        self.assertEqual(q.config.rows[454].value, "#0")

    def test_cross_version_matrix_and_digest(self):
        path = self.root / "test.pro"
        for version in (VERSION, PRO775):
            _, p = plan(application(version=version, bindings=[]))
            path.write_bytes(p.binary)
            self.ws.load(path)
            result = pro7.build_matrix(self.ws, dict(version=PRO775, enabled=True))
            self.assertTrue(result["ready_for_local_build"])
            self.assertFalse(result["compiled_by_mcp"])
            self.assertEqual(result["issues"][-1]["code"], "unbound_program")
            self.assertEqual(
                result["targets"][0]["route"], "direct" if version == VERSION else "downgrade_copy"
            )
            path.write_bytes(b"replaced")
            with self.assertRaises(ValueError):
                pro7.build_matrix(self.ws, {})

    def test_progress_excludes_diagnostic_text(self):
        info = dict(batch_path=str(self.root / "test.scb"), pid=1, started_at=0)
        (self.root / "run.log").write_text(
            "project_open path\nonline_rebuild\nsensitive text", encoding="utf-16"
        )
        with patch.object(pro7, "_window_counts", return_value={"dialogs": 1}):
            state = pro7.progress(info)
        self.assertNotIn("sensitive", str(state))
        self.assertEqual(state["last_command"], "online_rebuild")
        self.assertTrue(state["waiting_for_operator"])


class TransportTests(unittest.TestCase):
    def test_pidsx_description_is_used_as_a_hint_only(self):
        item = SimpleNamespace(
            device="COM6",
            vid=1,
            pid=2,
            manufacturer=None,
            product=None,
            description="PIDSX PLC USB-COM (COM6) serial-secret",
        )
        with (
            patch("serial.tools.list_ports.comports", return_value=[item]),
            patch("serial.Serial") as op,
        ):
            result = serial_inventory()
            op.assert_not_called()
        self.assertTrue(result["ports"][0]["panasonic_label"])
        self.assertFalse(result["opened"])
        self.assertNotIn("serial-secret", str(result))

    def test_ports_do_not_open_or_disclose_serial_numbers(self):
        item = SimpleNamespace(
            device="COM3", vid=1, pid=2, serial_number="secret", product="USB", manufacturer="Panasonic"
        )
        with (
            patch("serial.tools.list_ports.comports", return_value=[item]),
            patch("serial.Serial") as op,
        ):
            result = serial_inventory("COM3")
            op.assert_not_called()
        self.assertTrue(result["ports"][0]["panasonic_label"])
        self.assertTrue(result["ports"][0]["configured"])
        self.assertNotIn("secret", str(result))

    def test_single_read_and_no_retry(self):
        for cpu in (True, False):
            m = Monitor(Target((100, 102), cpu=cpu))
            self.assertTrue(probe(m)["simulated"])
            with patch.object(m, "_exchange", side_effect=TimeoutError("timeout")) as tx:
                result = probe(m)
                self.assertFalse(result["responded"])
                tx.assert_called_once_with("#RT" if cpu else "#RDD0010000100")
                self.assertNotIn("values", result)

    def test_structural_is_read_only_and_checks_program_words(self):
        for code, alias in ((105, "BSR"), (106, "BSL"), (99, None)):
            grid = fields(9, [(code, 32, 31, 0), (21, 32, 21, 0)], 4)
            net = network(struct.pack(">4H", 0xF800 + code, 0xFA15, 0xFB00, 0xFD00), grid)
            ops = decode(net)
            self.assertEqual(ops[0]["source"], "structural")
            self.assertEqual(ops[0]["operands"], ["DT21"])
            self.assertNotIn("fields", ops[0])
            if alias:
                self.assertEqual(ops[0]["function"], f"F{code}_{alias}")
            self.assertFalse(matches(net, ops))
            bad = network(net.words[:-1] + b"\x01", grid)
            self.assertEqual(decode(bad)[0]["source"], "raw")

    def test_writable_decrement_still_requires_matching_words(self):
        for code, alias in (
            (37, "DEC"),
            (38, "DDEC"),
            (57, "BDEC"),
            (58, "DBDEC"),
            (105, "BSR"),
            (106, "BSL"),
        ):
            grid = fields(9, [(code, 32, 31, 0), (21, 32, 21, 0)], 3)
            net = network(struct.pack(">3H", 0xF800 + code, 0xFA15, 0xFB00), grid)
            ops = decode(net)
            self.assertEqual(ops[0]["source"], "grid")
            self.assertEqual(ops[0]["function"], f"F{code}_{alias}")
            self.assertEqual(ops[0]["operands"], ["DT21"])
            self.assertTrue(matches(net, ops))
            bad = network(net.words[:-1] + b"\x01", grid)
            self.assertEqual(decode(bad)[0]["source"], "raw")
