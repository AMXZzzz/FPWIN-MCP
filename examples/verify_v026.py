"""Run from the repository with python -m examples.verify_v026. Files and simulation only."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fpwin_mcp import COPY_MODE_TOOLS, IDE_MODE_TOOLS, READ_ONLY_TOOLS, __version__
from fpwin_mcp._verify import client
from fpwin_mcp.project import check, digest


def sample():
    def operation(code, *args):
        return dict(stages=["X0"], outputs=[dict(function=code, operands=list(args))])

    return dict(
        model="FP_XH_T",
        programs=[
            dict(
                name="Main",
                networks=[dict(stages=["X0"], outputs=[dict(coil="R0")]), dict(comment="Demo")],
            ),
            dict(
                name="Convert",
                networks=[
                    operation("F73", "I0DT100", "H2", "I5DT200"),
                    operation("F74", "I5DT200", "H4", "IDDT300"),
                ],
            ),
        ],
    )


def connect():
    return [
        dict(
            operation="control_splice",
            ranges=[
                dict(
                    name="Main",
                    number=1,
                    remove_count=1,
                    networks=[dict(stages=["X0"], call=7), dict(end_main=True)],
                ),
                dict(name="Convert", number=1, remove_count=0, networks=[dict(sub=7)]),
                dict(name="Convert", number=3, remove_count=0, networks=[{"return": True}]),
            ],
        )
    ]


async def gr7(call):
    spec = sample()
    plan = await call("inspect_new_gr7_project", spec=spec)
    base = await call("create_gr7_project", name="Source", spec=spec, plan_sha256=plan["plan_sha256"])
    first = Path(base["path"])
    await call("open_project", path=str(first))
    edits = connect()
    draft = await call("inspect_gr7_batch", edits=edits)
    await call(
        "edit_gr7_batch",
        edits=edits,
        expected_sha256=draft["sha256"],
        batch_sha256=draft["batch_sha256"],
    )
    diff = await call("preview_changes")
    linked = await call("save_project", name="Linked", diff_sha256=diff["diff_sha256"])
    check(digest(first.read_bytes()) == base["sha256"], "source changed")
    await call("open_project", path=linked["path"])
    target = dict(
        migrate_current=True,
        model="FP0R16",
        serial_ports={"TOOL": {"station": 5}, "COM1": {"station": 19, "baud_rate": 115200}},
    )
    move = await call("inspect_new_gr7_project", spec=target)
    check(move["indexed_count"] == 3 and move["max_checked_dt"] == 300, "indexed range")
    final = await call("create_gr7_project", name="Ported", spec=target, plan_sha256=move["plan_sha256"])
    await call("open_project", path=final["path"])
    config = await call("get_gr7_system_registers", offset=410, limit=8)
    check(
        config["serial_ports"]["COM1"]["station"] == 19
        and config["serial_ports"]["TOOL"]["station"] == 5,
        "ports",
    )
    check(digest(Path(linked["path"]).read_bytes()) == linked["sha256"], "migration changed input")
    return final["path"]


async def chart(call):
    spec = dict(
        charts=[
            dict(
                name="SequenceA",
                steps=[
                    dict(name="Idle", condition="X0"),
                    dict(name="CheckPart", condition="X1"),
                    dict(name="Finish", condition="X2"),
                ],
            )
        ]
    )
    p = await call("inspect_new_pro7_project", spec=spec)
    original = await call(
        "create_pro7_project", spec=spec, name="Sequence", plan_sha256=p["plan_sha256"]
    )
    await call("open_project", path=original["path"])
    edits = dict(
        chart="SequenceA",
        changes=[dict(op="insert_jump", id=8, target=6, label="RetryPart", condition="X3")],
    )
    preview = await call("inspect_pro7_sfc", **edits)
    copy = await call("save_pro7_sfc", name="Retry", plan_sha256=preview["plan_sha256"], **edits)
    check(
        preview["linked_transitions"] == 4
        and digest(Path(original["path"]).read_bytes()) == original["sha256"],
        "SFC verification",
    )
    await call("open_project", path=copy["path"])
    reverse = await call(
        "inspect_pro7_sfc",
        chart="SequenceA",
        changes=[dict(op="remove_jump", id=preview["edits"][0]["jump"], remove_label=True)],
    )
    check(reverse["linked_transitions"] == 3, "SFC inverse")
    return preview["linked_transitions"]


async def exercise(root):
    # This synthetic parameter file works only for this run's temporary projects.
    profile = root / "temporary.fpxparam"
    profile.write_bytes(os.urandom(32))
    args = ["--root", root, "--fpx-profile", profile]
    out = root / "copies"
    async with client("fpwin_mcp", *args, "--output", out) as (tools, call):
        check(
            len(tools) == COPY_MODE_TOOLS
            and "save_pro7_repair" in tools
            and "save_pro7_ide_csv_copy" not in tools,
            "copy registration",
        )
        final = await gr7(call)
        linked = await chart(call)
    async with client("fpwin_mcp", *args, "--read-only") as (tools, call):
        check(
            len(tools) == READ_ONLY_TOOLS
            and "inspect_pro7_repair" in tools
            and "save_pro7_repair" not in tools,
            "read registration",
        )
        await call("open_project", path=final)
        result = await call(
            "trace_gr7_program",
            view="watch",
            points=["DT305"],
            bit_values={"X0": True},
            dt_values=dict(I0=2, I5=3, ID=5, DT102=0x1234),
        )
        check(result["items"][0]["values"]["DT305"] == 0x1234, "subroutine simulation")
        timer = dict(stages=["X0"], outputs=[dict(timer="T1", mode="TMX", preset="K0")])
        scan = await call(
            "analyze_gr7_timing",
            points=["T1"],
            spec=dict(model="FP_XH_T", programs=[dict(name="Probe", networks=[timer])]),
            inputs=dict(bit_values={"X0": False}, scans=[{}] * 4, elapsed_ms=[1] * 4),
            timing_profiles={
                "early": {"zero_timer_mode": "immediate"},
                "late": {"zero_timer_mode": "next_scan"},
            },
            pulse="X0",
            starts=[1, 2],
            width=2,
            observed=[{}, {"T1": False}, {"T1": True}, {}],
        )
        check(scan["matching_cases"] == [dict(profile="late", start=2)], "timing")
    async with client("fpwin_mcp", *args, "--output", out, "--pro7-ide") as (tools, _):
        check(
            len(tools) == IDE_MODE_TOOLS and "save_pro7_ide_csv_copy" in tools, "IDE registration only"
        )
    return dict(
        version=__version__,
        read_tools=READ_ONLY_TOOLS,
        copy_tools=COPY_MODE_TOOLS,
        ide_tools=IDE_MODE_TOOLS,
        source_preserved=True,
        indexed_round_trip=0x1234,
        linked_transitions=linked,
        matched=scan["matching_cases"],
        temporary_profile=True,
        ide_started=False,
        hardware_access=False,
    )


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        print(json.dumps(asyncio.run(exercise(Path(folder).resolve())), ensure_ascii=False))
