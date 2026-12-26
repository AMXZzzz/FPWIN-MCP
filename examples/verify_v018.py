"""Generate and check two FP0R projects via local stdio. No IDE launch or PLC access."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SIGNALS = ("Ready", "LeftBranch", "RightBranch", "Done", "TraceDone", "Retry", "Accepted")
LEFT = dict(parallel=[dict(name="TestLeft"), dict(name="TraceLeft")], condition="IsReady")
ROUTES = [
    dict(when="LeftBranch", steps=[LEFT]),
    dict(when="RightBranch", name="TestRight", condition="Done"),
]
REVIEW = [dict(when="Retry", jump="Again"), {"when": "Accepted", "continue": True}]
CHART = dict(
    name="InspectCycle",
    variables=[dict(name=k, type="BOOL") for k in SIGNALS],
    transitions={"IsReady": "IsReady := Done AND TraceDone;"},
    steps=[
        dict(name="Idle", condition="Ready"),
        dict(name="InspectPart", label="Again", choices=ROUTES),
        dict(name="ReviewPart", choices=REVIEW),
    ],
)
SPEC = dict(version="7.7.5.0", model="FP0R16", serial={"COM1": {"station": 12}}, charts=[CHART])
TASKS = {"Programs": [CHART["name"]]}
CHECKS = ("same_binary", "same_objects", "same_metadata", "same_configuration", "same_libraries")
# Each row gives source, condition, destination. "+" joins simultaneous steps.
EDGES = [
    ("Idle", "Ready", "InspectPart"),
    ("InspectPart", "LeftBranch", "TestLeft+TraceLeft"),
    ("TestLeft+TraceLeft", "IsReady", "ReviewPart"),
    ("InspectPart", "RightBranch", "TestRight"),
    ("TestRight", "Done", "ReviewPart"),
    ("ReviewPart", "Retry", "InspectPart"),
    ("ReviewPart", "Accepted", "FINAL_STEP"),
]


def verify_chart(chart):
    nodes = {n["id"]: n for n in chart["items"]}

    def steps(ids):
        return "+".join("FINAL_STEP" if nodes[i]["kind"] == "end" else nodes[i]["name"] for i in ids)

    edges = []
    for n in nodes.values():
        if n["kind"] != "transition":
            continue
        kind = "body" if n["name"] in CHART["transitions"] else "variable"
        if not n["linked"] or n["condition"]["kind"] != kind:
            raise RuntimeError(f"Unresolved SFC condition: {n['name']}")
        edges.append((steps(n["from_steps"]), n["name"], steps(n["to_steps"])))
    counts = ("transitions", "linked_transitions", "resolved_conditions")
    if edges != EDGES or any(chart[k] != len(EDGES) for k in counts):
        raise RuntimeError(f"Unexpected SFC transitions: {edges}")
    (label,) = [n for n in nodes.values() if n["kind"] == "label"]
    (jump,) = [n for n in nodes.values() if n["kind"] == "jump"]
    if not (
        label["name"] == jump["name"] == "Again"
        and label["id"] == jump["label_id"]
        and label["jump_ids"] == [jump["id"]]
        and label["target"] == jump["target"]
        and nodes[jump["target"]]["name"] == "InspectPart"
        and nodes[jump["previous"]]["name"] == "Retry"
    ):
        raise RuntimeError("Unexpected SFC return path")


async def run(output: Path):
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    home = Path(__file__).resolve().parents[1]
    # Use the checkout or the portable interpreter's bundled package.
    args = ["-B", "-X", "utf8", "-m", "fpwin_mcp", "--root", str(output), "--output", str(output)]
    config = StdioServerParameters(command=sys.executable, args=args, cwd=home)
    async with stdio_client(config) as io, ClientSession(*io) as session:
        server = (await session.initialize()).serverInfo

        async def call(tool, **kwargs):
            result = await session.call_tool(tool, kwargs)
            if result.isError:
                raise RuntimeError(f"{tool}: {result.content[0].text}")
            return result.structuredContent

        async def verify(saved, expected, version):
            path = saved["path"]
            review = await call("verify_saved_project", path=path)
            if saved["sha256"] != expected or not all(review[k] for k in CHECKS):
                raise RuntimeError(f"Saved copy differs from the plan: {path}")
            project = await call("open_project", path=path)
            serial = await call("get_plc_serial_ports")
            station = serial["ports"]["COM1"]["station"]["value"]
            chart = await call("get_sfc_chart", name=CHART["name"], limit=500)
            verify_chart(chart)
            build = await call("inspect_pro7_build")
            info = {k: project[k] for k in ("sha256", "version", "plc", "tasks")}
            if info != dict(sha256=expected, version=version, plc="FP0R 16k C10,C14,C16", tasks=TASKS):
                raise RuntimeError(f"Unexpected project: {info}")
            if not (expected == chart["sha256"] == build["source_sha256"]):
                raise RuntimeError(f"Reopened a different file: {path}")
            if station != 12 or build["issue_count"]:
                raise RuntimeError(f"{path}: COM1={station}, {build['issues']}")
            return info | dict(
                path=path,
                com1_station=station,
                transitions=chart["transitions"],
                issue_count=build["issue_count"],
            )

        new = await call("inspect_new_pro7_project", spec=SPEC)
        if not new["can_save"] or new["tasks"] != TASKS or new["unbound_new_programs"]:
            raise RuntimeError("Unexpected project plan")
        saved = await call(
            "create_pro7_project", name="FP0R775", plan_sha256=new["plan_sha256"], spec=SPEC
        )
        source = await verify(saved, new["sha256"], SPEC["version"])

        old = await call("inspect_pro7_downgrade")
        if not old["can_save"] or old["source_sha256"] != source["sha256"]:
            raise RuntimeError(f"Cannot downgrade: {old['blockers']}")
        saved = await call("save_pro7_downgrade", name="FP0R774", plan_sha256=old["plan_sha256"])
        copy = await verify(saved, old["candidate_sha256"], "7.7.4.0")
        projects = {"FP0R775": source, "FP0R774": copy}
        return dict(
            version=server.version,
            projects=projects,
            chart=new["charts"][0],
            edges=EDGES,
            verified=True,
            compiled=False,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Directory for FP0R775 and FP0R774")
    result = asyncio.run(run(parser.parse_args().output))
    print(json.dumps(result, ensure_ascii=False, indent=2))
