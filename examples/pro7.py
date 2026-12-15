"""Run one local MCP operation. By default inspect a native .fpx or converted .pro without an IDE."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(action: str, project: Path, output: Path | None, fpx_profile: Path | None = None):
    args = ["-I", "-X", "utf8", "-m", "fpwin_mcp", "--root", str(project.parent)]
    args += ["--output", str(output)] if output else ["--read-only"]
    if fpx_profile:
        args += ["--fpx-profile", str(fpx_profile.resolve())]
    opts = StdioServerParameters(command=sys.executable, args=args)
    async with stdio_client(opts) as streams, ClientSession(*streams) as session:
        await session.initialize()

        async def call(name, **params):
            result = await session.call_tool(name, params)
            if result.isError:
                raise RuntimeError(result.content[0].text)
            return result.structuredContent

        src = await call("open_project", path=str(project))
        if action == "inspect":
            return await call("get_gr7_program")
        availability = await call("get_pro7_status")
        if not availability["enabled"]:
            raise RuntimeError(availability.get("reason", "Close the existing Pro7 session first."))
        method = {"import": "import_gr7_project", "compile": "compile_project"}[action]
        job = await call(method, expected_sha256=src["sha256"])
        if job["state"] == "running":
            print("Check the path in the Pro7 dialog", job["batch_path"], file=sys.stderr, flush=True)
        while job["state"] == "running":
            job = await call("get_pro7_status", job_id=job["job_id"], wait_seconds=5)
        while job.get("next_diagnostic_offset") is not None:
            more = await call(
                "get_pro7_status", job_id=job["job_id"], diagnostic_offset=job["next_diagnostic_offset"]
            )
            job["diagnostics"].extend(more["diagnostics"])
            job["next_diagnostic_offset"] = more["next_diagnostic_offset"]
        if "path" in job:
            saved = await call("verify_saved_project", path=job["path"])
            if (
                not saved["same_binary"]
                or not saved["same_libraries"]
                or saved["actual_sha256"] != job["sha256"]
            ):
                raise RuntimeError("Review copy verification failed.")
            if job["state"] == "converted":
                await call("open_project", path=job["path"])
                job["program"] = await call("get_gr7_program")
        return job


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("--action", choices=("inspect", "import", "compile"), default="inspect")
    cli.add_argument("--output", type=Path)
    cli.add_argument("--fpx-profile", type=Path)
    args = cli.parse_args()
    required = {"inspect": (".fpx", ".pro"), "import": (".fpx",), "compile": (".pro",)}[args.action]
    if args.project.suffix.lower() not in required or not args.project.is_file():
        cli.error(f"Expected an existing {' or '.join(required)} file")
    if (args.action == "inspect") != (args.output is None):
        cli.error("Supply --output only for import or compile. Both actions require it.")
    result = asyncio.run(
        run(
            args.action,
            args.project.resolve(),
            args.output.resolve() if args.output else None,
            args.fpx_profile,
        )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("state") in ("failed", "compile_errors"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
