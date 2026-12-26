"""Generate native Pro7 projects from JSON-compatible data via stdio. No input files or PLC."""

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

APPLICATION = {
    "definitions": [
        dict(kind="DUT", name="CounterValue", variables=[dict(name="Position", type="INT")]),
        dict(
            kind="FUN",
            name="NextValue",
            return_type="INT",
            variables=[dict(name="ArgX", type="INT", scope="VAR_INPUT")],
            code="NextValue := ArgX + 1;",
        ),
        dict(
            kind="FB",
            name="CounterFB",
            variables=[
                dict(name="StatePair", type="CounterValue"),
                dict(name="ResultOut", type="INT", scope="VAR_OUTPUT"),
            ],
            code="StatePair.Position := NextValue(StatePair.Position);\nResultOut := StatePair.Position;",
        ),
        dict(
            kind="PRG",
            name="MainCycle",
            externals=["G_Demo"],
            variables=[dict(name="inst", type="CounterFB")],
            code="inst();\nG_Demo := inst.ResultOut;",
        ),
    ],
    "global_variables": [dict(name="G_Demo", type="INT")],
    "serial": {"COM1": {"station": 12}},
}

SEQUENCE = {
    "charts": [
        {
            "name": "Sequence",
            "variables": [
                {"name": k, "type": "BOOL"} for k in ("LeftBranch", "RightBranch", "Done", "AllReady")
            ],
            "steps": [
                {
                    "name": "Idle",
                    "choices": [
                        {"when": "LeftBranch", "name": "LoadLeft", "condition": "Done"},
                        {"when": "RightBranch", "name": "LoadRight", "condition": "Done"},
                    ],
                },
                {"name": "WaitReady", "condition": "AllReady"},
                {
                    "parallel": [{"name": "StepA", "actions": ["SetDone"]}, {"name": "StepB"}],
                    "condition": "Done",
                },
                {"name": "FinishStep", "condition": "AllReady"},
            ],
            "actions": {"SetDone": "Done := TRUE;"},
        }
    ]
}

HARDWARE = dict(
    channels={"0": True, "1": True},
    interpolation={"0+1": True},
    serial={"COM2": {"station": 14}},
    settings={"system:172": "#1", "system:556": "192.168.1.10", "system:572": "sntp.example"},
)


async def run(root: str, output: Path):
    args = ["-I", "-X", "utf8", "-m", "fpwin_mcp", "--root", root, "--output", str(output)]
    config = StdioServerParameters(command=sys.executable, args=args)
    async with stdio_client(config) as io, ClientSession(*io) as session:
        server = (await session.initialize()).serverInfo

        async def call(tool, **kwargs):
            result = await session.call_tool(tool, kwargs)
            if result.isError:
                raise RuntimeError(result.content[0].text)
            return result.structuredContent

        async def save(name, *, spec=None, downgrade=False, **hardware):
            if spec is not None:
                inspect, write, args = "inspect_new_pro7_project", "create_pro7_project", {"spec": spec}
            elif downgrade:
                inspect, write, args = "inspect_pro7_downgrade", "save_pro7_downgrade", {}
            else:
                inspect, write, args = "inspect_pro7_hardware", "save_pro7_hardware", hardware
            plan = await call(inspect, **args)
            if not plan["can_save"] or plan.get("unbound_new_programs"):
                raise RuntimeError(f"Unexpected plan for {name}")
            saved = await call(write, name=name, plan_sha256=plan["plan_sha256"], **args)
            path = saved["path"]
            verified = await call("verify_saved_project", path=path)
            expected = plan["candidate_sha256" if downgrade else "sha256"]
            if saved["sha256"] != expected or not all(
                verified[k]
                for k in (
                    "same_binary",
                    "same_objects",
                    "same_metadata",
                    "same_configuration",
                    "same_libraries",
                )
            ):
                raise RuntimeError(f"Saved project differs from the plan for {name}")
            await call("open_project", path=path)
            build = await call("inspect_pro7_build")
            if build["issue_count"] or build["source_sha256"] != saved["sha256"]:
                raise RuntimeError(f"Check {name}: {build['issues']}")
            return dict(
                path=path,
                sha256=saved["sha256"],
                plc=build["plc"],
                routes=[item["route"] for item in build["targets"]],
            )

        results = {}
        results["Counter"] = await save("Counter", spec=APPLICATION)
        results["Sequence"] = await save("Sequence", spec=SEQUENCE)
        chart = await call("get_sfc_chart", name="Sequence")
        if (chart["linked_transitions"], chart["resolved_conditions"]) != (7, 7):
            raise RuntimeError("Unexpected SFC connections")
        results["Sequence774"] = await save("Sequence774", downgrade=True)
        if await call("get_sfc_chart", name="Sequence") != chart | {
            "sha256": results["Sequence774"]["sha256"]
        }:
            raise RuntimeError("The compatibility copy changed the SFC")
        results["Settings"] = await save("Settings", spec=HARDWARE)
        results["CounterT"] = await save("CounterT", spec=APPLICATION | {"model": "T", "serial": {}})
        results["Migrated"] = await save(
            "Migrated",
            source_path=results["Settings"]["path"],
            groups=["inputs", "motion", "serial", "ethernet", "operation"],
            change_model=True,
        )
        if results["Migrated"]["plc"] != results["Settings"]["plc"]:
            raise RuntimeError("Model migration was not applied")
        return dict(version=server.version, projects=results, verified=True, compiled=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output.resolve()
    with tempfile.TemporaryDirectory() as root:
        result = asyncio.run(run(root, output))
    print(json.dumps(result, ensure_ascii=False, indent=2))
