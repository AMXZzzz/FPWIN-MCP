"""Check three MCP sessions on synthetic files and an in-memory peer. No IDE or PLC."""

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fpwin_mcp import COPY_MODE_TOOLS, __version__
from fpwin_mcp.new_project import plan
from fpwin_mcp.project import Project, check

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def client(module, *args):
    flags = ["-I"] if sys.flags.isolated else []
    params = StdioServerParameters(
        command=sys.executable,
        args=[*flags, "-B", "-X", "utf8", "-m", module, *map(str, args)],
        cwd=ROOT,
    )
    async with stdio_client(params) as io, ClientSession(*io) as session:
        check((await session.initialize()).serverInfo.version == __version__, "version mismatch")
        tools = {tool.name for tool in (await session.list_tools()).tools}

        async def call(tool, **params):
            check(tool in tools, tool)
            result = await session.call_tool(tool, params)
            if result.isError or result.structuredContent is None:
                raise RuntimeError(f"{tool}: {result.content}")
            return result.structuredContent

        yield tools, call


async def exercise(root):
    param = root / "test.fpxparam"
    param.write_bytes(os.urandom(32))
    archive = root / "archive"
    archive.mkdir()
    source = root / "Demo.pro"
    _, original = plan(
        dict(
            definitions=[
                dict(
                    kind="PRG",
                    name="DemoMain",
                    externals=["CountA"],
                    variables=[dict(name="NumberB", type="INT", initial="2")],
                    code="CountA := NumberB;",
                )
            ],
            global_variables=[dict(name="CountA", type="INT", initial="1")],
        )
    )
    source.write_bytes(original.binary)
    (root / "Vars.csv").write_text(
        f"""SECTION;COMMON
PROJECT;{source}
Control FPWIN Pro7;{original.version}
SECTION;GLOBAL_VARS
LIBNAME;Project
VAR_GLOBAL;CountA;%MW5.3245;DT3245;INT;3;"计数"
SECTION;TASK_POOL
SECTION;POU_POOL
POUNAME;DemoMain
VAR;DemoMain.NumberB;%MW5.3246;DT3246;INT;4;"局部"
VAR_EXTERNAL;DemoMain.CountA;%MW5.3245;DT3245;INT;3;"计数"
SECTION;TYPE
SECTION;PLC_CONFIG
""",
        encoding="utf-16",
    )
    paths = []
    async with client(
        "fpwin_mcp", "--root", root, "--output", root / "copies", "--pro7-ide", "--fpx-profile", param
    ) as (tools, call):
        check(len(tools) == COPY_MODE_TOOLS + 5, "IDE tool registration")
        check((await call("get_pro7_windows"))["state"] == "idle", "unexpected IDE session")
        await call("open_project", path=str(source))
        csv_args = dict(owner="*", csv_path="Vars.csv")
        changes = await call("inspect_pro7_variables", **csv_args)
        check(changes["matched"] == 3 and len(changes["changes"]) == 3, "project scope")
        result = await call(
            "save_pro7_variables", name="Checked", plan_sha256=changes["plan_sha256"], **csv_args
        )
        output = Project(Path(result["path"]).read_bytes())
        check(
            output.sha256 == changes["sha256"] and source.read_bytes() == original.binary,
            "copy verification",
        )
        check(
            {v["name"]: v["initial"] for v in output.find("DemoMain")["variables"]}
            == {"NumberB": "4", "CountA": "3"},
            "external synchronization",
        )
        for name, coil in (("BeforeDemo", "R1"), ("AfterDemo", "R2")):
            spec = dict(
                model="FP_XH_T",
                programs=[dict(name="Main", networks=[dict(stages=["X0"], outputs=[dict(coil=coil)])])],
            )
            preview = await call("inspect_new_gr7_project", spec=spec)
            paths.append(
                (
                    await call(
                        "create_gr7_project", spec=spec, name=name, plan_sha256=preview["plan_sha256"]
                    )
                )["path"]
            )
    async with client(
        "fpwin_mcp.gr7_transfer",
        "--root",
        root,
        "--archive",
        archive,
        "--simulate",
        paths[0],
        "--fpx-profile",
        param,
    ) as (_, call):
        for success in (False, True):
            preview = await call("prepare_gr7_transfer", source=paths[1])
            case = dict(
                inputs=dict(bit_values={"X0": True}, scans=[{}, {}]),
                expect=[{"R2": True}, {"R2": success}],
            )
            result = await call(
                "apply_simulated_gr7_transfer",
                plan_id=preview["plan_id"],
                confirmed=True,
                acceptance=[case],
            )
            check(
                result["rolled_back"] is not success and result["simulation_verified"] is success,
                "acceptance",
            )
            image = await call("archive_gr7_upload")
            check(
                image["backup_id"] == preview["staged_id" if success else "backup_id"], "image readback"
            )
    flags = (
        "--simulate --watch --read-dt 10:17 --write-dt 10:16 --read-sd 90010:90014 "
        "--simulate-write-sd 90010:90012 --read-aux SV300 EV300 I0 I1 --simulate-write-aux SV300 EV300 I0 I1 "
        "--contacts X0 Y0 R0 L2F T300 C20 --simulate-write-contacts X0 Y0 R0 L2F T300 C20"
    ).split()
    async with client("fpwin_mcp.mewtocol", *flags) as (sim_tools, call):
        check("preview_mewtocol_relay_restore" not in sim_tools, "live restore should be absent")
        writes = [dict(address=p, type="BOOL", value=True) for p in "X0 Y0 R0 L2F T300 C20".split()]
        writes += [
            dict(address=p, type=k, value=v)
            for p, k, v in [
                ("DT10", "DINT", -100000),
                ("DT12", "REAL", 1.25),
                ("SD90010", "UINT", 65535),
                ("EV300", "UINT", 20),
                ("I0", "INT", -1),
                ("I1", "UINT", 11),
            ]
        ]
        fields = {w["address"]: [w["address"], w["type"]] for w in writes}
        for restore in (False, True):
            preview = await call("preview_mewtocol_memory", writes=writes)
            result = await call("apply_mewtocol_memory", writes=writes, plan_id=preview["plan_id"])
            check(result["verified"], "memory verification")
            sample = await call("monitor_mewtocol_variables", fields=fields)
            actual = sample["samples"][0]["variables"]
            if restore:
                check(not any(actual.values()), "undo")
            else:
                check(actual == {w["address"]: w["value"] for w in writes}, "typed monitor")
                writes = result["undo_writes"]
    return dict(
        version=__version__,
        hardware_access=False,
        ide_started=False,
        ide_mode_tools=len(tools),
        csv_changes=len(changes["changes"]),
        memory_values=len(fields),
        restored=True,
        transfer_rollback=True,
    )


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        print(json.dumps(asyncio.run(exercise(Path(tmp).resolve()))))
