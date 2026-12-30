"""Check FP-XH positioning and the explicit TMX K0 assumption through offline MCP."""

import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .verify_v021 import require, server
else:
    from verify_v021 import require, server


def lab(preset="K0"):
    def f(bit, num, *args):
        return dict(stages=[bit], outputs=[dict(function=f"F{num}", operands=list(args))])

    return dict(
        model="FP_XH_T",
        programs=[
            dict(
                name="LabMotion",
                networks=[
                    f("X0", 385, "H301", "DT10", "K2", "K2"),
                    f("X1", 384, "H301", "K2", "K2", "DT20"),
                    f("X2", 385, "H102", "DT30", "K2", "K16"),
                    f("X3", 385, "H3", "DT40", "K2", "K4"),
                    f("X4", 385, "H3", "DT42", "K2", "K6"),
                    f("X5", 380, "H0", "K1", "K0"),
                    f("X6", 381, "H1", "K0"),
                    f("X7", 382, "K2"),
                    dict(stages=["X8"], outputs=[dict(timer="T1", mode="TMX", preset=preset)]),
                    dict(stages=["T1"], outputs=[dict(coil="R1")]),
                    {},
                ],
            )
        ],
    )


def initial():
    coords = {f"PM{ch}.1.{i}": 0 for ch in range(3) for i in (2, 3)}
    return dict(
        bit_values={f"X{i}": True for i in range(9)},
        dt_values=dict(DT10=-2, DT11=-1, DT30=500, DT31=0, DT40=1000, DT41=0, DT42=5, DT43=0),
        position_state=dict(mode="linear", words=coords),
        zero_timer_mode="immediate",
    )


def frames():
    return dict(
        scans=[{}, dict(X0=False, X8=False), dict(X5=False, X6=False), {}],
        elapsed_ms=[0, 3, 3, 2],
        position_inputs=[{}, {"PM2.1.2": 27, "PM2.1.3": 0}, {}, {}],
        points=["PM0.1.2", "PM1.1.2", "PM2.1.2", "DT20", "DT21", "T1", "R1"],
    )


async def verify(folder, write=False):
    if write:
        folder.mkdir(exist_ok=False, parents=True)
    opts = ["--output", str(folder / "copies")] if write else ["--read-only"]
    async with server("fpwin_mcp", "--root", str(folder), *opts) as (version, call):
        spec = lab()
        plan = await call("inspect_new_gr7_project", spec=spec)
        require(plan["steps"] == 82, "FP-XH step count")
        table = await call("trace_gr7_program", spec=spec, view="positioning", limit=1)
        require(len(table["items"][0]["tables"]) == 20, "tables")
        sites = await call(
            "trace_gr7_program", spec=spec, view="position_sites", include_conditions=True
        )
        require(
            sites["total"] == 8 and all(s.get("local_condition") for s in sites["items"]),
            "position networks",
        )
        strict = await call("trace_gr7_program", spec=spec, view="blockers")
        require(strict["by_mnemonic"] == {"TMX": 1}, "K0 default")
        req = await call(
            "trace_gr7_program", spec=spec, view="requirements", zero_timer_mode="immediate"
        )
        require(req["modeled"]["F385"] == 4, "PM write sites")
        watch = await call("trace_gr7_program", spec=spec, view="watch", **initial(), **frames())
        values = [list(r["values"][k] for k in frames()["points"]) for r in watch["items"]]
        require(
            values
            == [
                [0, 0, 0, -2, -1, True, True],
                [3, 1, 27, -2, -1, False, False],
                [5, 3, 27, -2, -1, False, False],
                [5, 3, 27, -2, -1, False, False],
            ],
            "position, jog, external home coordinate, signed DT, timer",
        )
        ctl = "simulate_gr7_controller"
        state = await call(ctl, action="load", spec=spec, **initial())
        stop = await call(
            ctl, action="run", state_sha256=state["state_sha256"], stop_when={"PM0.1.2": 5}, **frames()
        )
        require(stop["breakpoint_hit"] and stop["cycles"] == 3, "position breakpoint")
        replay = await call(ctl, action="trace")
        require(replay["position_state"] == stop["position_state"], "motion replay")
        require(replay["timer_state"] == stop["timer_state"], "K0 replay")
        result = dict(
            version=version,
            steps=plan["steps"],
            strict_blockers=strict["by_mnemonic"],
            modeled=req["modeled"],
            points=frames()["points"],
            values=values,
            events=watch["position_events"],
            zero_timer_mode=watch["zero_timer_mode"],
            breakpoint_cycle=stop["cycles"],
            hardware_access=False,
            live_verified=False,
        )
        if write:
            project = await call(
                "create_gr7_project", spec=spec, name="Motion", plan_sha256=plan["plan_sha256"]
            )
            await call("open_project", path=project["path"])
            saved = await call("trace_gr7_program", view="watch", **initial(), **frames())
            require(saved["items"] == watch["items"], "FPX readback")
            result.update(path=project["path"], sha256=project["sha256"])
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-fpx", type=Path, help="New directory for the synthetic project")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        folder = (args.write_fpx or Path(tmp)).resolve()
        print(json.dumps(asyncio.run(verify(folder, bool(args.write_fpx))), indent=2))
