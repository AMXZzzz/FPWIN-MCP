"""Exercise offline tools through MCP stdio using only generated data and the public demo."""

import argparse
import asyncio
import base64
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
HEADER = """BEGIN_OBJECT PROJECT
Name=Offline
Version=7.7.5.0
BEGIN_OBJECT EM_PLCTYPE
PlcType=FP-XH_ET,32k
END_OBJECT EM_PLCTYPE
END_OBJECT PROJECT
"""
MODELS = ("FP0R_C32CTT23", "FP_XH_T", "FP0R16", "FP0R_C32", "FP0R_T32", "FP0R_F32")


@asynccontextmanager
async def server(module, *args):
    params = StdioServerParameters(
        command=sys.executable, args=["-B", "-X", "utf8", "-m", module, *args], cwd=ROOT
    )
    async with stdio_client(params) as io, ClientSession(*io) as session:
        init = await session.initialize()

        async def call(tool, **kwargs):
            reply = await session.call_tool(tool, kwargs)
            if reply.isError or reply.structuredContent is None:
                raise RuntimeError(f"{tool}: {reply.content}")
            return reply.structuredContent

        yield init.serverInfo.version, call


def require(ok, label):
    if not ok:
        raise RuntimeError(f"Unexpected result: {label}")


def count_edits():
    edits = [
        dict(operation="program", action="rename", name="PB1", new_name="Inputs"),
        dict(
            operation="splice",
            name="Inputs",
            number=1,
            remove_count=1,
            networks=[dict(stages=["X0", dict(edge="DF")], outputs=[dict(coil="R0")])],
        ),
        dict(
            operation="program",
            action="add",
            name="Counter",
            networks=[dict(stages=["R0"], outputs=[dict(function="F36", operands=["DT10"])])],
        ),
    ]
    return edits


async def check_watch(call, **args):
    report = await call("trace_gr7_program", view="watch", points=["X0", "R0", "DT10", "DT11"], **args)
    rows = report["items"]
    require([r["values"]["R0"] for r in rows] == [True, False, False, True], "edge pulses")
    require([r["writes"]["DT11"] for r in rows] == [1, 0, 0, 1], "double-word writes")
    counts = [r["values"]["DT11"] * 65536 + (r["values"]["DT10"] & 65535) for r in rows]
    require(counts == [65536, 65536, 65536, 65537] and not report["hardware_access"], "scan counts")
    return counts


def wide_edits():
    instructions = [
        ("F11", ["K3", "DT20", "DT22"]),
        ("F30", ["DT20", "K11", "DT30"]),
        ("F31", ["DT30", "K65536", "DT34"]),
        ("F33", ["DT34", "K5", "DT40"]),
        ("F39", ["DT10", "K2", "DT10"]),
    ]
    networks = [
        dict(stages=["R0"], outputs=[dict(function=op, operands=args)]) for op, args in instructions
    ]
    return [dict(operation="splice", name="Counter", number=1, remove_count=1, networks=networks)]


async def compare_wide(call, **inputs):
    plan = await call(
        "inspect_gr7_batch",
        edits=wide_edits(),
        points=["R0", "DT10", "DT11"],
        after_edge_memory={"1/1/1": False},
        **inputs,
    )
    changes = plan["comparison"]
    require(changes["value_change_cycles"] == 4 and changes["first_difference"] == 1, "batch impact")
    require(changes["items"][0]["values"]["DT10"] == {"before": 0, "after": -2}, "first low word")
    require(not plan["staged"] and not plan["saved"] and not plan["hardware_access"], "preview only")
    return plan


async def check_wide(call, **inputs):
    result = await call("trace_gr7_program", **inputs)
    final = result["final_dt"]
    require(
        [final[f"DT{i}"] for i in (10, 11, 20, 21, 22, 30, 31, 34, 35, 36, 37, 40, 41)]
        == [-4, 3, 3, 3, 3, 33, 0, 0, 33, 0, 0, -26215, 6],
        "wide arithmetic",
    )
    require([e["remainder"] for e in result["items"] if "remainder" in e] == [3, 3], "F33 remainder")
    return final


async def run():
    with TemporaryDirectory(prefix="fpwin-check-") as d:
        folder = Path(d).resolve()
        (folder / "Config.asc").write_text(HEADER, encoding="utf-16")
        reference = (ROOT / "demo/Reference.asc").read_bytes()
        (folder / "Reference.asc").write_bytes(reference)
        (folder / "Fragment.asc").write_bytes(reference[reference.index(b"FUNCTION_BLOCK") :])
        (folder / "Demo.pro").write_bytes((ROOT / "demo/Mixed.pro").read_bytes())
        async with server("fpwin_mcp", "--root", str(folder), "--read-only") as (version, call):
            fragment = await call("open_project", path="Fragment.asc")
            require(fragment["headerless"] and not fragment["editable"], "read-only IEC fragment")
            require(fragment["version"] is None and fragment["plc"] is None, "no inferred version")
            comparison = await call("compare_project", other_path="Reference.asc")
            require(not comparison["differences"] and comparison["shared"] == 2, "fragment vs original")
            await call("open_project", path="Config.asc")
            config = await call("inspect_project_structure", view="configuration")
            require(config["total"] == 2 and config["items"][1]["parent_id"] == 1, "ASC")
            await call("open_project", path="Demo.pro")
            tables = await call("inspect_project_structure", view="container")
            require(not tables["issues"] and len(tables["verified_indexes"]) == 3, "Pro7 indexes")
            strings = await call("inspect_project_structure", view="container_strings", name="Program_1")
            source = (folder / "Demo.pro").read_bytes()
            row = strings["items"][0]
            pos = row["byte_offset"]
            require(
                strings["header_hex"] == source[:16].hex()
                and source[pos : pos + row["byte_length"]].decode(row["encoding"]) == "Program_1",
                "live names",
            )
            eth = await call("get_plc_ethernet", group="all")
            require(eth["total"] > 0 and eth["editable"] == 0, "Ethernet")
            csv = await call("export_variable_csv", name="GVL", dialect="pro7")
            require(base64.b64decode(csv["file_base64"]).decode("utf-16") == csv["csv_text"], "CSV")
            row = 'VAR_GLOBAL;Check21;%MW5.101;DT101;INT;7;"CSV,测试"\r\n'
            plan = await call("inspect_pro7_variables", owner="GVL", variables_csv=row, add_missing=True)
            require(plan["added"][0]["comment"] == "CSV,测试", "GVL preview")
            nets = [
                {"stages": ["X0", [["R0"], ["/R1"]]], "outputs": [{"coil": "R2"}]},
                {"stages": ["R2"], "outputs": [{"function": "F22", "operands": ["DT10", "K1", "DT11"]}]},
                {
                    "stages": [{"compare": ">", "bits": 16, "left": "DT11", "right": "DT10"}],
                    "outputs": [{"coil": "Y1"}],
                },
            ]
            models = {}
            for model in MODELS:
                spec = dict(model=model, programs=[dict(name="Test", networks=nets)])
                check = await call("inspect_new_gr7_project", spec=spec)
                require(not check["saved"], model)
                models[model] = check["profile_code"]
            require(len(set(models.values())) == len(MODELS), "unique profiles")
            entered = {"X0": True, "R0": False, "R1": False}
            trace = await call(
                "inspect_gr7_program_body",
                networks=nets,
                view="trace",
                bit_values=entered,
                dt_values={"DT10": 41},
            )
            require(trace["final_dt"]["DT11"] == 42, "DT trace")
            require(trace["final_bits"]["Y1"] and not trace["hardware_access"], "PB trace")
            edits = count_edits()
            project = await call("inspect_new_gr7_project", spec={}, edits=edits, body_name="Counter")
            require(project["matching_except_timestamps"] and project["reassembled"], "portable GR7")
            needs = await call("trace_gr7_program", spec=project["spec"], view="requirements")
            require(needs["inputs_by_kind"] == dict(bit_values=1, edge_memory=1, dt_values=2), "inputs")
            inputs = dict(
                spec=project["spec"],
                bit_values={},
                scans=[{"X0": True}, {}, {"X0": False}, {"X0": True}],
                dt_values={"DT10": -1, "DT11": 0},
                edge_memory={"1/1/1": False},
            )
            scans = await call("trace_gr7_program", **inputs)
            counts = await check_watch(call, **inputs)
            diff = await compare_wide(call, **inputs)
            wide = await call("inspect_new_gr7_project", spec=project["spec"], edits=wide_edits())
            await check_wide(call, **(inputs | dict(spec=wide["spec"])))
            require(scans["plan_sha256"] == project["plan_sha256"], "plan binding")
            require(
                scans["final_dt"] == {"DT10": 1, "DT11": 1} and not scans["hardware_access"],
                "edge count",
            )
    options = "--simulate --contacts R0 R1 --simulate-write-r R0 R1".split()
    async with server("fpwin_mcp.mewtocol", *options) as (_, call):
        changes = {"R0": False, "R1": True}
        plan = await call("preview_simulated_relays", changes=changes)
        applied = await call("apply_simulated_relays", plan_id=plan["plan_id"], changes=changes)
        read = await call("monitor_mewtocol_contacts", points=list(changes))
        require(applied["verified"] and not applied["live_verified"], "simulation")
        require(read["samples"][0]["values"] == changes, "simulated readback")
    return dict(
        version=version,
        models=models,
        asc_objects=config["total"],
        headerless_objects=comparison["shared"],
        gr7_batch_operations=project["batch"]["count"],
        gr7_cycles=scans["cycles"],
        gr7_final_words=scans["final_dt"],
        gr7_counts=counts,
        changed_cycles=diff["comparison"]["value_change_cycles"],
        container_object_offset=pos,
        tables=tables["total"],
        ethernet_fields=eth["total"],
        csv_preview=True,
        trace_output=trace["final_bits"]["Y1"],
        trace_dt=trace["final_dt"],
        simulated_relays=changes,
        connected_to_plc=False,
        started_ide=False,
    )


async def native_batches(directory):
    """Explicit opt-in. Only write synthetic projects to a new folder."""
    folder = directory.expanduser().resolve()
    folder.mkdir(exist_ok=False, parents=True)
    results = {}
    async with server("fpwin_mcp", "--root", str(folder), "--output", str(folder / "copies")) as (
        version,
        call,
    ):
        backend = await call("get_gr7_native_status")
        require(backend["creation_backend_available"], "full-file backend")
        for model in MODELS:
            base = {"model": model}
            edits = count_edits() + [
                dict(operation="comment", address="X0", comment="Trigger"),
                dict(operation="comment", address="R0", comment="Pulse"),
            ]
            original = await call("inspect_new_gr7_project", spec=base)
            edited = await call("inspect_new_gr7_project", spec=base, edits=edits, body_name="Counter")
            created = await call(
                "create_gr7_project",
                name="Base_" + model,
                spec=base,
                plan_sha256=original["plan_sha256"],
            )
            source = Path(created["path"])
            raw = source.read_bytes()
            await call("open_project", path=str(source))
            check = await call("inspect_gr7_batch", edits=edits)
            await call(
                "edit_gr7_batch",
                expected_sha256=created["sha256"],
                edits=edits,
                batch_sha256=check["batch_sha256"],
            )
            review = await call("preview_changes")
            saved = await call("save_project", name="Pulse_" + model, diff_sha256=review["diff_sha256"])
            checked = await call("verify_saved_project", path=saved["path"])
            require(
                all(checked[k] for k in ("same_binary", "same_program", "same_address_comments")), model
            )
            require(source.read_bytes() == raw, "original unchanged")
            await call("open_project", path=saved["path"])
            disk = await call("get_gr7_program", include_spec=True)
            require(
                disk["spec"] == edited["spec"] and disk["plan_sha256"] == edited["plan_sha256"],
                "spec roundtrip",
            )
            pb = await call("inspect_gr7_program_body", name="Counter")
            require(
                pb["code_sha256"] == edited["code_sha256"]
                and pb["drawing_sha256"] == edited["drawing_sha256"],
                "PB bytes",
            )
            inputs = dict(
                bit_values={},
                scans=[{"X0": True}, {}, {"X0": False}, {"X0": True}],
                dt_values={"DT10": -1, "DT11": 0},
                edge_memory={"1/1/1": False},
            )
            trace = await call("trace_gr7_program", **inputs)
            expected = await call("trace_gr7_program", spec=edited["spec"], **inputs)
            counts = await check_watch(call, **inputs)
            require(
                trace["items"] == expected["items"] and trace["final_dt"] == {"DT10": 1, "DT11": 1},
                "roundtrip scan",
            )
            pulse = Path(saved["path"])
            pulse_bytes = pulse.read_bytes()
            plan = await compare_wide(call, **inputs)
            require(plan["sha256"] == disk["sha256"], "batch source")
            await call(
                "edit_gr7_batch",
                expected_sha256=plan["sha256"],
                batch_sha256=plan["batch_sha256"],
                edits=wide_edits(),
            )
            review2 = await call("preview_changes")
            final = await call("save_project", name="Wide_" + model, diff_sha256=review2["diff_sha256"])
            check2 = await call("verify_saved_project", path=final["path"])
            require(
                all(check2[k] for k in ("same_binary", "same_program", "same_address_comments")),
                "wide copy",
            )
            require(
                pulse.read_bytes() == pulse_bytes and source.read_bytes() == raw, "both inputs unchanged"
            )
            await call("open_project", path=final["path"])
            wide_plan = await call(
                "inspect_new_gr7_project", spec=edited["spec"], edits=wide_edits(), body_name="Counter"
            )
            final_pb = await call("inspect_gr7_program_body", name="Counter")
            require(
                all(final_pb[k] == wide_plan[k] for k in ("code_sha256", "drawing_sha256")),
                "wide program body",
            )
            final_words = await check_wide(call, **inputs)
            results[model] = dict(
                wide_sha256=final["sha256"],
                wide_steps=wide_plan["steps"],
                wide_final_words=final_words,
                changed_cycles=plan["comparison"]["value_change_cycles"],
                sha256=disk["sha256"],
                steps=edited["steps"],
                verified=True,
                plan_sha256=disk["plan_sha256"],
                operations=len(edits),
                cycles=trace["cycles"],
                counts=counts,
                source_unchanged=True,
                code_and_drawing_match=True,
            )
    return dict(
        version=version,
        backend=backend["backend"],
        codec_version=backend.get("codec_version"),
        models=results,
        connected_to_plc=False,
        started_ide=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write-fpx",
        type=Path,
        help="Also create and reopen synthetic FPX copies in a new directory (requires local backend)",
    )
    args = parser.parse_args()
    report = asyncio.run(run())
    if args.write_fpx:
        report["native"] = asyncio.run(native_batches(args.write_fpx))
    print(json.dumps(report, indent=2, ensure_ascii=False))
