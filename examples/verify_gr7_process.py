"""Check a synthetic GR7 step ladder via stdio. Only --write-fpx creates files."""

import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .verify_v021 import MODELS, require, server
else:
    from verify_v021 import MODELS, require, server


def sample(model="FP_XH_T"):
    return dict(
        model=model,
        programs=[
            dict(
                name="LabMain",
                networks=[
                    dict(stages=["X0"], next_process=12),
                    dict(stages=["X1", {"not": True}], outputs=[dict(coil="R50", mode="ALT")]),
                    dict(stages=["X6"], clear_processes=[12, 13]),
                    dict(process=12, coil="R12"),
                    dict(stages=["X2"], next_process=13),
                    dict(process=13, coil="R13"),
                    dict(end_processes=True),
                    {},
                ],
            )
        ],
    )


def subroutine_sample(model="FP_XH_T"):
    return dict(
        model=model,
        programs=[
            dict(
                name="LabCall",
                networks=[
                    dict(stages=["X0"], call=5),
                    dict(contacts=["R1"], coil="R2"),
                    dict(end_main=True),
                    dict(sub=5),
                    dict(stages=["R9010"], outputs=[dict(function="F0", operands=["K3", "DT310"])]),
                    dict(label=7),
                    dict(stages=["X1"], outputs=[dict(function="F35", operands=["DT11"])]),
                    dict(stages=["R9010"], loop=7, counter="DT310"),
                    dict(stages=["X1"], outputs=[dict(coil="R1")]),
                    {"return": True},
                    {},
                ],
            )
        ],
    )


def inputs():
    return dict(
        bit_values=dict(R12=False, R13=False, R50=False, X0=False, X1=True, X2=False, X6=False),
        edge_memory={"1/2/2": False},
        scans=[
            {},
            dict(X0=True, X1=False),
            dict(X0=False, X2=True),
            dict(X1=True),
            dict(X6=True, X1=False),
            {},
        ],
        points=["R12", "R13", "R50"],
    )


def edits():
    return [dict(operation="step_map", mapping=[dict(before=12, after=13), dict(before=13, after=12)])]


async def verify(folder, write=False, all_models=False):
    if write:
        folder.mkdir(exist_ok=False, parents=True)
    opts = ["--output", str(folder / "copies")] if write else ["--read-only"]
    async with server("fpwin_mcp", "--root", str(folder), *opts) as (version, call):
        models = {}
        for model in MODELS if all_models else ["FP_XH_T"]:
            spec = sample(model)
            preview = await call("inspect_new_gr7_project", spec=spec)
            require((preview["steps"], preview["reachable"]) == (28, 2), "step count")
            route = await call("trace_gr7_program", spec=spec, view="processes", process=13)
            require(route["shortest_path"] == ["1/1/1", "1/5/1"], "process path")
            expect = await call("trace_gr7_program", spec=spec, view="watch", **inputs())
            values = [[int(x["values"][k]) for k in inputs()["points"]] for x in expect["items"]]
            require(
                values == [[0, 0, 0], [1, 0, 1], [1, 1, 1], [0, 1, 1], [0, 1, 0], [0, 0, 0]], "six scans"
            )
            stats = dict(steps=preview["steps"], scans=len(values), file_written=False)
            models[model] = stats
            branches = subroutine_sample(model)
            plan = await call("inspect_new_gr7_project", spec=branches)
            require(plan["branches"]["loops"] == plan["branches"]["calls"] == 1, "control region")
            case = dict(
                view="watch",
                bit_values={"X0": True, "X1": True, "R1": False},
                dt_values={"DT310": 0, "DT11": 0},
                scans=[{}, dict(X0=False, X1=False)],
                points=["DT11", "DT310", "R2"],
            )
            watched = await call("trace_gr7_program", spec=branches, **case)
            isolated = await call(
                "trace_gr7_program",
                spec=branches,
                programs=["#1"],
                subroutine=5,
                bit_values={"X1": True},
                dt_values={"DT11": 0},
            )
            require(
                isolated["isolated"]
                and isolated["items"][-1]["isolated_return"]
                and isolated["final_dt"]["DT11"] == 3
                and "R2" not in isolated["final_bits"],
                "isolated SUB",
            )
            require(
                [e["values"] for e in watched["items"]] == [{"DT11": 3, "DT310": 0, "R2": True}] * 2,
                "LOOP and RET",
            )
            stats["call_steps"] = plan["steps"]
            check = await call(
                "inspect_gr7_batch",
                spec=spec,
                edits=edits(),
                after_edge_memory=inputs()["edge_memory"],
                **inputs(),
            )
            require(check["comparison"]["total"] == 0, "output changes")
            if not write:
                continue
            sub = await call(
                "create_gr7_project",
                spec=branches,
                name=f"Call_{model}",
                plan_sha256=plan["plan_sha256"],
            )
            await call("open_project", path=sub["path"])
            actual = await call("trace_gr7_program", **case)
            require(actual["items"] == watched["items"], "CALL file trace")
            require(
                (await call("get_gr7_program", include_spec=True))["matching_except_timestamps"],
                "CALL file spec",
            )
            stats["call_sha256"] = sub["sha256"]
            created = await call(
                "create_gr7_project", spec=spec, name=f"Step_{model}", plan_sha256=preview["plan_sha256"]
            )
            await call("open_project", path=created["path"])
            inspected = await call("inspect_gr7_batch", edits=edits())
            await call(
                "edit_gr7_batch",
                edits=edits(),
                expected_sha256=created["sha256"],
                batch_sha256=inspected["batch_sha256"],
            )
            delta = await call("preview_changes")
            new = await call("save_project", name=f"Remap_{model}", diff_sha256=delta["diff_sha256"])
            await call("open_project", path=new["path"])
            saved = await call("get_gr7_program", include_spec=True, include_control=True)
            require(
                saved["matching_except_timestamps"] and saved["step_ladder"]["reachable"] == 2,
                "file round trip",
            )
            require(saved["spec"]["programs"][0]["networks"][0]["next_process"] == 13, "renumber")
            out = await call("trace_gr7_program", view="watch", **inputs())
            require(
                [x["values"] for x in out["items"]] == [x["values"] for x in expect["items"]],
                "saved scans",
            )
            stats.update(
                file_written=True, original_sha256=created["sha256"], copy_sha256=saved["sha256"]
            )
        return dict(version=version, models=models, hardware_access=False, started_ide=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all-models", action="store_true")
    parser.add_argument("--write-fpx", type=Path, help="New directory for synthetic copies only")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(
            json.dumps(
                asyncio.run(
                    verify(
                        (args.write_fpx or Path(tmp)).resolve(), bool(args.write_fpx), args.all_models
                    )
                ),
                indent=2,
            )
        )
