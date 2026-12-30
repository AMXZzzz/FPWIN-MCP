"""Run from the repository root with python -m examples.verify_dev8. No physical I/O."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .verify_v021 import require, server

CONTROLLER = "simulate_gr7_controller"


async def check_pulse(folder):
    engineering = ("fpwin_mcp", "--root", str(folder), "--read-only")
    # FP0R16 example. X0 controls a jog request; no pulse generator is connected.
    network = dict(stages=["X0"], outputs=[dict(function="F172", operands=["DT300", "K0"])])
    spec = dict(model="FP0R16", programs=[dict(name="Jog", networks=[network])])
    words = [16, 4096, 1000, 0, 7000, 0, 100, 0, 100, 0]
    async with server(*engineering) as (version, call):
        code = await call("encode_motion_control", instruction="F172", mode="reverse")
        require(code["code"] == "16#10000010", "FP0R JOG control")
        explanation = await call("decode_motion_control", instruction="F172", control_code=code["code"])
        require(explanation["mode"] == "reverse", "FP0R direction")
        loaded = await call(
            CONTROLLER,
            action="load",
            spec=spec,
            bit_values={"X0": True},
            dt_values={f"DT{i + 300}": v for i, v in enumerate(words)},
        )
        paused = await call(
            CONTROLLER,
            action="run",
            state_sha256=loaded["state_sha256"],
            scans=[{}, {}, {"X0": False}],
            stop_when={"X0": True},
        )
        require(paused["breakpoint_hit"] and paused["cycles_completed"] == 1, "pause")
        saved = (await call(CONTROLLER, action="checkpoint"))["checkpoint"]
        path = folder / "checkpoint.json"
        path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    async with server(*engineering) as (_, call):
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
        check = await call(CONTROLLER, action="validate", checkpoint=checkpoint)
        require(check["validated"], "detached validation")
        resumed = await call(CONTROLLER, action="restore", checkpoint=checkpoint)
        final = await call(
            CONTROLLER, action="run", state_sha256=resumed["state_sha256"], scans=[{}, {"X0": False}]
        )
        require(
            final["cycles_completed"] == 3 and not final["position_state"]["pulse_jogs"],
            "resume and release",
        )
        return dict(version=version, mode=explanation["mode"], resumed_cycles=final["cycles_completed"])


async def check_dt(folder):
    options = (
        "--simulate --cpu --read-dt 100:131 --write-dt 100:101 --axis-family FP-XH --contacts R1".split()
    )
    async with server("fpwin_mcp.mewtocol", *options, "--backup-dir", str(folder)) as (_, call):
        status = await call("get_mewtocol_status")
        require(status["mode"] == "simulation", "isolated peer")
        key = (await call("backup_mewtocol_dt", start=100, count=32))["backup_id"]
        trial = await call("rehearse_mewtocol_restore", backup_id=key)
        require(trial["simulation_verified"] and not trial["hardware_access"], "rehearsal")
        plan = await call("preview_mewtocol_write", start=100, values=[65534, 65535])
        write = await call(
            "apply_mewtocol_write", plan_id=plan["plan_id"], start=100, values=plan["values"]
        )
        require(write["verified"], "simulated write")
        changed = await call("compare_mewtocol_dt_backup", backup_id=key)
        require(changed["differences"] == 2, "changed words")
        trigger = await call(
            "monitor_mewtocol_points",
            points=["R1", "DT100"],
            samples=5,
            interval_ms=100,
            stop_when={"R1": False, "DT100": 65534},
            post_samples=1,
        )
        require(trigger["trigger"]["sample"] == 1 and len(trigger["samples"]) == 2, "bounded sampling")
        sample = await call("monitor_axis_status", position_dt=100, busy="R1")
        require(sample["samples"][0]["position"] == -2, "signed mirror")
        restore = await call("preview_mewtocol_restore", backup_id=key, start=100, count=2)
        result = await call(
            "apply_mewtocol_write", plan_id=restore["plan_id"], start=100, values=restore["values"]
        )
        require(result["restored"] and result["restored_range"] == [100, 101], "restore")
        live = await call("compare_mewtocol_dt_backup", backup_id=key)
        require(live["match"], "complete comparison")
        return dict(
            simulation_only=True,
            words=live["count"],
            differences=live["differences"],
            signed_position=-2,
        )


async def main():
    with TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        print(json.dumps(dict(engineering=await check_pulse(root), dt=await check_dt(root)), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
