"""Exercise the GR7 virtual clock, data instructions and parallel networks through stdio."""

import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .verify_v021 import MODELS, require, server
else:
    from verify_v021 import MODELS, require, server


def sample(model="FP0R16"):
    def operation(no, *args):
        return dict(stages=["X0"], outputs=[dict(function=f"F{no}", operands=list(args))])

    data = [
        operation(0, "K12", "DT7000"),
        operation(1, "K25", "DT7002"),
        operation(2, "DT7000", "DT7004"),
        operation(3, "DT7002", "DT7006"),
        operation(17, "DT7004"),
        operation(21, "K9", "DT7002"),
        operation(26, "K4", "DT7002"),
        operation(32, "DT7000", "K5", "DT7008"),
        operation(34, "DT7000", "K3", "DT7009"),
        operation(37, "DT7009"),
        operation(38, "DT7002"),
        operation(65, "DT7000", "HFF", "DT7010"),
        operation(66, "DT7000", "H3", "DT7011"),
        operation(67, "DT7000", "H5", "DT7012"),
        operation(68, "DT7000", "H5", "DT7013"),
        operation(84, "DT7010"),
        operation(85, "DT7011"),
        operation(86, "DT7002"),
        operation(87, "DT7010"),
        operation(88, "DT7002"),
    ]
    real = [
        operation(326, "DT7002", "DT7020"),
        operation(326, "DT7006", "DT7022"),
        operation(311, "DT7020", "DT7022", "DT7024"),
        operation(312, "DT7020", "DT7022", "DT7026"),
        operation(313, "DT7024", "DT7020", "DT7028"),
        operation(328, "DT7028", "DT7030"),
        operation(332, "DT7028", "DT7032"),
    ]
    timing = [
        dict(stages=["X1"], outputs=[dict(mode=mode, timer=f"T{i}", preset="K2")])
        for i, mode in enumerate(["TMR", "TMX", "TMY"])
    ] + [dict(stages=[f"T{i}"], outputs=[dict(coil=f"R{i}")]) for i in range(3)]
    branches = [
        dict(stages=[[["X2"], ["X3"]]], outputs=[dict(coil="R4")]),
        dict(stages=["X0", [["X2", "/X4"], ["X3", "X5"]], "X1"], outputs=[dict(coil="R5")]),
        dict(stages=["X0", [["X2"], ["X3"], ["X4"]]], outputs=[dict(coil="R6")]),
        dict(stages=["X1"], outputs=[dict(coil="R7"), dict(coil="R8")]),
    ]
    return dict(
        model=model,
        programs=[
            dict(name=name, networks=nets)
            for name, nets in (
                ("DataOps", data),
                ("RealOps", real),
                ("Timers", timing),
                ("Branches", branches),
            )
        ],
    )


def inputs():
    return dict(
        bit_values={f"X{i}": i < 3 for i in range(6)},
        dt_values={},
        scans=[{}, {}, {}, {}, {"X1": False}],
        elapsed_ms=[10, 10, 180, 1800, 20],
        points=[
            "T0",
            "T1",
            "T2",
            "R0",
            "R1",
            "R2",
            "R4",
            "R5",
            "R6",
            "R7",
            "R8",
            "DT7002",
            "DT7004",
            "DT7008",
            "DT7009",
            "DT7010",
            "DT7011",
            "DT7012",
            "DT7013",
            "DT7030",
            "DT7032",
        ],
    )


async def verify(folder, write, all_models=False):
    if write:
        folder.mkdir(exist_ok=False, parents=True)
    opts = ["--output", str(folder / "copies")] if write else ["--read-only"]
    async with server("fpwin_mcp", "--root", str(folder), *opts) as (version, call):
        spec = sample()
        plan = await call("inspect_new_gr7_project", spec=spec)
        result = await call("trace_gr7_program", view="watch", spec=spec, **inputs())
        status = [[r["values"][f"R{i}"] for i in range(3)] for r in result["items"]]
        require(
            status == [[False] * 3, [True, False, False], [True, True, False], [True] * 3, [False] * 3],
            "timers",
        )
        first = result["items"][0]["values"]
        require(
            [first[f"DT{i}"] for i in (7002, 7004, 7008, 7009, 7010, 7011, 7012, 7013, 7030, 7032)]
            == [29, -3073, 2, 35, 13, -15, 9, -10, 1, 2],
            "registers",
        )
        require(all(first[f"R{i}"] for i in (4, 5, 6, 7, 8)), "branches")
        tool = "simulate_gr7_controller"
        args = inputs()
        loaded = await call(
            tool,
            action="load",
            spec=spec,
            bit_values=args.pop("bit_values"),
            dt_values=args.pop("dt_values"),
        )
        paused = await call(
            tool,
            action="run",
            state_sha256=loaded["state_sha256"],
            **args,
            stop_when={"T1": True, "DT7002": 29},
        )
        require(
            paused["breakpoint_hit"]
            and paused["cycles_completed"] == 3
            and paused["elapsed_total_ms"] == 200,
            "breakpoint",
        )
        replay = await call(tool, action="trace", limit=1)
        require(
            replay["replay"]
            and replay["state_sha256"] == paused["state_sha256"]
            and replay["final_dt"] == paused["final_dt"],
            "replay",
        )
        tick = await call(tool, action="step", elapsed_ms=[1800], state_sha256=paused["state_sha256"])
        require(tick["final_bits"]["T2"] and tick["cycles_completed"] == 4, "resume")
        image = await call(tool, action="readback")
        require(
            image["matching_except_timestamps"] and image["image"]["timer_state"] == tick["timer_state"],
            "readback",
        )
        reset = await call(tool, action="reset", state_sha256=tick["state_sha256"])
        unloaded = await call(tool, action="unload", state_sha256=reset["state_sha256"])
        require(not unloaded["loaded"] and reset["cycles_completed"] == 0, "unload")
        resumed = await call(tool, action="load", spec=image["spec"], **image["image"])
        continued = await call(
            tool,
            action="step",
            state_sha256=resumed["state_sha256"],
            scans=[{"X1": False}],
            elapsed_ms=[20],
        )
        require(
            all(
                continued[k] == result[k]
                for k in ("final_bits", "final_dt", "timer_state", "edge_memory")
            ),
            "restore",
        )
        await call(tool, action="unload", state_sha256=continued["state_sha256"])
        report = dict(
            version=version,
            steps=plan["steps"],
            networks=plan["networks"],
            status=status,
            stopped_at=paused["cycles_completed"],
            replayed_events=replay["total"],
            resumed_at=tick["cycles_completed"],
            restored=True,
            source="spec",
            file_written=False,
            connected_to_plc=False,
            started_ide=False,
        )
        models = {}
        for model in MODELS if all_models else (spec["model"],):
            current = sample(model)
            preview = await call("inspect_new_gr7_project", spec=current)
            require((preview["networks"], preview["steps"]) == (37, 245), model)
            models[model] = dict(steps=preview["steps"], file_written=False)
            if not write:
                continue
            saved = await call(
                "create_gr7_project",
                spec=current,
                plan_sha256=preview["plan_sha256"],
                name="LogicLab_" + model if all_models else "LogicLab",
            )
            await call("open_project", path=saved["path"])
            disk = await call("trace_gr7_program", view="watch", **inputs())
            require(
                all(
                    disk[k] == result[k]
                    for k in ("items", "final_bits", "final_dt", "timer_state", "edge_memory")
                ),
                "readback",
            )
            info = await call("get_gr7_program", include_spec=True)
            require(
                info["matching_except_timestamps"] and info["spec"]["model"] == model, "roundtrip spec"
            )
            models[model].update(file_written=True, sha256=saved["sha256"], matched=True)
            if not all_models:
                report.update(models[model])
        report.update(models=models, file_written=write)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all-models", action="store_true", help="Check all six GR7 layouts")
    parser.add_argument(
        "--write-fpx", type=Path, help="New empty test directory for the optional real file"
    )
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        output = args.write_fpx
        print(
            json.dumps(
                asyncio.run(verify((output or Path(tmp)).resolve(), bool(output), args.all_models)),
                indent=2,
            )
        )
