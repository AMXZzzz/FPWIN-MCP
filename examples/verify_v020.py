"""Verify GR7 planning, project creation and PB / branch editing over MCP stdio, offline."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
NETWORK = {
    "stages": ["R0", [[{"compare": ">=", "bits": 16, "left": "DT17", "right": "DT34"}], ["R1", "/R2"]]],
    "outputs": [
        {"contacts": [[["R3"], ["R4"]]], "timer": "T1", "mode": "TMX", "preset": "K31"},
        {
            "contacts": ["R5"],
            "branches": [
                {"function": "F0", "operands": ["K10", "DT2"]},
                {"function": "F22", "operands": ["DT10", "K2", "DT12"]},
            ],
        },
        {"coil": "R20", "mode": "SET"},
    ],
}
EDITS = [
    {"path": ["stages", 2], "index": 3, "remove_count": 0, "items": [["R6", "R7"]]},
    {"path": ["outputs", 2, "branches", 2, "operands"], "index": 2, "remove_count": 1, "items": ["K5"]},
    {"path": ["outputs"], "index": 4, "remove_count": 0, "items": [{"contacts": ["T1"], "coil": "R21"}]},
]


def spec(model):
    return dict(
        model=model,
        programs=[
            dict(name="Main", networks=[{"comment": "Sequence"}, NETWORK, {}]),
            dict(
                name="Signals", networks=[{"comment": "Enable"}, {"contacts": ["R8"], "coil": "R0"}, {}]
            ),
        ],
        io_comments={"R0": "Enabled", "R8": "Request", "R21": "Elapsed"},
    )


async def exercise(call, model, write):
    definition = spec(model)
    result = await call("inspect_new_gr7_project", spec=definition)
    if result["network_comments"] != 2 or result["steps"] <= 2 or result["saved"]:
        raise RuntimeError("Unexpected planning result")
    if not write:
        return result | dict(scope="plan_only")
    status = await call("get_gr7_native_status")
    if not status["creation_backend_available"] or status["read_only"]:
        raise RuntimeError("Full-file backend required. Omit --write-fpx to verify just the plan.")
    created = await call(
        "create_gr7_project", name="Initial", spec=definition, plan_sha256=result["plan_sha256"]
    )
    original = Path(created["path"]).read_bytes()
    await call("open_project", path=created["path"])
    current = created["sha256"]

    async def stage(tool, **args):
        nonlocal current
        changed = await call(tool, expected_sha256=current, **args)
        current = changed["sha256"]

    edit = "edit_gr7_program_block"
    await stage(edit, action="add", name="Scratch", position=2)
    await stage(edit, action="clone", name="Scratch", new_name="Unused")
    await stage(edit, action="delete", name="Unused")
    await stage(edit, action="rename", name="Scratch", new_name="Inputs")
    await stage(edit, action="move", name="Inputs", position=1)
    await stage(edit, action="enable", name="Signals", enabled=False)
    await stage(edit, action="enable", name="Signals", enabled=True)
    await stage(
        "transfer_gr7_networks",
        action="move",
        name="Signals",
        number=1,
        count=2,
        target="Inputs",
        position=1,
    )
    await stage("edit_gr7_network", name="Main", number=2, edits=EDITS)
    await stage(
        "splice_gr7_networks",
        name="Signals",
        number=1,
        remove_count=0,
        networks=[{"stages": ["R21"], "outputs": [{"coil": "R22"}]}],
    )
    preview = await call("preview_changes")
    saved = await call("save_project", name="Edited", diff_sha256=preview["diff_sha256"])
    checked = await call("verify_saved_project", path=saved["path"])
    await call("open_project", path=saved["path"])
    info = await call("get_gr7_program")
    main = await call("list_ladder_networks", name="Main")
    branches = (await call("get_gr7_network", name="Main", number=2))["topology"]
    labels = (await call("get_gr7_network", name="Inputs", number=1))["network_comments"]
    if not (
        all(checked[k] for k in ("same_binary", "same_program", "same_address_comments"))
        and Path(created["path"]).read_bytes() == original
        and labels[0] == "Enable"
        and info["sha256"] == current
        and info["address_comments"] == 3
        and main["items"][0]["network_comments"][0] == "Sequence"
        and [p["name"] for p in info["programs"]] == ["Inputs", "Main", "Signals"]
        and branches["stages"][1][2] == ["R6", "R7"]
        and branches["outputs"][3]["coil"] == "R21"
        and branches["outputs"][1]["branches"][1]["operands"][1] == "K5"
    ):
        raise RuntimeError("Project or edits did not survive disk readback")
    return dict(
        path=saved["path"],
        scope="saved_copy",
        sha256=current,
        source_unchanged=True,
        verified=True,
        model=model,
        programs=info["programs"],
        steps=info["steps"],
        networks=info["total_networks"],
    )


async def run(output, model, write, profile=None):
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    args = ["-B", "-X", "utf8", "-m", "fpwin_mcp", "--root", str(output)]
    args.extend(["--output", str(output)] if write else ["--read-only"])
    if profile:
        args.extend(["--fpx-profile", str(profile.resolve())])
    cfg = StdioServerParameters(command=sys.executable, args=args, cwd=HERE.parent)
    async with stdio_client(cfg) as streams, ClientSession(*streams) as session:
        version = (await session.initialize()).serverInfo.version

        async def call(tool, **kwargs):
            reply = await session.call_tool(tool, kwargs)
            if reply.isError:
                raise RuntimeError(f"{tool}: {reply.content[0].text}")
            return reply.structuredContent

        result = await exercise(call, model, write)
        result.update(version=version, verified=True, compiled=False)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New local directory")
    parser.add_argument(
        "--model",
        choices=("FP0R_C32CTT23", "FP_XH_T", "FP0R16", "FP0R_T32", "FP0R_C32", "FP0R_F32"),
        default="FP_XH_T",
    )
    parser.add_argument("--write-fpx", action="store_true", help="Use your local full-file backend")
    parser.add_argument("--fpx-profile", type=Path, help="Optional compatible owner-provided parameters")
    args = parser.parse_args()
    print(
        json.dumps(
            asyncio.run(run(args.output, args.model, args.write_fpx, args.fpx_profile)),
            indent=2,
            ensure_ascii=False,
        )
    )
