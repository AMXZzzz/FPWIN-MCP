"""End-to-end v0.22 exercise, entirely synthetic. No physical target, IDE or vendor DLL."""

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def require(value, message):
    if not value:
        raise RuntimeError(message)


@asynccontextmanager
async def client(name, *args):
    # Source checkout for normal runs, installed package for an isolated (-I) Python.
    flags = ["-I"] if sys.flags.isolated else []
    options = StdioServerParameters(
        command=sys.executable, args=[*flags, "-B", "-X", "utf8", "-m", name, *args], cwd=ROOT
    )
    async with stdio_client(options) as io, ClientSession(*io) as s:
        version = (await s.initialize()).serverInfo.version

        async def call(tool, **kwargs):
            result = await s.call_tool(tool, kwargs)
            if result.isError or result.structuredContent is None:
                raise RuntimeError(f"{tool} failed: {result.content}")
            return result.structuredContent

        yield version, call


async def run():
    with TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        key = root / "synthetic.fpxparam"
        key.write_bytes(os.urandom(32))
        archive = root / "archive"
        archive.mkdir()
        opts = ["--root", str(root), "--fpx-profile", str(key)]
        files = []
        async with client("fpwin_mcp", *opts, "--output", str(root / "copies")) as (version, call):
            for i, contact in enumerate(["R0", "/R0"]):
                spec = dict(
                    model="FP_XH_T",
                    programs=[
                        dict(name="Main", networks=[dict(stages=[contact], outputs=[dict(coil="R1")])])
                    ],
                )
                plan = await call("inspect_new_gr7_project", spec=spec)
                f = await call(
                    "create_gr7_project", spec=spec, name=f"Demo{i}", plan_sha256=plan["plan_sha256"]
                )
                files.append(f["path"])
            await call("open_project", path=files[1])
            watch = (await call("get_gr7_network", name="Main", number=1))["watch"]

        async with client(
            "fpwin_mcp.gr7_transfer", *opts, "--archive", str(archive), "--simulate", files[0]
        ) as (v, call):
            require(version == v, "version mismatch")
            plan = await call("prepare_gr7_transfer", source=files[1])
            saved = plan["backup_id"]
            changed = await call("apply_simulated_gr7_transfer", plan_id=plan["plan_id"], confirmed=True)
            require(changed["simulation_verified"] and not changed["hardware_access"], "download")
            current = await call("archive_gr7_upload")
            require(current["backup_id"] == plan["staged_id"] != saved, "upload")
            args = dict(bit_values=dict(R0=False), points=["R1"])
            sample = await call(
                "scan_simulated_gr7_transfer", expected_sha256=plan["staged_id"], inputs=args
            )
            require(sample["scan"]["final_bits"]["R1"], "program execution")
            restore = await call("prepare_gr7_transfer", backup_id=saved)
            result = await call(
                "apply_simulated_gr7_transfer", plan_id=restore["plan_id"], confirmed=True
            )
            require(result["simulation_verified"] and result["readback_id"] == saved, "restore")
            sample = await call("scan_simulated_gr7_transfer", expected_sha256=saved, inputs=args)
            require(sample["scan"]["final_bits"]["R1"] is False, "restored program")

        async with client(
            "fpwin_mcp.mewtocol",
            "--simulate",
            "--cpu",
            "--mode-control",
            "--watch",
            "--contacts",
            "R0",
            "R1",
        ) as (v, call):
            require(version == v, "version mismatch")
            for action in ["PROG", "RUN"]:
                plan = await call("preview_mewtocol_mode", action=action, dwell_ms=100)
                require(plan["simulated"], "non-simulation refused")
                mode = await call("apply_mewtocol_mode", plan_id=plan["plan_id"], confirmed=True)
                require(mode["verified"] and mode["stop_verified"], "mode change")
            view = await call("monitor_mewtocol_ladder", watch=watch)
            cells = view["samples"][0]["cells"]
            require(
                cells[0]["contact_closed"] and cells[1]["sample_condition"], "normally closed contact"
            )
            values = await call("monitor_mewtocol_variables", fields={"Counter": ["DT100", "DINT"]})
            require(values["samples"][0]["variables"] == {"Counter": 0}, "DINT")
        return dict(
            version=version,
            simulation=True,
            hardware_access=False,
            synthetic_files_only=True,
            services=3,
            download_verified=True,
            restore_verified=True,
            final_mode=mode["after"]["mode"],
            sampled_coil=cells[1]["value"],
            local_condition=cells[1]["sample_condition"],
        )


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))
