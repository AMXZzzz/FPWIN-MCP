"""Exercise public tools through a real MCP stdio session."""

import json
import sys
import tempfile
import tomllib
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from subprocess import check_output

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from examples.sul import DUT, FUN
from fpwin_mcp import __version__, fpx_codec
from tests.samples import GR_BODY, ST, archive, asc, gr7, native, plain_fpx, positioning
from tests.test_manual import ET, FP7, TOPIC, make_gr7, make_help

ROOT = Path(__file__).resolve().parents[1]
EDIT = {
    "advance_pro7_batch",
    "set_gr7_serial_ports",
    "set_gr7_retention",
    "save_variable_csv",
    "save_pro7_hardware",
    "create_pro7_project",
    "save_plc_migration",
    "save_pro7_refactor",
    "save_pro7_sfc",
    "save_pro7_additions",
    "save_pro7_copy",
    "save_pro7_variables",
    "save_pro7_repair",
    "save_pro7_downgrade",
    "insert_st_network",
    "set_st_network",
    "create_sul_library",
    "edit_sul_object",
    "copy_gr7_network",
    "splice_gr7_networks",
    "create_gr7_project",
    "edit_gr7_program_block",
    "edit_gr7_batch",
    "edit_gr7_network",
    "transfer_gr7_networks",
    "set_gr7_operand",
    "set_gr7_parallel",
    "set_gr7_rung",
    "set_gr7_device",
    "set_gr7_io_comment",
    "compile_project",
    "export_pro7_project",
    "import_gr7_project",
    "set_pmx_axis",
    "set_pmx_table",
    "create_review_copy",
    "set_plc_ethernet",
    "save_pmx_channels",
    "set_plc_serial_port",
    "stage_plc_migration",
    "set_communication_parameters",
    "set_system_registers",
    "set_task_order",
    "set_pou_code",
    "set_ladder_network",
    "replace_pou_text",
    "set_variable_address",
    "save_project",
    "discard_changes",
}
READ = {
    "check_gr7_communication",
    "get_gr7_system_registers",
    "analyze_gr7_timing",
    "compare_gr7_readback",
    "inspect_axis_configuration",
    "simulate_axis_motion",
    "encode_motion_control",
    "analyze_axis_logic",
    "decode_motion_control",
    "inspect_pro7_build",
    "inspect_pro7_hardware",
    "inspect_new_pro7_project",
    "inspect_pro7_refactor",
    "inspect_pro7_sfc",
    "find_plc_templates",
    "inspect_pro7_additions",
    "inspect_pro7_copy",
    "inspect_pro7_variables",
    "export_variable_csv",
    "inspect_project_structure",
    "get_project_snapshot",
    "diagnose_pro7_file",
    "inspect_pro7_repair",
    "get_dut_structure",
    "get_sfc_chart",
    "inspect_pro7_downgrade",
    "check_sul_install",
    "get_sul_status",
    "get_sul_object",
    "get_gr7_instructions",
    "get_gr7_native_status",
    "get_gr7_steps",
    "get_pro7_status",
    "list_pro7_jobs",
    "inspect_pro7_batch",
    "get_gr7_program",
    "inspect_gr7_program_body",
    "inspect_gr7_batch",
    "trace_gr7_program",
    "simulate_gr7_controller",
    "inspect_new_gr7_project",
    "get_gr7_network",
    "search_gr7_devices",
    "get_pmx_configuration",
    "get_pmx_table",
    "get_pmx_runtime_writes",
    "get_compile_report",
    "inspect_gr7_project",
    "get_plc_ethernet",
    "inspect_pmx_channels",
    "get_plc_serial_ports",
    "get_manual_status",
    "list_plc_types",
    "search_manual",
    "get_manual_topic",
    "get_instruction",
    "get_system_variable",
    "get_system_register",
    "check_instruction_support",
    "check_plc_compatibility",
    "get_plc_configuration",
    "get_system_registers",
    "get_communication_parameters",
    "compare_plc_configuration",
    "inspect_plc_migration",
    "list_projects",
    "open_project",
    "get_project_status",
    "list_objects",
    "get_variables",
    "get_pou_code",
    "search_code",
    "list_ladder_networks",
    "get_ladder_network",
    "compare_project",
    "preview_changes",
    "validate_project",
    "get_call_graph",
    "get_object_diff",
    "compare_libraries",
    "verify_saved_project",
    "close_project",
}


class ServerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "项目 源"
        self.root.mkdir()
        self.out = self.root.parent / "副本"
        (self.root / "main.asc").write_bytes(asc())
        (self.root / "bundle.zip").write_bytes(archive())
        (self.root / "different.asc").write_bytes(asc(ST.replace("+ 1", "+ 2")))
        self.cli = ["-X", "utf8", "-B", "-m", "fpwin_mcp", "--root", str(self.root)]

    @asynccontextmanager
    async def client(self, read_only=False):
        extra = ["--read-only"] if read_only else ["--output", str(self.out)]
        opts = StdioServerParameters(command=sys.executable, args=self.cli + extra, cwd=ROOT)
        async with stdio_client(opts) as io, ClientSession(*io) as session:
            init = await session.initialize()
            self.assertEqual(init.serverInfo.version, __version__)
            self.assertEqual(init.serverInfo.name, "fpwin")
            tools = (await session.list_tools()).tools
            self.assertEqual({t.name for t in tools}, READ if read_only else READ | EDIT)
            self.assertTrue(all(t.outputSchema and t.outputSchema["type"] == "object" for t in tools))

            async def call(tool, fail=False, **args):
                result = await session.call_tool(tool, args)
                self.assertEqual(bool(result.isError), fail, (tool, result.content[0].text[:250]))
                if not fail:
                    self.assertEqual(result.structuredContent, json.loads(result.content[0].text))
                    return result.structuredContent

            yield call

    async def test_gr7_batch_and_series_over_stdio(self):
        import os

        from tests.test_fpx_batch import EDITS
        from tests.test_ldgr_series import MIXED

        profile = self.root.parent / "test.fpxparam"
        profile.write_bytes(os.urandom(32))
        self.cli += ["--fpx-profile", str(profile)]
        raw = native(hardware={"gr_body": MIXED})
        (self.root / "Converted.pro").write_bytes(raw)
        async with self.client(True) as call:
            await call("open_project", path="Converted.pro")
            net = await call("get_gr7_network", name="Main", number=2)
            self.assertFalse(net["series_editable"])
            self.assertFalse(net["redraw_editable"])
            result = await call("inspect_new_gr7_project", spec={}, edits=EDITS, body_name="Aux")
            trace = await call(
                "trace_gr7_program",
                spec=result["spec"],
                bit_values={"R0": True, "R1": False, "R2": False, "R3": False},
                scans=[{"X0": False}, {"X0": True}],
            )
            self.assertEqual(trace["plan_sha256"], result["plan_sha256"])
            self.assertTrue(trace["final_bits"]["Y2"])
            args = dict(
                spec=result["spec"],
                bit_values={"R0": True, "R1": False, "R2": False, "R3": False},
                scans=[{"X0": False}, {"X0": True}],
            )
            watch = await call("trace_gr7_program", view="watch", points=["Y2"], **args)
            self.assertEqual([i["values"]["Y2"] for i in watch["items"]], [False, True])
            await call("trace_gr7_program", view="watch", fail=True, **args)
            await call("trace_gr7_program", points=["Y2"], fail=True, **args)
            self.assertFalse(self.out.exists())
        async with self.client() as call:
            await call("open_project", path="Converted.pro")
            self.assertTrue((await call("get_gr7_network", name="Main", number=2))["series_editable"])
            await call(
                "set_gr7_rung",
                name="Main",
                number=2,
                contacts=["X2", "/R4", "X3"],
                coil="Y5",
                expected_sha256=net["network_sha256"],
            )
            self.assertEqual(
                (await call("get_gr7_network", name="Main", number=2))["series"]["coil"], "Y5"
            )
            await call("discard_changes")
            self.assertEqual((self.root / "Converted.pro").read_bytes(), raw)
            definition = dict(
                stages=["X0", [["R1", "/R2"], ["X3"]]],
                outputs=[dict(function="F30", operands=["DT1", "K2", "DT3"])],
            )
            await call(
                "set_gr7_parallel",
                name="Main",
                number=2,
                expected_sha256=net["network_sha256"],
                **definition,
            )
            status = await call("get_gr7_network", name="Main", number=2)
            self.assertTrue(status["redraw_editable"])
            self.assertEqual(status["redraw"], definition)
            await call(
                "set_gr7_parallel",
                name="Main",
                number=2,
                expected_sha256=net["network_sha256"],
                fail=True,
                **definition,
            )
            await call("discard_changes")
            empty = await call("inspect_new_gr7_project", spec={})
            copy = await call(
                "create_gr7_project", name="Orig", spec={}, plan_sha256=empty["plan_sha256"]
            )
            await call("open_project", path=copy["path"])
            check = await call("inspect_gr7_batch", edits=EDITS)
            self.assertFalse(check["staged"])
            await call(
                "edit_gr7_batch",
                edits=EDITS,
                expected_sha256=copy["sha256"],
                batch_sha256="0" * 64,
                fail=True,
            )
            await call(
                "edit_gr7_batch",
                edits=EDITS,
                expected_sha256=copy["sha256"],
                batch_sha256=check["batch_sha256"],
            )
            await call("edit_gr7_batch", edits=EDITS, expected_sha256=copy["sha256"], fail=True)
            current = await call("get_gr7_program", include_spec=True)
            self.assertEqual(current["spec"], result["spec"])
            actual = await call(
                "trace_gr7_program",
                bit_values={"R0": True, "R1": False, "R2": False, "R3": False},
                scans=[{"X0": False}, {"X0": True}],
            )
            self.assertEqual(actual["items"], trace["items"])
            loaded = await call("simulate_gr7_controller", action="load", bit_values=args["bit_values"])
            paused = await call(
                "simulate_gr7_controller",
                action="run",
                scans=args["scans"],
                stop_when={"X0": True},
                state_sha256=loaded["state_sha256"],
            )
            self.assertTrue(paused["breakpoint_hit"])
            self.assertEqual(paused["final_bits"], actual["final_bits"])
            await call(
                "simulate_gr7_controller", action="reset", state_sha256=loaded["state_sha256"], fail=True
            )
            self.assertEqual(
                (await call("simulate_gr7_controller", action="readback"))["spec"], current["spec"]
            )
            preview = await call("preview_changes")
            saved = await call("save_project", name="Saved", diff_sha256=preview["diff_sha256"])
            self.assertTrue((await call("verify_saved_project", path=saved["path"]))["same_program"])

    async def test_iec_and_container_diagnostics_over_stdio(self):
        from tests.test_asc_iec import GLOBALS, TYPES

        (self.root / "IEC.asc").write_text(GLOBALS + TYPES, encoding="utf-8-sig")
        (self.root / "Mixed.pro").write_bytes((ROOT / "demo/Mixed.pro").read_bytes())
        async with self.client(True) as call:
            info = await call("open_project", path="IEC.asc")
            self.assertFalse(info["editable"])
            self.assertEqual((await call("get_variables", name="GVL"))["total"], 2)
            mode = await call("get_dut_structure", name="RunState")
            self.assertEqual(mode["items"][2]["value"], 7)
            text = await call(
                "inspect_project_structure", path="Mixed.pro", view="container_strings", name="program_1"
            )
            self.assertEqual(text["items"][0]["value"], "Program_1")
            self.assertEqual((await call("get_project_status"))["sha256"], info["sha256"])
            self.assertFalse(self.out.exists())

    async def test_fresh_over_stdio(self):
        spec = dict(model="T", definitions=[dict(name="FirstCycle", kind="PRG", code="(* example *)")])
        async with self.client(True) as call:
            plan = await call("inspect_new_pro7_project", spec=spec)
            self.assertFalse(self.out.exists())
        async with self.client() as call:
            args = dict(name="全新工程", plan_sha256=plan["plan_sha256"])
            await call("create_pro7_project", spec={}, fail=True, **args)
            result = await call("create_pro7_project", spec=spec, **args)
            self.assertEqual(result["tasks"], {"Programs": ["FirstCycle"]})
            self.assertFalse(result["compiled_by_mcp"])
            self.assertTrue((await call("verify_saved_project", path=result["path"]))["same_binary"])
            await call("open_project", path=result["path"])
            self.assertFalse((await call("inspect_pro7_build"))["compiled_by_mcp"])
            await call("create_pro7_project", spec=spec, fail=True, **args)

    async def test_native_additions_over_stdio(self):
        data = (ROOT / "demo" / "Mixed.pro").read_bytes()
        (self.root / "demo.pro").write_bytes(data)
        items = dict(
            programs=[dict(name="DemoStep", code="G_Demo := 7;", externals=["G_Demo"])],
            external_variables={"Program_1": ["G_Demo"]},
            bindings=[dict(task="Programs", program="DemoStep")],
            variables_csv="name,type,initial,address,comment,scope\nG_Demo,INT,0,,测试,VAR_GLOBAL\n",
        )
        async with self.client(True) as call:
            await call("open_project", path="demo.pro")
            plan = await call("inspect_pro7_additions", **items)
            self.assertFalse(plan["unbound_new_programs"])
            self.assertEqual(plan["updated_programs"][0]["externals"], ["G_Demo"])
            self.assertFalse(self.out.exists())
        async with self.client() as call:
            await call("open_project", path="demo.pro")
            saved = await call(
                "save_pro7_additions", name="新增", plan_sha256=plan["plan_sha256"], **items
            )
            self.assertEqual(saved["sha256"], plan["sha256"])
            self.assertEqual((await call("export_variable_csv", name="GVL"))["count"], 0)
            await call("open_project", path=saved["path"])
            self.assertIn(
                "G_Demo,INT,0,,测试,VAR_GLOBAL",
                (await call("export_variable_csv", name="GVL"))["csv_text"],
            )
            self.assertEqual((self.root / "demo.pro").read_bytes(), data)

    async def test_native_csv_files_over_stdio(self):
        source = self.root / "Test.pro"
        source.write_bytes((ROOT / "demo" / "Mixed.pro").read_bytes())
        data = 'VAR_GLOBAL;Check21;%MW5.101;DT101;INT;7;"导入,测试"\r\n'
        csv = self.root / "测试.csv"
        csv.write_bytes(data.encode("utf-16"))
        args = dict(owner="GVL", csv_path=csv.name, add_missing=True)
        async with self.client(True) as call:
            await call("open_project", path=source.name)
            await call("open_project", path=csv.name, fail=True)
            plan = await call("inspect_pro7_variables", **args)
            await call("inspect_pro7_additions", csv_path=csv.name)
            await call("inspect_pro7_variables", variables_csv=data, fail=True, **args)
            await call("inspect_pro7_additions", csv_path=source.name, fail=True)
            outside = self.root.parent / "outside.csv"
            outside.write_bytes(csv.read_bytes())
            await call("inspect_pro7_additions", csv_path=str(outside), fail=True)
        async with self.client() as call:
            await call("open_project", path=source.name)
            save = dict(name="Imported", plan_sha256=plan["plan_sha256"], **args)
            csv.write_bytes(data.encode("utf-8"))
            await call("save_pro7_variables", fail=True, **save)
            csv.write_bytes(data.encode("utf-16"))
            copy = await call("save_pro7_variables", **save)
            await call("open_project", path=copy["path"])
            preview = await call("export_variable_csv", name="GVL", dialect="pro7")
            opts = dict(name="Exported", owner="GVL", csv_sha256=preview["csv_sha256"])
            await call("save_variable_csv", fail=True, **opts)
            written = await call("save_variable_csv", dialect="pro7", **opts)
            self.assertEqual(Path(written["path"]).read_bytes(), b"\xff\xfe" + data.encode("utf-16le"))
            await call("save_variable_csv", fail=True, dialect="pro7", **opts)
            await call("open_project", path=source.name)
            plan = await call("inspect_pro7_additions", csv_path=written["path"])
            other = await call(
                "save_pro7_additions",
                name="Again",
                plan_sha256=plan["plan_sha256"],
                csv_path=written["path"],
            )
            self.assertEqual(other["sha256"], copy["sha256"])

    async def test_copy_and_rename_over_stdio(self):
        from tests.test_native_edit import DEMO, Project, sample

        p = Project((DEMO / "Mixed.pro").read_bytes())
        (self.root / "from.pro").write_bytes(sample(p).binary)
        (self.root / "to.pro").write_bytes(p.binary)
        request = dict(source_path="from.pro", names=["DemoMain"], task="Programs")
        async with self.client(True) as call:
            await call("open_project", path="to.pro")
            plan = await call("inspect_pro7_copy", **request)
            self.assertTrue(plan["can_save"])
            self.assertFalse(self.out.exists())
        async with self.client() as call:
            await call("open_project", path="to.pro")
            saved = await call("save_pro7_copy", name="copy", plan_sha256=plan["plan_sha256"], **request)
            await call("open_project", path=saved["path"])
            args = dict(owner="GVL", changes=[dict(name="G_Demo", new_name="OutNumber")])
            diff = await call("inspect_pro7_variables", **args)
            self.assertEqual(diff["changed_sources"], ["DemoMain"])
            result = await call(
                "save_pro7_variables", name="renamed", plan_sha256=diff["plan_sha256"], **args
            )
            self.assertEqual(
                Project(Path(result["path"]).read_bytes()).find("GVL")["variables"][0]["name"],
                "OutNumber",
            )
            items = [dict(op="rename_object", name="DemoMain", new_name="MainRenamed")]
            preview = await call("inspect_pro7_refactor", changes=items)
            await call("save_pro7_refactor", changes=items, name="wrong", plan_sha256="bad", fail=True)
            self.assertFalse((self.out / "wrong").exists())
            saved = await call(
                "save_pro7_refactor", changes=items, name="edited", plan_sha256=preview["plan_sha256"]
            )
            self.assertIn("MainRenamed", Project(Path(saved["path"]).read_bytes()).tasks["Programs"])
            self.assertEqual((self.root / "to.pro").read_bytes(), p.binary)

    async def test_graph_and_no_template_over_stdio(self):
        from fpwin_mcp.model_change import T
        from tests.test_sfc_edit import project

        data = project().binary
        (self.root / "chart.pro").write_bytes(data)
        (self.root / "et.pro").write_bytes((ROOT / "demo/Mixed.pro").read_bytes())
        args = dict(
            chart="Program_1", changes=[dict(op="insert_pair", id=6, name="CheckGo", condition="TRUE")]
        )
        async with self.client(True) as call:
            await call("open_project", path="chart.pro")
            plan = await call("inspect_pro7_sfc", **args)
            self.assertEqual(plan["linked_transitions"], 3)
            await call("open_project", path="et.pro")
            model = await call("inspect_plc_migration")
            self.assertEqual(model["to_plc"], T)
            self.assertFalse(self.out.exists())
        async with self.client() as call:
            await call("open_project", path="chart.pro")
            out = await call("save_pro7_sfc", name="ChartEdit", plan_sha256=plan["plan_sha256"], **args)
            result = await call("get_sfc_chart", name="Program_1", path=out["path"])
            self.assertEqual(result["linked_transitions"], 3)
            self.assertEqual((self.root / "chart.pro").read_bytes(), data)
            await call("open_project", path="et.pro")
            out = await call(
                "save_plc_migration", name="ModelT", target_model=T, plan_sha256=model["plan_sha256"]
            )
            loaded = await call("open_project", path=out["path"])
            self.assertEqual(loaded["plc"], T)

    async def test_structural_queries(self):
        from tests.test_structure import DUTS, fixture, sc_fixture

        (self.root / "legacy.pro").write_bytes(fixture())
        (self.root / "sc75.pro").write_bytes(sc_fixture())
        (self.root / "types.asc").write_bytes(asc(DUTS))
        async with self.client(True) as call:
            await call("open_project", path="types.asc")
            result = await call("get_dut_structure", name="Branch")
            self.assertEqual(result["total"], 4)
            result = await call("inspect_project_structure", path="legacy.pro")
            self.assertEqual(result["charts"][0]["name"], "Chart")
            r = await call("get_sfc_chart", path="legacy.pro", name="Chart", transitions_only=True)
            self.assertTrue(r["items"][0]["linked"])
            result = await call("inspect_project_structure", path="sc75.pro")
            self.assertEqual(result["version_source"], "SC!VERS")
            self.assertIsNone(result["plc"])
            self.assertTrue(result["inspection_only"])
            self.assertEqual(result["version"], "7.5.1.0")
            r = await call("get_sfc_chart", path="sc75.pro", name="Chart", transitions_only=True)
            self.assertTrue(r["items"][0]["linked"])
            await call("open_project", path="sc75.pro", fail=True)
            self.assertEqual((await call("get_project_status"))["format"], "asc")
            await call("get_sfc_chart", path="../outside.pro", name="Chart", fail=True)

    async def test_mixed_network_roundtrip_and_legacy_copy(self):
        from tests.test_pro775 import sample

        original = sample()
        path = self.root / "mixed.pro"
        path.write_bytes(original)
        async with self.client(True) as call:
            await call("open_project", path="mixed.pro")
            self.assertTrue((await call("inspect_pro7_downgrade"))["can_save"])
            self.assertFalse((await call("get_ladder_network", name="Main", number=2))["editable"])
        async with self.client() as call:
            opened = await call("open_project", path="mixed.pro")
            self.assertEqual(opened["version"], "7.7.5.0")
            items = (await call("list_ladder_networks", name="Main"))["items"]
            self.assertEqual([i["network_type"] for i in items], ["LD", "ST"])
            old = await call("get_ladder_network", name="Main", number=2)
            self.assertIn("DT100 := 1234;", old["st_code"])
            hit = (await call("search_code", query="DT101"))["items"][0]
            self.assertEqual((hit["network"], hit["network_type"], hit["st_line"]), (2, "ST", 2))
            await call(
                "set_st_network",
                name="Main",
                number=2,
                code="DT100 := 42;",
                expected_sha256=old["sha256"],
            )
            body = await call("get_pou_code", name="Main")
            await call(
                "insert_st_network",
                name="Main",
                after_network=2,
                code="DT200 := DT100;",
                expected_sha256=body["sha256"],
            )
            await call("inspect_pro7_downgrade", fail=True)
            diff = await call("preview_changes")
            await call("save_project", name="edited", diff_sha256=diff["diff_sha256"])
            plan = await call("inspect_pro7_downgrade")
            self.assertEqual(plan["conversions"][0]["networks"], [2, 3])
            self.assertIn("E_MOVE!", plan["diff"])
            self.assertEqual(
                (await call("inspect_pro7_downgrade", limit=100))["plan_sha256"], plan["plan_sha256"]
            )
            copy = await call("save_pro7_downgrade", name="legacy", plan_sha256=plan["plan_sha256"])
            self.assertFalse(copy["verified_in_target_ide"])
            self.assertNotIn(
                "DT100", Path(copy["path"]).with_name("review.json").read_text(encoding="utf-8")
            )
            self.assertTrue((await call("verify_saved_project", path=copy["path"]))["same_objects"])
            self.assertEqual((await call("get_project_status"))["version"], "7.7.5.0")
            reopened = await call("open_project", path=copy["path"])
            self.assertEqual(reopened["version"], "7.7.4.0")
            self.assertEqual((await call("get_pou_code", name="Main"))["code"].count("E_MOVE!"), 2)
        self.assertEqual(path.read_bytes(), original)

    async def test_preflight_before_library_install(self):
        project = self.root / "设备" / "主机.pro"
        lib = project.parent / "lib" / "示例.sul"
        lib.parent.mkdir(parents=True)
        lib.write_bytes(b"opaque")
        project.write_bytes(native(r".\lib\示例.sul"))
        args = dict(name="external", path="lib/示例.sul")
        async with self.client(True) as call:
            await call("open_project", path="main.asc")
            await call("check_sul_install", **args, fail=True)
            result = await call("check_sul_install", project_path=str(project), **args)
            self.assertEqual(result["action"], "skip")
            self.assertFalse(result["should_install"])
            self.assertEqual((await call("get_project_status"))["format"], "asc")
            opened = await call("open_project", path=str(project))
            direct = await call("check_sul_install", name="EXTERNAL", path=str(lib))
            self.assertEqual(direct["matches"], opened["user_libraries"])
            self.assertEqual(direct["action"], "skip")
            conflict = await call("check_sul_install", name="external", path="lib/other.sul")
            self.assertEqual(conflict["reason"], "name_conflict")
            self.assertFalse(conflict["should_install"])
            self.assertIn("C5042", conflict["message"])
            project.write_bytes(native())
            await call("check_sul_install", **args, fail=True)
            updated = await call("check_sul_install", project_path=str(project), **args)
            self.assertTrue(updated["should_install"])
            self.assertEqual(updated["action"], "install")
        self.assertFalse(self.out.exists())

    async def test_manual_unavailable(self):
        self.cli += ["--manual-index", str(self.root / "missing.sqlite3")]
        async with self.client(True) as call:
            self.assertIsInstance((await call("get_sul_status"))["available"], bool)
            await call("get_sul_object", name="GVL", fail=True)
            self.assertFalse((await call("get_manual_status"))["ready"])
            await call("search_manual", query="GR7", fail=True)
            await call("open_project", path="doc.fpx", fail=True)
            await call("open_project", path="main.asc")
            self.assertEqual((await call("list_projects"))["total"], 3)
        self.assertFalse((self.root / "missing.sqlite3").exists())

    async def test_native_sul_stdio(self):
        async with self.client() as call:
            status = await call("get_sul_status")
            self.assertTrue(status["available"])
            self.assertEqual(status["backend"], "portable")
            self.assertFalse(status["vendor_dll"])
            self.assertFalse(status["compiler_required"])
            await call("open_project", path="main.asc")
            await call("get_sul_object", name="FB_Count", fail=True)
            created = await call("create_sul_library", objects=[DUT])
            staged = await call(
                "edit_sul_object",
                operation="add",
                name="F_McpAdd",
                definition=FUN,
                expected_sha256=created["staged_sha256"],
            )
            await call(
                "edit_sul_object",
                operation="remove",
                name="F_McpAdd",
                expected_sha256=created["staged_sha256"],
                fail=True,
            )
            first = await call("get_sul_object", name="F_McpAdd", limit=100)
            self.assertEqual(first["staged_sha256"], staged["staged_sha256"])
            rest = await call("get_sul_object", name="F_McpAdd", offset=first["next_offset"])
            definition = first["definition"] + rest["definition"]
            self.assertEqual(definition.strip(), FUN.replace("\n", "\r\n"))
            await call(
                "edit_sul_object",
                operation="replace",
                name="F_McpAdd",
                definition=definition.replace("+ 1", "+ 2"),
                expected_sha256=first["staged_sha256"],
            )
            preview = await call("preview_changes")
            saved = await call("save_project", name="sulTest", diff_sha256=preview["diff_sha256"])
            self.assertTrue(
                (await call("verify_saved_project", path=saved["path"]))["same_library_content"]
            )
            await call("compile_project", expected_sha256=saved["sha256"], fail=True)
            (self.root / "check.sul").write_bytes(Path(saved["path"]).read_bytes())
        async with self.client(True) as call:
            opened = await call("open_project", path="check.sul")
            self.assertEqual(opened["counts"], dict(DUT=1, FUN=1, GVL=1))
            self.assertFalse((await call("get_sul_object", name="GVL"))["definition_editable"])
            self.assertIn("+ 2", (await call("get_pou_code", name="F_McpAdd"))["code"])
            self.assertEqual(
                (await call("get_variables", name="ST_McpState"))["items"][0]["comment"], "计数值"
            )

    async def test_gr_ladder_and_no_implicit_ide_launch(self):
        (self.root / "import.pro").write_bytes(native(hardware={"gr_body": GR_BODY}))
        async with self.client() as call:
            opened = await call("open_project", path="import.pro")
            await call("import_gr7_project", expected_sha256=opened["sha256"], fail=True)
            await call("compile_project", expected_sha256="obsolete", fail=True)
            await call("get_pro7_status", job_id="unknown", fail=True)
            summary = await call("get_gr7_program")
            self.assertEqual(summary["networks_by_role"], {"program": 1})
            self.assertEqual(summary["programs"][0]["tasks"], ["Programs"])
            self.assertEqual(summary["address_comments"], 2)
            net = await call("get_gr7_network", name="Main", number=1, include_wires=False, limit=2)
            self.assertEqual((net["total"], net["next_offset"]), (6, 2))
            self.assertEqual(net["items"][1]["comments"], ["样本传感器"])
            refs = await call("search_gr7_devices", query="传感器", usage="contact")
            self.assertEqual(refs["items"][0]["reference"]["network"], 1)
            raw = await call("get_ladder_network", name="Main", number=1)
            await call(
                "set_ladder_network",
                name="Main",
                number=1,
                code=raw["code"],
                expected_sha256=raw["sha256"],
                fail=True,
            )
            await call("get_gr7_network", name="Next", number=1, fail=True)
            await call("search_gr7_devices", usage="execute", fail=True)
            self.assertFalse((await call("get_project_status"))["dirty"])

    async def test_compile_log_has_no_implicit_build(self):
        (self.root / "app.pro").write_bytes(native(hardware={}))
        (self.root / "FPWIN_Pro7_编译记录.txt").write_text(
            "<项目>\n<Main: 本体>\n<ROM_Download 程序代码 (1234 步)>\n0 错误\n0 警告\n", encoding="utf-8"
        )
        async with self.client(True) as call:
            await call("open_project", path="app.pro")
            info = await call("get_compile_report")
            self.assertEqual(info["steps"], 1234)
            self.assertEqual(info["matched_bodies"], 1)
            self.assertFalse(info["compiled_by_mcp"])
            self.assertFalse(info["project_match_proven"])
            self.assertFalse((await call("validate_project"))["compiled"])
            await call("get_compile_report", filename="../outside.txt", fail=True)
            await call("get_compile_report", filename="main.asc", fail=True)
            await call("open_project", path="main.asc")
            await call("get_compile_report", fail=True)

    @unittest.skipUnless(fpx_codec.status()["available"], "未安装已验证的松下文件组件")
    async def test_gr7_native_stdio(self):
        src = self.root / "blank.fpx"
        raw = plain_fpx()
        src.write_bytes(raw[:448] + fpx_codec.transform(raw[448:], encode=True))
        loc = dict(name="#1", number=1)
        async with self.client() as call:
            await call("open_project", path=src.name)
            doc = await call("get_gr7_program")
            self.assertTrue(doc["editable"])
            a = await call(
                "set_gr7_rung", **loc, contacts=["R1", "/R2"], coil="R3", expected_sha256=doc["sha256"]
            )
            b = await call(
                "set_gr7_device", **loc, row=1, column=10, address="R4", expected_sha256=a["sha256"]
            )
            await call("set_gr7_io_comment", address="R4", comment="测试", expected_sha256=b["sha256"])
            diff = await call("preview_changes")
            result = await call("save_project", name="test", diff_sha256=diff["diff_sha256"])
            self.assertTrue((await call("verify_saved_project", path=result["path"]))["same_program"])
        self.cli += ["--root", str(self.out)]
        async with self.client(True) as call:
            await call("open_project", path=result["path"])
            steps = await call("get_gr7_steps", **loc, offset=1, limit=1)
            self.assertEqual(steps["next_offset"], 2)
            self.assertEqual(steps["items"][0]["word"], "4902")
            self.assertEqual(steps["items"][0]["cells"][0]["mode"], "normally_closed")
            net = await call("get_gr7_network", **loc, include_wires=False)
            self.assertFalse(any(r["editable"] for r in net["items"]))
            self.assertEqual(net["series"]["coil"], "R4")
            self.assertEqual(net["items"][-1]["comments"][0], "测试")

    async def test_gr7_portable_tools(self):
        from fpwin_mcp.gr7 import Gr7File
        from tests.test_gr7_native import OUTPUTS, STAGES, move, synthetic

        path = self.root / "synthetic.fpx"
        params = self.root.parent / "private.fpxparam"
        codec = synthetic(path, params)
        binary, doc = Gr7File(path.read_bytes(), codec).native().edit_network("#1", 1, *move())
        (self.root / "move.fpx").write_bytes(binary)
        self.cli += ["--fpx-profile", str(params)]
        async with self.client() as call:
            compiled = await call(
                "inspect_gr7_program_body",
                networks=[dict(stages=STAGES, outputs=OUTPUTS), {}],
                include_bytes=True,
            )
            decoded = await call("inspect_gr7_program_body", body=compiled["body"], limit=1)
            self.assertEqual(decoded["next_offset"], 1)
            self.assertTrue(decoded["reassembled"])
            ins = await call(
                "inspect_gr7_program_body",
                body=compiled["body"],
                number=1,
                view="instructions",
                include_flow=True,
            )
            self.assertTrue(ins["instructions_reassembled"])
            self.assertTrue(ins["flow"]["outputs"])
            self.assertFalse(any(op["editable_operands"] for op in ins["items"]))
            status = await call("get_gr7_native_status")
            self.assertFalse(status["vendor_dll"])
            info = await call("open_project", path=path.name)
            a = await call(
                "set_gr7_parallel",
                name="#1",
                number=1,
                stages=STAGES,
                outputs=OUTPUTS,
                expected_sha256=info["sha256"],
            )
            b = await call(
                "copy_gr7_network", name="#1", source_number=1, number=2, expected_sha256=a["sha256"]
            )
            pb = await call("inspect_gr7_program_body", name="#1")
            self.assertEqual(pb["items"][0]["sha256"], decoded["items"][0]["sha256"])
            view = await call("get_gr7_instructions", name="#1", number=2, offset=1, limit=2)
            self.assertEqual(view["items"][0]["step"], 22)
            self.assertTrue(view["reassembled"])
            self.assertEqual(view["project_sha256"], b["sha256"])
            self.assertEqual(view["next_offset"], 3)
            added = await call(
                "splice_gr7_networks",
                name="#1",
                number=2,
                remove_count=0,
                networks=[dict(contacts=["R0"], coil="R1"), {}],
                expected_sha256=b["sha256"],
            )
            self.assertEqual(added["change"]["networks_after"], 4)
            moved = await call("get_gr7_instructions", name="#1", number=4, limit=1)
            self.assertEqual(moved["items"][0]["step"], 23)
            await call("discard_changes")
            info = await call("open_project", path="move.fpx")
            item = (await call("get_gr7_instructions", name="#1", number=1))["items"][0]
            self.assertEqual(item["editable_operands"], [1, 2])
            await call(
                "set_gr7_operand",
                name="#1",
                number=1,
                offset=0,
                index=1,
                operand="K5",
                expected_sha256=info["sha256"],
            )
            result = await call(
                "save_project", name="copy9", diff_sha256=(await call("preview_changes"))["diff_sha256"]
            )
            self.assertTrue((await call("verify_saved_project", path=result["path"]))["same_program"])
        async with self.client(True) as call:
            await call("open_project", path="move.fpx")
            item = (await call("get_gr7_instructions", name="#1", number=1))["items"][0]
            self.assertEqual(item["editable_operands"], [])

    async def test_gr7_inspection_and_copies(self):
        a = self.root / "工位.FPX"
        a.write_bytes(gr7())
        (self.root / "other.fpx").write_bytes(gr7("006400a5", body=b"b" * 64))
        async with self.client(True) as call:
            self.assertIn(str(a), (await call("list_projects"))["paths"])
            await call("open_project", path="main.asc")
            info = await call("inspect_gr7_project", path=a.name)
            self.assertFalse(info["program_decoded"])
            self.assertEqual((await call("get_project_status"))["format"], "asc")
            await call("inspect_gr7_project", path="main.asc", fail=True)
            current = await call("open_project", path=a.name)
            self.assertEqual(current["sample_plc_hint"], "FP0R C32CTT23")
            self.assertFalse(current["editable"])
            self.assertIsInstance((await call("get_gr7_native_status"))["available"], bool)
            await call("get_gr7_program", fail=True)
            self.assertFalse((await call("get_project_status"))["program_decoded"])
            for tool in ("list_objects", "validate_project", "get_plc_configuration", "get_call_graph"):
                await call(tool, fail=True)
            result = await call("compare_project", other_path="other.fpx")
            self.assertFalse(result["same_payload"])
            self.assertIsNone(result["same_program"])
            await call("compare_project", other_path="main.asc", fail=True)
            await call("close_project")
        async with self.client() as call:
            await call("open_project", path=a.name)
            await call("save_project", name="bad", diff_sha256=current["sha256"], fail=True)
            c = await call("create_review_copy", name="工位", expected_sha256=current["sha256"])
            self.assertEqual(Path(c["path"]).read_bytes(), gr7())
            self.assertTrue((await call("verify_saved_project", path=c["path"]))["same_binary"])
            self.assertEqual((await call("get_project_status"))["project"], str(a))
            await call("create_review_copy", name="工位", expected_sha256=current["sha256"], fail=True)
            await call("open_project", path="main.asc")
            await call("compare_libraries", other_paths=[a.name], fail=True)

    async def test_pmx_stdio(self):
        src = self.root / "app.pro"
        src.write_bytes(
            native(
                hardware={
                    "pmx": positioning(),
                    "pmx_room": 140,
                    "source": "F385_Positioning_WriteData(1, foo, 2, 2, 16);\r\n",
                }
            )
        )
        async with self.client(True) as call:
            await call("open_project", path=src.name)
            pmx = await call("get_pmx_configuration")
            self.assertFalse(any(ch["editable"] for ch in pmx["channels"]))
            self.assertFalse((await call("get_pmx_table", channel=1))["editable"])
            await call("open_project", path="main.asc")
            await call("get_pmx_configuration", fail=True)
            self.assertEqual((await call("get_pmx_runtime_writes"))["total"], 0)
        async with self.client() as call:
            await call("open_project", path=src.name)
            cfg = await call("get_pmx_configuration", channel=1)
            self.assertEqual(cfg["channels"][0]["settings"]["jog_speed"], 1001)
            self.assertEqual(cfg["schema"]["jog_speed"]["maximum"], 100000)
            self.assertEqual((await call("get_pmx_runtime_writes"))["areas"], {"AXIS_SETTING": 1})
            table = await call("get_pmx_table", channel=5)
            self.assertEqual(len(table["tables"]), 20)
            self.assertEqual(table["tables"][19]["word_offset"], 190)
            token = cfg["config_sha256"]
            for bad in [True, "42", 1.5, 0, 100001]:
                await call(
                    "set_pmx_axis",
                    channel=1,
                    changes={"jog_speed": bad},
                    expected_sha256=token,
                    fail=True,
                )
            await call(
                "set_pmx_axis", channel=1, changes={"movement": 42}, expected_sha256=token, fail=True
            )
            await call("get_pmx_table", channel=0, table=21, fail=True)
            await call("get_pmx_configuration", channel=-1, fail=True)
            a = await call(
                "set_pmx_axis", channel=1, changes={"jog_speed": 72000}, expected_sha256=token
            )
            self.assertEqual(a["pmx_runtime"]["total"], 1)
            self.assertEqual(a["settings"]["jog_speed"], 72000)
            b = await call(
                "set_pmx_table",
                channel=5,
                table=20,
                changes={"movement": -93200},
                expected_sha256=a["config_sha256"],
            )
            self.assertEqual(b["settings"]["movement"], -93200)
            delta = await call("compare_plc_configuration")
            self.assertEqual(delta["total"], 2)
            prev = await call("preview_changes")
            result = await call("save_project", name="review", diff_sha256=prev["diff_sha256"])
            self.assertEqual(result["pmx_runtime"]["total"], 1)
            self.assertFalse(result["compiled_by_mcp"])
            self.assertEqual(
                (await call("verify_saved_project", path=result["path"]))["changed_pmx_fields"], []
            )

    async def test_channel_and_ethernet_stdio(self):
        (self.root / "app.pro").write_bytes((ROOT / "demo" / "Mixed.pro").read_bytes())
        async with self.client() as call:
            await call("open_project", path="app.pro")
            changes = {"0": True}
            plan = await call("inspect_pmx_channels", changes=changes)
            await call("save_pmx_channels", name="axis", changes=changes, plan_sha256="bad", fail=True)
            saved = await call(
                "save_pmx_channels", name="axis", changes=changes, plan_sha256=plan["plan_sha256"]
            )
            await call("open_project", path=saved["path"])
            settings = await call("get_pmx_configuration", channel=0)
            self.assertTrue(settings["channels"][0]["enabled"])
            self.assertEqual(settings["pulse_system_fields"][1]["value"], "#1")
            network = await call("get_plc_ethernet")
            current = network["config_sha256"]
            await call(
                "set_plc_ethernet", changes={"sync_daily": "#1"}, expected_sha256=current, fail=True
            )
            updated = await call(
                "set_plc_ethernet",
                changes={
                    "address": "192.168.1.19",
                    "sync_daily": "#1",
                    "daily_time": "12:00",
                    "sntp_server": "192.168.1.11",
                },
                expected_sha256=current,
            )
            self.assertEqual(updated["settings"]["address"]["value"], "192.168.1.19")
            result = await call(
                "set_plc_ethernet",
                group="user1",
                changes={"destination_port": "12345"},
                expected_sha256=updated["config_sha256"],
            )
            self.assertEqual(result["settings"]["destination_port"]["value"], "12345")
            both = await call(
                "set_plc_ethernet",
                group="multi",
                changes={"network": {"address": "192.168.1.20"}, "user1": {"destination_port": "12346"}},
                expected_sha256=result["config_sha256"],
            )
            self.assertEqual(both["settings"]["address"]["value"], "192.168.1.20")
            user = await call("get_plc_ethernet", group="user1")
            self.assertEqual(user["settings"]["destination_port"]["value"], "12346")

    async def test_serial_ports_stdio(self):
        (self.root / "app.pro").write_bytes(native(hardware={"full_serial": True}))
        async with self.client(True) as call:
            await call("open_project", path="app.pro")
            ports = (await call("get_plc_serial_ports"))["ports"]
            self.assertFalse(ports["COM2"]["protocol"]["editable"])
            self.assertEqual(ports["COM2"]["protocol"]["value"], "Modbus RTU")
        async with self.client() as call:
            await call("open_project", path="app.pro")
            cfg = await call("get_plc_serial_ports")
            self.assertEqual(cfg["ports"]["COM1"]["baud_rate"]["value"], 115200)
            result = await call(
                "set_plc_serial_port",
                port="com1",
                station=12,
                protocol="Modbus RTU",
                baud_rate=9600,
                expected_sha256=cfg["config_sha256"],
            )
            self.assertEqual(result["settings"]["protocol"]["raw"], "#3")
            self.assertEqual(result["settings"]["baud_rate"]["raw"], "#5")
            await call(
                "set_plc_serial_port",
                port="COM0",
                station=4,
                expected_sha256=cfg["config_sha256"],
                fail=True,
            )
            delta = await call("compare_plc_configuration")
            self.assertEqual(delta["counts"], {"changed": 3})
            self.assertEqual(
                next(i for i in delta["items"] if i["key"] == "system:338")["after_decoded"], 9600
            )
            preview = await call("preview_changes")
            self.assertIn("115200 -> 9600", preview["diff"])
            saved = await call("save_project", name="serial", diff_sha256=preview["diff_sha256"])
            self.assertTrue(
                (await call("verify_saved_project", path=saved["path"]))["same_configuration"]
            )

    async def test_local_manual_stdio(self):
        path = self.root.parent / "索引.sqlite3"
        make_help(self.root)
        make_gr7(self.root)
        args = ["--manual-index", str(path)]

        def cli(*opts):
            return json.loads(
                check_output(
                    [sys.executable, "-X", "utf8", "-B", "-m", "fpwin_mcp", *args, *opts],
                    cwd=ROOT,
                    encoding="utf-8",
                )
            )

        self.assertTrue(
            cli("--build-index", "--help-dir", str(self.root), "--gr7-dir", str(self.root))["ready"]
        )
        self.assertEqual(cli("--index-status")["languages"]["zh"]["topics"], 4)
        self.cli += args
        (self.root / "unit.pro").write_bytes(native(hardware={"source": "F999_DEMO(n:=1);\r\n"}))
        async with self.client(True) as call:
            self.assertTrue((await call("get_manual_status"))["ready"])
            hit = (await call("search_manual", query=".fpx", product="gr7"))["items"][0]
            self.assertEqual((await call("get_manual_topic", topic_id=hit["topic_id"]))["pdf_page"], 3)
            self.assertEqual((await call("list_plc_types", query="FP-XH"))["total"], 2)
            self.assertEqual(
                (await call("search_manual", query="波特率"))["items"][0]["topic_id"], TOPIC
            )
            self.assertIn(
                "n < 5", (await call("get_manual_topic", topic_id=TOPIC, section="st"))["text"]
            )
            self.assertEqual((await call("get_instruction", name="F999"))["total"], 2)
            var = await call("get_system_variable", name="sys_bIsFirstScan", plc=FP7)
            self.assertEqual(var["items"][0]["support"]["addresses"], ["SR13"])
            await call("open_project", path="unit.pro")
            field = await call("get_system_register", field_id="330")
            self.assertFalse(field["field"]["editable"])
            self.assertEqual(field["field"]["value"], "1")
            self.assertEqual(
                (await call("check_instruction_support", name="F999_DEMO"))["status"], "excluded"
            )
            self.assertEqual((await call("check_plc_compatibility", plc=ET))["counts"], {"available": 1})
            await call("open_project", path="bundle.zip")
            await call("check_plc_compatibility", fail=True)
            self.assertFalse((await call("check_plc_compatibility", plc=FP7))["compiled"])
        async with self.client() as call:
            await call("open_project", path="unit.pro")
            before = await call("get_pou_code", name="Main")
            await call(
                "set_pou_code", name="Main", code="F999_BACKUP();\r\n", expected_sha256=before["sha256"]
            )
            self.assertEqual((await call("check_plc_compatibility"))["counts"], {"available": 1})
            await call("discard_changes")
            self.assertEqual((await call("check_plc_compatibility"))["counts"], {"excluded": 1})

    async def test_read_only(self):
        async with self.client(read_only=True) as call:
            self.assertEqual((await call("list_projects"))["total"], 3)
            self.assertEqual((await call("open_project", path="main.asc"))["mode"], "read-only")
            self.assertFalse((await call("list_objects", kind="FB"))["items"][0]["editable"])
            self.assertFalse((await call("get_pou_code", name="Main"))["editable"])
            self.assertEqual((await call("get_variables", io_only=True))["items"][0]["fp"], "XC")
            self.assertEqual((await call("get_call_graph", name="FB_Count"))["total"], 2)
            self.assertEqual((await call("validate_project"))["counts"], {"error": 1})
            await call("discard_changes", fail=True)
            self.assertIsNone((await call("close_project"))["project"])
        self.assertFalse(self.out.exists())

    async def test_comparison(self):
        async with self.client(True) as call:
            await call("open_project", path="main.asc")
            result = await call("compare_libraries", other_paths=["different.asc"])
            self.assertEqual(result["counts"], {"different": 1})
            self.assertEqual(result["items"][0]["name"], "FB_Count")
            diff = await call("get_object_diff", name="FB_Count", other_path="different.asc")
            self.assertIn("value + 2", diff["diff"])
            self.assertIn("value + 1", diff["diff"])
            delta = await call("compare_project", other_path="different.asc", kind="FB")
            self.assertEqual(delta["differences"][0]["different"], ["source"])

    async def test_configuration_and_template_roundtrip(self):
        (self.root / "broken.pro").write_bytes(b"not a project")
        (self.root / "app.pro").write_bytes(native(hardware={}))
        (self.root / "target.pro").write_bytes(
            native(hardware={"ethernet": True, "source": "a := 5;\r\n"})
        )
        async with self.client(read_only=True) as call:
            await call("open_project", path="app.pro")
            found = await call("find_plc_templates", model="C40ET", limit=1)
            self.assertEqual(found["scanned"], 1)
            self.assertEqual(len(found["failures"]), 1)
            found = await call("find_plc_templates", model="C40ET", offset=found["next_offset"])
            self.assertTrue(found["items"][0]["template_compatible"])
            self.assertTrue(found["items"][0]["path"].endswith("target.pro"))
            self.assertEqual((await call("find_plc_templates", model="C14"))["items"], [])
            await call("find_plc_templates", limit=26, fail=True)
            page = await call("get_system_registers", group="COM1")
            self.assertEqual(page["total"], 3)
            self.assertFalse(any(x["editable"] for x in page["items"]))
            self.assertEqual((await call("get_plc_configuration"))["editable_tasks"], [])
            await call("get_communication_parameters", side="bad", fail=True)
        async with self.client() as call:
            await call("open_project", path="app.pro")
            plan = await call("inspect_plc_migration", target_path="target.pro")
            self.assertTrue(plan["same_task_settings"])
            self.assertTrue(plan["template_plan"]["template_compatible"])
            await call(
                "stage_plc_migration",
                target_path="target.pro",
                expected_sha256=plan["template_plan"]["migration_sha256"],
            )
            cfg = await call("get_plc_configuration")
            self.assertEqual(cfg["model_code"], 0x834)
            host = await call("get_communication_parameters", side="connection", group="serial")
            self.assertEqual(host["total"], 3)
            changed = await call(
                "set_communication_parameters",
                changes={"SerialBaudRate": "19200"},
                expected_sha256=host["config_sha256"],
            )
            changed = await call(
                "set_system_registers", changes={"330": "3"}, expected_sha256=changed["config_sha256"]
            )
            await call(
                "set_task_order",
                task="Programs",
                programs=["Next", "Main"],
                expected_sha256=changed["config_sha256"],
            )
            delta = await call("compare_plc_configuration")
            self.assertEqual(delta["counts"], {"added": 3, "changed": 3})
            preview = await call("preview_changes")
            result = await call("save_project", name="review", diff_sha256=preview["diff_sha256"])
            self.assertTrue(
                (await call("verify_saved_project", path=result["path"]))["same_configuration"]
            )
            self.assertEqual((await call("get_pou_code", name="Main"))["code"], "a := 1;\r\n")

    async def test_edit_save_verify(self):
        async with self.client() as call:
            await call("open_project", path="bundle.zip")
            m = await call("get_pou_code", name="Main")
            await call(
                "set_pou_code", name="Main", code="(* trim *)\n" + m["code"], expected_sha256=m["sha256"]
            )
            await call("close_project", fail=True)
            await call("discard_changes")
            self.assertEqual((await call("get_project_status"))["dirty"], [])
            await call(
                "set_variable_address",
                name="Globals",
                variable="bad",
                new_address="%MW5.14",
                expected_address="NaN.0",
            )
            self.assertEqual((await call("validate_project"))["total"], 0)
            self.assertEqual(
                (await call("list_ladder_networks", name="Ladder"))["items"][0]["title"], "计数测试"
            )
            net = await call("get_ladder_network", name="Ladder", number=1)
            edit = dict(name="Ladder", number=1, expected_sha256=net["sha256"])
            await call("set_ladder_network", code="not a network", fail=True, **edit)
            await call("replace_pou_text", old="计数测试", new="计数复核", **edit)
            self.assertEqual((await call("search_code", query="计数复核"))["total"], 1)
            preview = await call("preview_changes")
            self.assertEqual(set(preview["changed"]), {"Globals", "Ladder"})
            await call("save_project", name="test", diff_sha256="0" * 64, fail=True)
            saved = await call("save_project", name="test", diff_sha256=preview["diff_sha256"])
            self.assertTrue(saved["requires_full_compile"])
            self.assertTrue((await call("verify_saved_project", path=saved["path"]))["same_objects"])
            self.assertEqual((await call("get_project_status"))["project"], saved["path"])
            self.assertTrue(Path(saved["path"]).exists())

    def test_configuration_roundtrip(self):
        def config(fmt):
            return check_output(
                [sys.executable, *self.cli, "--read-only", "--config", fmt], cwd=ROOT, encoding="utf-8"
            )

        toml = tomllib.loads(config("toml"))["mcp_servers"]["fpwin"]
        obj = json.loads(config("json"))["mcpServers"]["fpwin"]
        self.assertEqual(obj, toml)
        self.assertIn(str(self.root), obj["args"])
        self.assertIn("--read-only", obj["args"])

    def test_demo_uses_generated_data(self):
        result = json.loads(
            check_output(
                [sys.executable, "-X", "utf8", "-B", "-m", "fpwin_mcp", "--demo"],
                cwd=ROOT,
                encoding="utf-8",
            )
        )
        self.assertEqual(result["server"], "fpwin")
        self.assertEqual(result["mode"], "read-only")
        self.assertTrue(result["synthetic"])
        self.assertEqual(result["counts"], {"different": 1})
        self.assertEqual(result["changes"], ["-    value := value + 1;", "+    value := value + 2;"])
        self.assertEqual(
            (result["function_block"], result["caller"], result["network"], result["instance"]),
            ("FB_Count", "Main", 1, "counter"),
        )
