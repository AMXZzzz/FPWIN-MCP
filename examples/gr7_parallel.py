"""Build a private profile or exercise two offline native ladder edits on a blank GR7 project."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fpwin_mcp.fpx_profile import prepare
from fpwin_mcp.gr7 import Gr7File

EXAMPLE = [
    {
        "operation": "parallel",
        "args": {
            "name": "#1",
            "number": 1,
            "stages": ["R0", [["R1", "/R2"], ["R3", "R4"], ["R5"]], "R6", [["R7"], ["R8"]]],
            "outputs": [
                {"coil": "R10", "contacts": ["R9"]},
                {"coil": "R11", "contacts": ["/RA"]},
                {"coil": "R12", "contacts": ["RB"]},
            ],
        },
    },
    {
        "operation": "parallel",
        "args": {
            "name": "#1",
            "number": 2,
            "stages": [[["R20", "R21"], ["R22", "/R23"]]],
            "outputs": [{"coil": "R24"}],
        },
    },
]


async def write_copy(source, profile, output, name):
    args = [
        "-I",
        "-X",
        "utf8",
        "-m",
        "fpwin_mcp",
        "--root",
        str(source.parent),
        "--output",
        str(output),
        "--fpx-profile",
        str(profile),
    ]
    opts = StdioServerParameters(command=sys.executable, args=args)
    async with stdio_client(opts) as streams, ClientSession(*streams) as session:
        await session.initialize()

        async def call(tool, **kwargs):
            result = await session.call_tool(tool, kwargs)
            if result.isError:
                raise ValueError(result.content[0].text)
            return result.structuredContent

        status = await call("get_gr7_native_status")
        if status["vendor_dll"]:
            raise ValueError("This demo requires a portable backend.")
        await call("open_project", path=str(source))
        doc = await call("get_gr7_program")
        if doc["steps"]:
            raise ValueError("The test project must be blank.")
        sha = doc["sha256"]
        for item in EXAMPLE:
            v = item["args"]
            net = await call("get_gr7_network", name=v["name"], number=v["number"])
            if net["series"] != {"contacts": [], "coil": ""}:
                raise ValueError("Expected an empty ordinary row.")
            staged = await call("set_gr7_parallel", expected_sha256=sha, **v)
            sha = staged["sha256"]
        changes = await call("preview_changes")
        summary = await call("get_gr7_program")
        if (
            changes["changed_sections"] != [3, 40]
            or summary["steps"] != 27
            or summary["reassembled_networks"] != 2
        ):
            raise ValueError("Unexpected program or section changes.")
        saved = await call("save_project", name=name, diff_sha256=changes["diff_sha256"])
        verified = await call("verify_saved_project", path=saved["path"])
        if not all(verified[k] for k in ("same_program", "same_binary", "same_address_comments")):
            raise ValueError("Copy failed verification.")
        return dict(backend=status["backend"], steps=summary["steps"], saved=saved, verified=verified)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare-profile", type=Path)
    mode.add_argument("--fpx-profile", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--name", default="ParallelReview")
    args = parser.parse_args()
    try:
        source = args.source.resolve(strict=True)
        if args.prepare_profile:
            if (
                args.output
                or source.suffix.lower() != ".fpx"
                or source.stat().st_size > 128 * 1024 * 1024
            ):
                parser.error("Use a blank .fpx and omit --output during preparation.")
            doc = Gr7File(source.read_bytes()).native()
            if any(p["steps"] for p in doc.programs) or any(
                doc.select("#1", i).series() != {"contacts": [], "coil": ""} for i in (1, 2)
            ):
                parser.error("Use a blank test project with two ordinary empty rows.")
            result = prepare(source, args.prepare_profile, [EXAMPLE])
        else:
            if not args.output:
                parser.error("Supply --output for the review copy.")
            result = asyncio.run(
                write_copy(
                    source, args.fpx_profile.resolve(strict=True), args.output.resolve(), args.name
                )
            )
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
