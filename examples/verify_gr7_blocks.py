"""Read a GR7 project via MCP. Round-trip every PB without writing any PLC or file."""

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def verify(path, profile=None):
    path = path.resolve(strict=True)
    if path.suffix.lower() != ".fpx":
        raise ValueError("Expected an unprotected .fpx file")
    args = ["-B", "-X", "utf8", "-m", "fpwin_mcp", "--root", str(path.parent), "--read-only"]
    if profile:
        args.extend(["--fpx-profile", str(profile.resolve(strict=True))])
    opts = StdioServerParameters(
        command=sys.executable, args=args, cwd=Path(__file__).resolve().parents[1]
    )
    with path.open("rb") as source:
        original = hashlib.file_digest(source, "sha256").hexdigest()
    async with stdio_client(opts) as streams, ClientSession(*streams) as session:
        version = (await session.initialize()).serverInfo.version

        async def call(tool, **kwargs):
            result = await session.call_tool(tool, kwargs)
            if result.isError:
                raise ValueError(f"{tool} failed: {result.content[0].text[:250]}")
            return result.structuredContent

        status = await call("get_gr7_native_status")
        if not status["available"]:
            raise ValueError("A supported file backend is required to open .fpx")
        await call("open_project", path=str(path))
        doc = await call("get_gr7_program", include_control=True)
        if doc["sha256"] != original:
            raise ValueError("Source changed before verification")
        readiness = await call("trace_gr7_program", view="coverage", limit=1)
        gaps = await call("trace_gr7_program", view="blockers", limit=1)
        results = []
        for program in doc["programs"]:
            key = program["object_id"]
            rows = []
            offset = 0
            while offset is not None:
                data = await call(
                    "inspect_gr7_program_body", name=f"#{key}", view="layouts", offset=offset, limit=32
                )
                rows.extend(data["items"])
                offset = data["next_offset"]
            if [row["number"] for row in rows] != list(range(1, program["networks"] + 1)):
                raise ValueError("Incomplete network list")
            missing = [row["number"] for row in rows if row["layout"] is None]
            ok = False
            if not missing:
                # Only cells and mnemonics are supplied. No original program words, PB or filename.
                rebuilt = await call(
                    "inspect_gr7_program_body", layouts=[row["layout"] for row in rows], limit=1
                )
                ok = (
                    data["reassembled"]
                    and rebuilt["reassembled"]
                    and rebuilt["steps"] == program["steps"]
                    and rebuilt["total"] == program["networks"]
                    and all(rebuilt[k] == data[k] for k in ("code_sha256", "drawing_sha256"))
                )
            results.append(
                dict(
                    object_id=key,
                    verified=ok,
                    steps=program["steps"],
                    networks=program["networks"],
                    with_steps=program["networks_with_steps"],
                    drawing_only=data["drawing_only"],
                    structural_networks=data["structural_networks"],
                    simple=data["simple_networks"],
                    layouts=data["layout_networks"],
                    instructions=sum(
                        len(row["layout"]["instructions"]) for row in rows if row["layout"]
                    ),
                    unsupported=missing,
                )
            )
    with path.open("rb") as source:
        same = original == hashlib.file_digest(source, "sha256").hexdigest()
    fields = (
        "steps",
        "networks",
        "with_steps",
        "drawing_only",
        "structural_networks",
        "simple",
        "layouts",
        "instructions",
    )
    totals = {k: sum(row[k] for row in results) for k in fields}
    if (totals["steps"], totals["networks"], totals["with_steps"]) != (
        doc["steps"],
        doc["total_networks"],
        doc["networks_with_steps"],
    ):
        raise ValueError("Project totals differ from paged PB totals")
    if (
        not any(row["unsupported"] for row in results)
        and totals["instructions"] != doc["instruction_count"]
    ):
        raise ValueError("Layout instruction counts differ from project totals")
    return dict(
        version=version,
        verified=same and bool(results) and all(result["verified"] for result in results),
        file_backend=status["backend"],
        unchanged=same,
        compiled=False,
        totals=totals,
        reassembled_including_processes=doc["reassembled_including_processes"],
        step_ladder=doc["step_ladder"],
        controls={
            family: sum(g["family"] == family and g["paired"] for g in doc["control"]["items"])
            for family in ("master", "subroutine", "loop")
        },
        simulation=dict(
            ready_blocks=readiness["ready_blocks"],
            issues=gaps["total"],
            by_category=gaps["by_category"],
            by_mnemonic=gaps["by_mnemonic"],
        ),
        programs=results,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--fpx-profile", type=Path)
    args = parser.parse_args()
    report = asyncio.run(verify(args.path, args.fpx_profile))
    print(json.dumps(report, indent=2))
    if not report["verified"]:
        raise SystemExit(1)
