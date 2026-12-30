"""Exercise the public offline serial tools over stdio, including mixed SFC projects."""

import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from examples.verify_v018 import SPEC
from fpwin_mcp import __version__

ROOT = Path(__file__).resolve().parents[1]


class FP0RSerialTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def project(self, spec):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        args = [
            "-B",
            "-X",
            "utf8",
            "-m",
            "fpwin_mcp",
            "--root",
            str(root),
            "--output",
            str(root / "out"),
        ]
        config = StdioServerParameters(command=sys.executable, args=args, cwd=ROOT)
        async with stdio_client(config) as io, ClientSession(*io) as session:
            self.assertEqual((await session.initialize()).serverInfo.version, __version__)

            async def call(tool, *, fail=False, **args):
                result = await session.call_tool(tool, args)
                self.assertEqual(result.isError, fail, (tool, result.content[0].text[:250]))
                return result.structuredContent

            plan = await call("inspect_new_pro7_project", spec=spec)
            self.assertTrue(plan["can_save"])
            saved = await call(
                "create_pro7_project", name="Source", spec=spec, plan_sha256=plan["plan_sha256"]
            )
            opened = await call("open_project", path=saved["path"])
            self.assertEqual(opened["sha256"], plan["sha256"])
            yield call, opened

    async def test_tool_group_matches_system_fields_and_rejects_invalid_writes(self):
        spec = SPEC | {"serial": {"TOOL": {"station": 35}, "COM1": {"station": 12}}}
        async with self.project(spec) as (call, opened):
            serial = await call("get_plc_serial_ports")
            self.assertEqual(set(serial["ports"]), {"TOOL", "COM1"})
            self.assertEqual(serial["ports"]["TOOL"]["station"]["value"], 35)
            self.assertEqual(serial["ports"]["COM1"]["station"]["value"], 12)
            group = await call("get_communication_parameters", side="system", group="tool")
            registers = await call("get_system_registers", group="TOOL")
            self.assertEqual(group["items"], registers["items"])
            self.assertEqual({int(r["id"]) for r in group["items"]}, set(range(310, 321)))
            self.assertEqual(
                {r["id"] for r in group["items"] if r["editable"]},
                {"310", "311", "313", "314", "315", "318", "319", "320"},
            )
            self.assertEqual(group["config_sha256"], serial["config_sha256"])
            for invalid in (True, "42", 3.0, 0, 100):
                with self.subTest(station=invalid):
                    await call(
                        "set_plc_serial_port",
                        port="TOOL",
                        station=invalid,
                        expected_sha256=serial["config_sha256"],
                        fail=True,
                    )
            for invalid in (
                dict(baud_rate=230400),
                dict(protocol="PLC_link"),
                dict(data_bits=7.0),
                dict(stop_bits=True),
                dict(parity="mark"),
                dict(protocol="Modbus RTU", data_bits=7),
                dict(buffer_start=20),
                dict(buffer_words=16),
                dict(buffer_start=True, buffer_words=16),
                dict(buffer_start=20, buffer_words=2049),
            ):
                await call(
                    "set_plc_serial_port",
                    port="COM1",
                    expected_sha256=serial["config_sha256"],
                    fail=True,
                    **invalid,
                )
            self.assertEqual(await call("get_project_status"), opened)
            self.assertEqual(await call("get_plc_serial_ports"), serial)
            result = await call(
                "set_plc_serial_port",
                port="TOOL",
                expected_sha256=serial["config_sha256"],
                buffer_start=2048,
                buffer_words=12,
            )
            self.assertEqual(result["receive_buffers"]["TOOL"]["last"], 2059)
            await call(
                "set_system_registers",
                changes={"339": "2059", "340": "24"},
                expected_sha256=result["config_sha256"],
                fail=True,
            )
            await call(
                "set_plc_serial_port",
                port="COM1",
                expected_sha256=result["config_sha256"],
                buffer_start=2060,
                buffer_words=24,
            )
            diff = await call("preview_changes")
            saved = await call("save_project", name="SerialCopy", diff_sha256=diff["diff_sha256"])
            await call("open_project", path=saved["path"])
            buffers = (await call("get_plc_serial_ports"))["receive_buffers"]
            self.assertEqual((buffers["TOOL"]["start"], buffers["COM1"]["last"]), (2048, 2083))

    async def test_xh_baud_rate_requires_a_json_integer(self):
        async with self.project({"model": "ET"}) as (call, opened):
            params = dict(port="COM1", expected_sha256=opened["config_sha256"])
            for invalid in ("9600", 9600.0):
                await call("set_plc_serial_port", baud_rate=invalid, fail=True, **params)
            self.assertEqual(await call("get_project_status"), opened)
            change = await call("set_plc_serial_port", baud_rate=9600, **params)
            self.assertEqual(change["settings"]["baud_rate"]["value"], 9600)

    async def test_serial_format_change_reopen_and_readable_diff(self):
        async with self.project({"model": "FP0H_ET"}) as (call, opened):
            fields = dict(baud_rate=230400, protocol="Modbus RTU", parity="even", stop_bits=2)
            changed = await call(
                "set_plc_serial_port", port="com1", expected_sha256=opened["config_sha256"], **fields
            )
            for field, expected in fields.items():
                self.assertEqual(changed["settings"][field]["value"], expected)
            await call(
                "set_plc_serial_port",
                port="COM1",
                expected_sha256=changed["config_sha256"],
                data_bits=7,
                fail=True,
            )
            delta = await call("compare_plc_configuration")
            self.assertEqual(
                {x["key"]: x["after_decoded"] for x in delta["items"]},
                {
                    "system:331": "Modbus RTU",
                    "system:338": 230400,
                    "system:334": "even",
                    "system:335": 2,
                },
            )
            self.assertTrue(all(x["after_flags"] == 8 for x in delta["items"]))
            preview = await call("preview_changes")
            saved = await call("save_project", name="Serial", diff_sha256=preview["diff_sha256"])
            self.assertTrue(
                (await call("verify_saved_project", path=saved["path"]))["same_configuration"]
            )
            await call("open_project", path=saved["path"])
            ports = (await call("get_plc_serial_ports"))["ports"]
            self.assertEqual(ports["COM1"], changed["settings"])
            self.assertEqual(ports["COM2"]["baud_rate"]["value"], 115200)

    async def test_sfc_station_revert_discard_and_save_as(self):
        async with self.project(SPEC) as (call, opened):
            serial = await call("get_plc_serial_ports")
            chart = await call("get_sfc_chart", name="InspectCycle", limit=500)
            transition = next(n for n in chart["items"] if n["name"] == "IsReady")
            body = dict(view="source", name=f"#{transition['body_id']}")
            original = await call("inspect_project_structure", **body)
            self.assertEqual(chart["linked_transitions"], 7)
            self.assertEqual(chart["resolved_conditions"], 7)

            async def station(port, value, previous, *, fail=False):
                return await call(
                    "set_plc_serial_port",
                    port=port,
                    station=value,
                    expected_sha256=previous["config_sha256"],
                    fail=fail,
                )

            staged = await station("tool", 87, serial)
            self.assertFalse(staged["saved"])
            self.assertEqual(staged["staged"], ["system:310"])
            self.assertEqual(staged["settings"]["station"]["value"], 87)
            await station("COM1", 22, serial, fail=True)
            restored = await station("TOOL", 1, staged)
            self.assertEqual(restored["staged"], [])
            self.assertEqual(await call("get_project_status"), opened)
            self.assertEqual(await call("get_plc_serial_ports"), serial)

            await station("COM1", 42, serial)
            stale = await call("preview_changes")
            self.assertEqual(stale["changed"], ["system:330"])
            self.assertEqual(await call("discard_changes"), opened)
            self.assertEqual(await call("get_plc_serial_ports"), serial)
            self.assertEqual(await call("get_sfc_chart", name="InspectCycle"), chart)

            first = await station("TOOL", 35, serial)
            second = await station("COM1", 21, first)
            delta = await call("compare_plc_configuration")
            self.assertEqual(
                [(r["key"], r["before"], r["after"]) for r in delta["items"]],
                [("system:310", "1", "35"), ("system:330", "12", "21")],
            )
            preview = await call("preview_changes")
            self.assertEqual(preview["changed"], ["system:310", "system:330"])
            self.assertEqual(preview["source_sha256"], opened["sha256"])
            self.assertNotEqual(preview["staged_sha256"], opened["sha256"])
            updated = chart | {"sha256": preview["staged_sha256"]}
            self.assertEqual(await call("get_sfc_chart", name="InspectCycle"), updated)
            await call("save_project", name="Edited", diff_sha256=stale["diff_sha256"], fail=True)
            saved = await call("save_project", name="Edited", diff_sha256=preview["diff_sha256"])
            self.assertFalse(saved["compiled_by_mcp"])
            self.assertEqual(saved["sha256"], preview["staged_sha256"])
            review = await call("verify_saved_project", path=saved["path"])
            for field in ("same_binary", "same_objects", "same_metadata", "same_configuration"):
                self.assertTrue(review[field], field)

            copy = await call("open_project", path=saved["path"])
            self.assertEqual(copy["tasks"], opened["tasks"])
            self.assertEqual(copy["config_sha256"], second["config_sha256"])
            ports = (await call("get_plc_serial_ports"))["ports"]
            self.assertEqual(ports["TOOL"]["station"]["value"], 35)
            self.assertEqual(ports["COM1"]["station"]["value"], 21)
            self.assertEqual(await call("get_sfc_chart", name="InspectCycle"), updated)
            current = await call("inspect_project_structure", **body)
            self.assertEqual(current["source_sha256"], original["source_sha256"])
            self.assertEqual(await call("open_project", path=opened["project"]), opened)
            self.assertEqual(await call("get_plc_serial_ports"), serial)
