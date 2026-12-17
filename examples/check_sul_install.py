"""Ask the installed read-only MCP server whether a Pro7 library needs installation."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def preflight(project: Path, name: str, path: str) -> dict:
    project = project.resolve(strict=True)
    options = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-X", "utf8", "-m", "fpwin_mcp", "--root", str(project.parent), "--read-only"],
    )
    async with stdio_client(options) as streams, ClientSession(*streams) as session:
        await session.initialize()
        response = await session.call_tool(
            "check_sul_install", dict(project_path=str(project), name=name, path=path)
        )
    if response.isError or not response.structuredContent:
        raise ValueError(response.content[0].text)
    return response.structuredContent


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Saved .pro file")
    parser.add_argument("--name", required=True, help="Library name in the project navigator")
    parser.add_argument("--path", required=True, help="Local .sul path relative to the project")
    args = parser.parse_args()
    try:
        result = asyncio.run(preflight(args.project, args.name, args.path))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    # This example never opens an installation dialog. Inspect should_install before proceeding.
    if result["action"] not in ("skip", "install"):
        raise SystemExit(2)
