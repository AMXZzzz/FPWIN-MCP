"""Exercise the development MCP on the supplied Mixed.pro only. No IDE or PLC."""

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(output: Path):
    root = Path(__file__).resolve().parents[1] / "demo"
    args = ["-I", "-X", "utf8", "-m", "fpwin_mcp", "--root", str(root), "--output", str(output)]
    config = StdioServerParameters(command=sys.executable, args=args)
    original = hashlib.sha256((root / "Mixed.pro").read_bytes()).hexdigest()
    async with stdio_client(config) as io, ClientSession(*io) as session:
        server = (await session.initialize()).serverInfo

        async def call(tool, **kwargs):
            result = await session.call_tool(tool, kwargs)
            if result.isError:
                raise RuntimeError(result.content[0].text)
            return result.structuredContent

        async def save(operation, name, **params):
            plan = await call("inspect_" + operation, **params)
            if not plan.get("can_save", True) or plan.get("unbound_new_programs"):
                raise RuntimeError(f"Unexpected plan for {name}: {plan}")
            if operation == "plc_migration":
                if plan["non_default_fields"]:
                    raise RuntimeError("This example expects the original default ET parameters")
                params = dict(target_model=plan["to_plc"])
            result = await call(
                "save_" + operation, name=name, plan_sha256=plan["plan_sha256"], **params
            )
            verified = await call("verify_saved_project", path=result["path"])
            if not all(verified[k] for k in ("same_binary", "same_objects", "same_configuration")):
                raise RuntimeError(f"Verification failed for {name}")
            await call("open_project", path=result["path"])
            return result["path"]

        await call("open_project", path="Mixed.pro")
        await save(
            "pro7_additions",
            "Declarations",
            global_variables=[
                dict(name="DemoA", type="INT", address="%MW5.100"),
                dict(name="DemoB", type="INT", address="%MW5.101"),
            ],
            external_variables={"Program_1": ["DemoA", "DemoB"]},
        )
        where = dict(name="Program_1", number=2)
        net = await call("get_ladder_network", **where)
        code = net["st_code"].replace("DT100", "DemoA").replace("DT101", "DemoB")
        await call("set_st_network", **where, expected_sha256=net["sha256"], code=code)
        changes = await call("preview_changes")
        edited = await call("save_project", name="Named", diff_sha256=changes["diff_sha256"])
        await call("open_project", path=edited["path"])
        ladder = await call("get_pou_code", name="Program_1")
        if ladder["next_line"] is not None:
            raise RuntimeError("Expected a complete LD body")
        source = await save(
            "pro7_additions",
            "Source",
            global_variables=[
                dict(name="G_Demo", type="INT", initial="0"),
                dict(name="SecondA", type="INT", address="%MW5.200"),
                dict(name="SecondB", type="INT", address="%MW5.201"),
            ],
            definitions=[
                dict(
                    kind="DUT",
                    name="SamplePair",
                    variables=[
                        dict(name="ValueA", type="INT", initial="0"),
                        dict(name="ValueB", type="INT", initial="0"),
                    ],
                ),
                dict(
                    kind="FUN",
                    name="DemoPlus",
                    return_type="INT",
                    variables=[dict(name="ArgX", type="INT", scope="VAR_INPUT")],
                    code="DemoPlus := ArgX + 1;",
                ),
                dict(
                    kind="FB",
                    name="DemoWorker",
                    variables=[
                        dict(name="StatePair", type="SamplePair"),
                        dict(name="ResultOut", type="INT", scope="VAR_OUTPUT"),
                    ],
                    code="StatePair.ValueA := DemoPlus(StatePair.ValueB);\nResultOut := StatePair.ValueA;",
                ),
                dict(
                    kind="PRG",
                    name="DemoMain",
                    externals=["G_Demo"],
                    variables=[dict(name="CounterInst", type="DemoWorker")],
                    code="CounterInst();\nG_Demo := CounterInst.ResultOut;",
                ),
                dict(
                    kind="PRG",
                    name="AnotherLD",
                    language="LD",
                    externals=["SecondA", "SecondB"],
                    code=ladder["code"].replace("DemoA", "SecondA").replace("DemoB", "SecondB"),
                ),
            ],
            bindings=[dict(task="Programs", program=p) for p in ("DemoMain", "AnotherLD")],
        )
        await call("open_project", path=edited["path"])
        await save("pro7_copy", "Copied", source_path=source, names=["DemoMain"], task="Programs")
        await save(
            "pro7_variables",
            "Renamed",
            owner="GVL",
            changes=[
                dict(
                    name="G_Demo",
                    new_name="G_CopyResult",
                    address="%MW5.150",
                    comment="修改变量、跨工程复制与外部引用复核",
                ),
                dict(name="DemoA", new_name="SourceValue"),
            ],
        )
        csv = (await call("export_variable_csv", name="GVL"))["csv_text"]
        csv = csv.replace("%MW5.150", "%MW5.153").replace("复核", "复核 CSV")
        saved = await save("pro7_variables", "CopyResult", owner="GVL", variables_csv=csv)
        tasks = await call("inspect_project_structure", view="tasks")
        if not any(t["programs"] == ["Program_1", "DemoMain"] for t in tasks["items"]):
            raise RuntimeError("Unexpected task order")
        migrated = await save("plc_migration", "ConvertedT")
        await call("open_project", path=source)
        blocked = await call(
            "inspect_pro7_refactor", changes=[dict(op="delete_object", name="DemoWorker")]
        )
        if blocked["can_save"] or not blocked["blockers"]:
            raise RuntimeError("Expected a reference from DemoMain")
        names = ("SamplePair", "DemoPlus", "DemoWorker", "DemoMain")
        renames = [dict(op="rename_object", name=n, new_name="Refactored" + n) for n in names]
        renamed = await save(
            "pro7_refactor",
            "Refactored",
            changes=[
                *renames,
                dict(op="create_task", name="AnotherLD", task="Timer Interrupt", interval_ms=20),
            ],
        )
        await call("open_project", path=source)
        deleted = await save(
            "pro7_refactor",
            "Trimmed",
            changes=[
                *renames,
                *(dict(op="delete_object", name="Refactored" + n) for n in reversed(names)),
                dict(op="delete_variable", owner="GVL", name="G_Demo"),
            ],
        )
        await call("open_project", path=edited["path"])
        channel = await save("pmx_channels", "Channel", changes={"0": True})
        if hashlib.sha256((root / "Mixed.pro").read_bytes()).hexdigest() != original:
            raise RuntimeError("Original demo changed")
        return dict(
            version=server.version,
            source=source,
            path=saved,
            migrated=migrated,
            refactored=renamed,
            trimmed=deleted,
            channel=channel,
            verified=True,
            compiled=False,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    print(
        json.dumps(asyncio.run(run(parser.parse_args().output.resolve())), ensure_ascii=False, indent=2)
    )
