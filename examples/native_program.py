"""Build a named-address copy from the supplied Mixed.pro using an installed MCP. No IDE or PLC."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(output: Path):
    root = Path(__file__).resolve().parents[1] / "demo"
    args = ["-I", "-X", "utf8", "-m", "fpwin_mcp", "--root", str(root), "--output", str(output)]
    config = StdioServerParameters(command=sys.executable, args=args)
    async with stdio_client(config) as io, ClientSession(*io) as session:
        await session.initialize()

        async def call(tool, **args):
            result = await session.call_tool(tool, args)
            if result.isError:
                raise RuntimeError(result.content[0].text)
            return result.structuredContent

        await call("open_project", path="Mixed.pro")
        additions = dict(
            programs=[dict(name="DemoStep", code="G_Demo := 7;\r\n", externals=["G_Demo"])],
            bindings=[dict(task="Programs", program="DemoStep")],
            variables_csv=(
                "name,type,initial,address,comment,scope\r\n"
                "G_Demo,INT,0,,Demo,VAR_GLOBAL\r\n"
                "DemoDT100,INT,,%MW5.100,,VAR_GLOBAL\r\n"
                "DemoDT101,INT,,%MW5.101,,VAR_GLOBAL\r\n"
            ),
            external_variables={"Program_1": ["DemoDT100", "DemoDT101"]},
        )
        plan = await call("inspect_pro7_additions", **additions)
        if plan["unbound_new_programs"] or len(plan["global_variables"]) != 3:
            raise RuntimeError("Unexpected additions plan")
        draft = await call(
            "save_pro7_additions", name="DemoAdded", plan_sha256=plan["plan_sha256"], **additions
        )
        await call("open_project", path=draft["path"])
        where = dict(name="Program_1", number=2)
        net = await call("get_ladder_network", **where)
        old = net["st_code"]
        if old.count("DT100") != 2 or old.count("DT101") != 1:
            raise RuntimeError("Expected the original Mixed.pro inline ST network")
        code = old.replace("DT100", "DemoDT100").replace("DT101", "DemoDT101")
        await call("set_st_network", **where, expected_sha256=net["sha256"], code=code)
        changes = await call("preview_changes")
        saved = await call("save_project", name="DemoNamed", diff_sha256=changes["diff_sha256"])
        verified = await call("verify_saved_project", path=saved["path"])
        if not all(
            verified[k] for k in ("same_binary", "same_objects", "same_metadata", "same_configuration")
        ):
            raise RuntimeError("Copy failed verification")
        tasks = await call("inspect_project_structure", view="tasks")
        if not any(t["programs"] == ["Program_1", "DemoStep"] for t in tasks["items"]):
            raise RuntimeError("Unexpected task order")
        return dict(path=saved["path"], sha256=saved["sha256"], verified=True, compiled=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    print(
        json.dumps(asyncio.run(run(parser.parse_args().output.resolve())), ensure_ascii=False, indent=2)
    )
