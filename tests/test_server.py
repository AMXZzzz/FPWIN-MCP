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

from tests.samples import ST, archive, asc, native

ROOT = Path(__file__).resolve().parents[1]
EDIT = {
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
        (self.root / "app.pro").write_bytes(native(hardware={}))
        (self.root / "target.pro").write_bytes(
            native(hardware={"ethernet": True, "source": "a := 5;\r\n"})
        )
        async with self.client(read_only=True) as call:
            await call("open_project", path="app.pro")
            page = await call("get_system_registers", group="COM1")
            self.assertEqual(page["total"], 3)
            self.assertFalse(any(x["editable"] for x in page["items"]))
            self.assertEqual((await call("get_plc_configuration"))["editable_tasks"], [])
            await call("get_communication_parameters", side="bad", fail=True)
        async with self.client() as call:
            await call("open_project", path="app.pro")
            plan = await call("inspect_plc_migration", target_path="target.pro")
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
