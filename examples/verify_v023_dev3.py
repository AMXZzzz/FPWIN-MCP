"""Exercise dev3 through new stdio sessions. Only temporary, synthetic files and peers."""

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
from fpwin_mcp.project import check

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
        tools = {t.name for t in (await session.list_tools()).tools}

        async def call(name_, **kwargs):
            result = await session.call_tool(name_, kwargs)
            if result.isError or result.structuredContent is None:
                raise RuntimeError(f"{name_}: {result.content}")
            return result.structuredContent

        yield tools, call


async def exercise(root):
    profile = root / "temporary.fpxparam"
    profile.write_bytes(os.urandom(32))
    archive = root / "archive"
    archive.mkdir()
    disk = root / "device"
    disk.mkdir()
    spec = dict(
        model="FP_XH_T",
        programs=[
            dict(
                name="Main",
                networks=[
                    dict(stages=["X0"], outputs=[dict(coil="R0")]),
                    dict(stages=["/X0"], outputs=[dict(coil="R1")]),
                ],
            )
        ],
    )
    args = ["--root", root, "--fpx-profile", profile]
    async with client("fpwin_mcp", *args, "--output", root / "copies") as (tools, call):
        check(len(tools) == COPY_MODE_TOOLS, "copy registration")

        async def create(name, model):
            pre = await call("inspect_new_gr7_project", spec=model)
            result = await call(
                "create_gr7_project", name=name, spec=model, plan_sha256=pre["plan_sha256"]
            )
            return result["path"]

        seed = await create("Seed", spec)
        await call("open_project", path=seed)
        info = await call(
            "get_gr7_program",
            verify_file_roundtrip=True,
            watch_networks=[dict(name="Main", number=n) for n in (1, 2)],
        )
        check(info["file_roundtrip"]["exact_match"] and info["unmapped"] == 0, "file roundtrip")
        ctrl = "simulate_gr7_controller"
        live = await call(ctrl, action="load", spec=spec, bit_values=dict(X0=True))
        hit = await call(
            ctrl,
            action="debug",
            state_sha256=live["state_sha256"],
            points=["R0"],
            debug=dict(written_to="R0", mnemonic="OT", power=True),
        )
        check(hit["preview_only"] and hit["values"]["R0"], "write breakpoint")
        k0 = dict(
            model="FP_XH_T",
            programs=[
                dict(
                    name="Test",
                    networks=[dict(stages=["X0"], outputs=[dict(timer="T1", mode="TMX", preset="K0")])],
                )
            ],
        )
        diff = await call(
            "trace_gr7_program",
            view="compare_k0",
            spec=k0,
            bit_values=dict(X0=True),
            scans=[{}, {}],
            elapsed_ms=[0, 1],
            points=["T1"],
            observed=[dict(T1=False), dict(T1=True)],
        )
        check(diff["matching_models"] == ["next_scan"], "K0 model comparison")
        moved = await create("Moved", dict(model="FP0R16", migrate_current=True))
        await call("open_project", path=moved)
        target = await call("get_gr7_program", verify_file_roundtrip=True)
        check(target["file_roundtrip"]["exact_match"] and target["total_networks"] == 2, "migration")
        spec["programs"][0]["networks"][1]["outputs"] = [dict(coil="R2")]
        after = await create("Revised", spec)
    async with client("fpwin_mcp.mewtocol", "--simulate", "--watch", "--contacts", "X0", "R0", "R1") as (
        _,
        call,
    ):
        trace = await call(
            "monitor_mewtocol_ladder",
            watch=info["watch"],
            stop_at=dict(table=2, row=1, column=10, field="sample_condition", equals=True),
        )
        check(trace["trigger"]["matched"] and trace["distinct_points"] == 3, "shared samples")
        capture = await call(
            "identify_panasonic_protocol",
            connection_label="C-NET",
            chunks=[
                dict(direction=d, hex=x.hex())
                for d, x in [
                    ("tx", b"%01#RDD001000010154\r"),
                    ("rx", b"%01$RD123412&\r"),
                    ("tx", b"%0124&\r"),
                    ("rx", b"%01BEEF20\r"),
                ]
            ],
        )
        check(capture["successful_reads"] == 1 and not capture["opened"], "offline capture")
    peer = "fpwin_mcp.gr7_transfer"
    common = [*args, "--archive", archive]
    async with client(peer, *common) as (_, call):
        incoming = root / "incoming.fpx"
        returned = root / "returned.fpx"
        reservation = await call("reserve_gr7_upload", expected_upload=str(incoming))
        incoming.write_bytes(Path(seed).read_bytes())
        transfer = await call(
            "prepare_gr7_transfer",
            upload_id=reservation["upload_id"],
            source=after,
            expected_readback=str(returned),
        )
        returned.write_bytes(Path(seed).read_bytes())
        mismatch = await call(
            "verify_gr7_transfer", plan_id=transfer["plan_id"], staged_id=transfer["staged_id"]
        )
        check(
            mismatch["review"]["hold_for_review"] and not mismatch["program_match"], "hold on mismatch"
        )
    common.extend(["--simulate", seed, "--simulation-dir", disk])
    async with client(peer, *common) as (_, call):
        plan = await call("prepare_gr7_transfer", source=after)
        done = await call(
            "apply_simulated_gr7_transfer",
            plan_id=plan["plan_id"],
            confirmed=True,
            acceptance=[dict(inputs=dict(bit_values=dict(X0=False)), expect=[dict(R2=True)])],
        )
        check(done["disk_readback_verified"] and done["generation"] == 1, "disk write")
    async with client(peer, *common) as (_, call):
        check((await call("archive_gr7_upload"))["backup_id"] == plan["staged_id"], "reopen target")
        rollback = await call("prepare_gr7_transfer", backup_id=plan["backup_id"])
        back = await call("apply_simulated_gr7_transfer", plan_id=rollback["plan_id"], confirmed=True)
        check(back["generation"] == 2 and back["readback_id"] == plan["backup_id"], "restore target")
    return dict(
        version=__version__,
        ide_started=False,
        hardware_access=False,
        mock_file_roundtrip=True,
        migrated=True,
        watch_tables=len(trace["networks"]),
        breakpoint=hit["event"]["mnemonic"],
        k0_match=diff["matching_models"],
        mismatch_detected=True,
        reopened_and_restored=True,
    )


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(asyncio.run(exercise(Path(temp).resolve()))))
