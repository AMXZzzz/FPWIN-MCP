"""End-to-end MCP calls on shipped demos. No Pro7 launch, physical link or project edit."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fpwin_mcp import COPY_MODE_TOOLS, IDE_MODE_TOOLS, READ_ONLY_TOOLS, __version__
from fpwin_mcp._verify import client
from fpwin_mcp.project import check, digest


async def exercise(out):
    demo = Path(__file__).resolve().parents[1] / "demo"
    path = demo / "Sequence.pro"
    before = digest(path.read_bytes())
    async with client("fpwin_mcp", "--root", demo, "--read-only") as (tools, call):
        check(
            len(tools) == READ_ONLY_TOOLS and "advance_pro7_batch" not in tools, "read-only registration"
        )
        project = await call("get_project_snapshot", path=path.name)
        check(
            project["sha256"] == before
            and all(
                project[k]
                for k in ("tree", "objects", "sources", "declarations", "tasks", "duts", "sfc")
            ),
            "incomplete project",
        )
        report = await call("diagnose_pro7_file", path=path.name)
        check(report["status"] == "readable" and not report["ide_verified"], "file checks")
    async with client("fpwin_mcp", "--root", demo, "--output", out, "--pro7-ide") as (tools, call):
        check(
            len(tools) == IDE_MODE_TOOLS
            and {"import_pro7_ide_csv", "inspect_pro7_ide_import", "advance_pro7_batch"} <= tools,
            "optional tools",
        )
        check((await call("get_pro7_windows"))["state"] == "idle", "unexpected window")
        plan = await call(
            "inspect_pro7_batch",
            steps=[dict(path=path.name, operation=op) for op in ("compile", "export")],
        )
        check(
            not plan["ide_started"] and all(r["source_sha256"] == before for r in plan["steps"]),
            "batch inputs",
        )
        check((await call("list_pro7_jobs"))["total"] == 0, "no launch")
        optional = len(tools)
    async with client(
        "fpwin_mcp.mewtocol",
        "--simulate",
        "--watch",
        "--read-dt",
        "100:101",
        "--contacts",
        *[f"R1{i:X}" for i in range(16)],
    ) as (_, call):
        fields = {"relay": ["WR1", "UINT"], "flag": ["DT100.15", "BOOL"], "count": ["DT100", "UDINT"]}
        watch = await call(
            "monitor_mewtocol_variables", fields=fields, expected=dict(relay=0, flag=False, count=0)
        )
        check(watch["verified"] and len(watch["samples"][0]["values"]) == 18, "watch mismatch")
        mismatch = await call("monitor_mewtocol_variables", fields=fields, expected=dict(relay=1))
        check(
            not mismatch["verified"] and mismatch["samples"][0]["differences"]["relay"]["actual"] == 0,
            "unexpected match",
        )
    check(digest(path.read_bytes()) == before, "demo changed")
    return dict(
        version=__version__,
        read_only=READ_ONLY_TOOLS,
        copy=COPY_MODE_TOOLS,
        with_ide=optional,
        tree=len(project["tree"]),
        sources=len(project["sources"]),
        tasks=len(project["tasks"]),
        sfc_transitions=sum(chart["transitions"] for chart in project["sfc"]),
        batch_steps=len(plan["steps"]),
        simulated_points=18,
        source_preserved=True,
        ide_started=False,
        hardware_access=False,
    )


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        print(json.dumps(asyncio.run(exercise(Path(folder).resolve()))))
