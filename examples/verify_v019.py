"""Rebuild the GR7 program body and create four Pro7 copies over stdio. No PLC or IDE."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
TARGET = "FP0H 32k C32ET/EP"
EXPECTED = (
    "0a5e5dc5f6c02880389d45846100e9d32082304c0a7bee144e619dac8dd4682c",
    "b48df00f3ca9495ececf228406e7f1fe44538d6222cb2e6a545a27be909de21b",
)


async def write_fpx(call, networks, body):
    """Recreate Process.fpx in the output folder with a locally installed file backend."""
    demo = HERE.parent / "demo"
    source = demo / "Parallel.fpx"
    original = source.read_bytes()
    reference = (demo / "Process.fpx").read_bytes()
    status = await call("get_gr7_native_status")
    if not status["available"]:
        raise RuntimeError("No compatible local FPX backend. Omit --write-fpx for standalone PB checks.")
    await call("open_project", path=str(source))
    before = await call("get_gr7_program")
    await call(
        "splice_gr7_networks",
        name="PB1",
        number=1,
        remove_count=before["programs"][0]["networks"],
        networks=networks,
        expected_sha256=before["sha256"],
    )
    diff = await call("preview_changes")
    if diff["changed_sections"] != [3, 40]:
        raise RuntimeError("Unexpected changes outside the program and drawing sections")
    saved = await call("save_project", name="Process", diff_sha256=diff["diff_sha256"])
    verified = await call("verify_saved_project", path=saved["path"])
    await call("open_project", path=saved["path"])
    result = await call("inspect_gr7_program_body", name="PB1", include_bytes=True)
    binary = Path(saved["path"]).read_bytes()
    # Ignore only GR7's 18-byte last-save timestamp in the file header.
    if not (
        all(verified[k] for k in ("same_binary", "same_program", "same_address_comments"))
        and source.read_bytes() == original
        and result["body"] == body
        and binary[:380] == reference[:380]
        and binary[398:] == reference[398:]
    ):
        raise RuntimeError("GR7 file did not match the verified demo")
    return dict(backend=status["backend"], verified=True, path=saved["path"])


async def run(output, *, native=False):
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    args = ["-B", "-X", "utf8", "-m", "fpwin_mcp", "--root", str(output), "--output", str(output)]
    if native:
        args.extend(["--root", str(HERE.parent / "demo")])
    cfg = StdioServerParameters(command=sys.executable, args=args, cwd=HERE.parent)
    async with stdio_client(cfg) as streams, ClientSession(*streams) as session:
        version = (await session.initialize()).serverInfo.version

        async def call(tool, **args):
            reply = await session.call_tool(tool, args)
            if reply.isError:
                raise RuntimeError(f"{tool} failed: {reply.content[0].text}")
            return reply.structuredContent

        networks = json.loads((HERE / "process.json").read_text(encoding="utf8"))
        pb = await call("inspect_gr7_program_body", networks=networks, include_bytes=True)
        decoded = await call("inspect_gr7_program_body", body=pb["body"])
        instructions = await call(
            "inspect_gr7_program_body", body=pb["body"], number=1, view="instructions", include_flow=True
        )
        outputs = instructions["flow"]["outputs"]
        if not (
            decoded["reassembled"]
            and decoded["steps"] == 47
            and instructions["instructions_reassembled"]
            and instructions["total"] == 18
            and [v["offset"] for v in outputs] == [23, 28, 33, 41]
            and [v["condition"] for v in outputs] == [22, 27, 27, 18]
            and [v["start_step"] for v in decoded["items"]] == [0, 44, 47]
            and (decoded["code_sha256"], decoded["drawing_sha256"]) == EXPECTED
        ):
            raise RuntimeError("GR7 program or drawing does not match the IDE reference")
        fpx = await write_fpx(call, networks, pb["body"]) if native else None

        async def reopen(saved, model):
            review = await call("verify_saved_project", path=saved["path"])
            project = await call("open_project", path=saved["path"])
            chart = await call("get_sfc_chart", name="InspectCycle")
            if not (
                all(
                    review[k]
                    for k in ("same_binary", "same_objects", "same_configuration", "same_libraries")
                )
                and project["plc"] == model
                and project["sha256"] == saved["sha256"]
                and project["tasks"] == {"Programs": ["TraceCycle", "InspectCycle"]}
                and chart["resolved_conditions"] == 7
            ):
                raise RuntimeError(f"Invalid Pro7 copy for {model}")
            return {k: project[k] for k in ("sha256", "plc", "version", "tasks")}

        spec = json.loads((HERE / "sequence.json").read_text(encoding="utf8"))
        plan = await call("inspect_new_pro7_project", spec=spec)
        created = await call(
            "create_pro7_project", name="Sequence", spec=spec, plan_sha256=plan["plan_sha256"]
        )
        first = await reopen(created, "FP0R 32k T32")
        migration = await call("inspect_plc_migration", target_model=TARGET)
        if not migration["can_save"] or migration["non_default_fields"] or migration["uses_template"]:
            raise RuntimeError("Unexpected migration plan")
        moved = await call(
            "save_plc_migration",
            name="Converted",
            target_model=TARGET,
            plan_sha256=migration["plan_sha256"],
        )
        second = await reopen(moved, TARGET)
        profiles = json.loads((HERE / "serial.json").read_text(encoding="utf8"))
        ports = profiles["FP0H_T"]
        serial_spec = spec | dict(model="FP0H_T", version="7.7.5.0", serial=ports)
        preview = await call("inspect_new_pro7_project", spec=serial_spec)
        saved = await call(
            "create_pro7_project", name="Serial", spec=serial_spec, plan_sha256=preview["plan_sha256"]
        )
        serial_project = await reopen(saved, "FP0H 32k C32T/P")
        current = (await call("get_plc_serial_ports"))["ports"]
        for port, fields in ports.items():
            if any(current[port][k]["value"] != v for k, v in fields.items()):
                raise RuntimeError(f"Serial settings did not round-trip on {port}")
        settings = json.loads((HERE / "ethernet.json").read_text(encoding="utf8"))
        preview = await call("inspect_new_pro7_project", spec=settings)
        saved = await call(
            "create_pro7_project", name="Ethernet", spec=settings, plan_sha256=preview["plan_sha256"]
        )
        check = await call("verify_saved_project", path=saved["path"])
        opened = await call("open_project", path=saved["path"])
        if not (
            opened["plc"] == TARGET
            and opened["sha256"] == saved["sha256"]
            and check["same_binary"]
            and check["same_configuration"]
            and not preview["interrupt_warnings"]
            and opened["tasks"] == {x["task"]: [x["program"]] for x in settings["bindings"]}
        ):
            raise RuntimeError("The FP0H ET input and task example changed")
        for group, fields in settings["ethernet"].items():
            net = await call("get_plc_ethernet", group=group)
            if (
                net["warnings"]
                or net["advisories"]
                or any(net["settings"][k]["value"] != v for k, v in fields.items())
            ):
                raise RuntimeError(f"Ethernet group {group} did not round-trip")
        return dict(
            version=version,
            verified=True,
            compiled=False,
            projects=dict(
                Sequence=first,
                Converted=second,
                Serial=serial_project,
                Ethernet={k: opened[k] for k in ("sha256", "plc", "version", "tasks")},
            ),
            ethernet_verified=True,
            serial_verified=True,
            gr7_steps=decoded["steps"],
            gr7_first_network_instructions=instructions["total"],
            gr7_first_network_outputs=len(outputs),
            gr7_body_verified=decoded["reassembled"],
            gr7_file=fpx,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", required=True, type=Path, help="New directory for the synthetic projects"
    )
    parser.add_argument(
        "--write-fpx",
        action="store_true",
        help="Also create Process.fpx using a local Panasonic backend",
    )
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.output, native=args.write_fpx)), indent=2, ensure_ascii=False))
