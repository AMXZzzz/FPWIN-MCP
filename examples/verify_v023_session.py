"""Exercise three isolated stdio servers. Only temporary files and the built-in simulator."""

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fpwin_mcp import __version__
from fpwin_mcp.project import check

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def server(module, *args):
    flags = ["-I"] if sys.flags.isolated else []
    params = StdioServerParameters(
        command=sys.executable, args=[*flags, "-B", "-X", "utf8", "-m", module, *args], cwd=ROOT
    )
    async with stdio_client(params) as io, ClientSession(*io) as session:
        check((await session.initialize()).serverInfo.version == __version__, "version mismatch")

        async def call(tool, **params):
            result = await session.call_tool(tool, params)
            if result.isError or result.structuredContent is None:
                raise RuntimeError(f"{tool}: {result.content}")
            return result.structuredContent

        yield call


async def exercise(root):
    param = root / "synthetic.fpxparam"
    param.write_bytes(os.urandom(32))
    archive = root / "backups"
    archive.mkdir()
    spec = dict(
        model="FP_XH_T",
        programs=[
            dict(
                name="Main",
                networks=[
                    dict(stages=["X0"], outputs=[dict(function="F103", operands=["DT0", "K1"])]),
                    dict(stages=["X0"], outputs=[dict(function="F89", operands=["DT2"])]),
                ],
            )
        ],
    )
    async with server(
        "fpwin_mcp", "--root", str(root), "--output", str(root / "copies"), "--fpx-profile", str(param)
    ) as call:
        status = await call("get_gr7_native_status", function="F89")
        check(status["functions"]["items"][0]["operands"] == ["DT32"], "instruction form")
        preview = await call("inspect_new_gr7_project", spec=spec)
        result = await call(
            "create_gr7_project", spec=spec, name="TestShift", plan_sha256=preview["plan_sha256"]
        )
        path = Path(result["path"])
        await call("open_project", path=str(path))
        watch = (await call("get_gr7_network", name="Main", number=1))["watch"]
        ctl = "simulate_gr7_controller"
        state = await call(
            ctl,
            action="load",
            spec=spec,
            bit_values={"X0": True},
            dt_values=dict(DT0=-1, DT1=0, DT2=-2, DT3=0),
        )
        args = dict(state_sha256=state["state_sha256"], points=["DT0", "DT1", "DT3"])
        first = await call(ctl, action="debug", debug=dict(pb=1, network=1, offset=1), **args)
        check(first["values"] == dict(DT0=-2, DT1=1, DT3=0) and first["preview_only"], "event state")
        last = await call(ctl, action="debug", debug=dict(event_index=3), **args)
        final = await call(ctl, action="step", **args)
        check(final["items"][0]["values"] == last["values"] and last["values"]["DT3"] == -1, "step")
    async with server(
        "fpwin_mcp.gr7_transfer", "--root", str(root), "--archive", str(archive), "--archive-only"
    ) as call:
        reservation = await call("reserve_gr7_upload", expected_upload="first.fpx")
        (root / "first.fpx").write_bytes(path.read_bytes())
        saved = await call("archive_gr7_upload", upload_id=reservation["upload_id"])
        plan = await call(
            "prepare_gr7_transfer",
            source=str(path),
            uploaded=saved["uploaded"],
            uploaded_sha256=saved["backup_id"],
            expected_readback="second.fpx",
        )
        (root / "second.fpx").write_bytes(path.read_bytes())
        receipt = await call("verify_gr7_transfer", staged_id=plan["staged_id"], plan_id=plan["plan_id"])
        check(
            receipt["exact_file_match"]
            and receipt["program_match"] is None
            and not receipt["provenance_verified"],
            "file check",
        )
    async with server(
        "fpwin_mcp.mewtocol",
        "--simulate",
        "--cpu",
        "--watch",
        "--contacts",
        "X0",
        "--read-dt",
        "0:32764",
        "--write-dt",
        "0:7",
        "--backup-dir",
        str(archive),
    ) as call:
        values = [65535, 0, 65534, 123, 0, 1, 32768, 8]
        plan = await call("preview_mewtocol_write", start=0, values=values)
        test = await call("apply_mewtocol_write", start=0, values=values, plan_id=plan["plan_id"])
        check(test["verified"], "simulated words")
        sample = await call("monitor_mewtocol_ladder", watch=watch, include_operands=True)
        check(
            sample["samples"][0]["elements"][0]["sample_operands"]["destination"] == dict(DT0=-1, DT1=0),
            "DT overlay",
        )
        saved = await call("backup_mewtocol_dt", start=0, count=32765)
        restore = await call("rehearse_mewtocol_restore", backup_id=saved["backup_id"])
        check(
            restore["simulation_verified"]
            and restore["count"] == 32765
            and not restore["hardware_restore_verified"],
            "DT restore",
        )
    return dict(
        version=__version__,
        services=3,
        hardware_access=False,
        ide_started=False,
        event_preview=True,
        exact_file_match=True,
        dt_overlay=True,
        simulated_words=restore["count"],
        simulated_chunks=restore["simulated_chunks"],
    )


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        print(json.dumps(asyncio.run(exercise(Path(folder).resolve())), indent=2))
