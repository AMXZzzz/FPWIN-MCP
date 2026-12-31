"""Run local stdio examples in source and isolated portable environments."""

import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from . import __version__
from .project import check


@asynccontextmanager
async def client(module, *args):
    flags = ["-I"] if sys.flags.isolated else []
    params = StdioServerParameters(
        command=sys.executable,
        args=[*flags, "-B", "-X", "utf8", "-m", module, *map(str, args)],
        cwd=Path.cwd(),
    )
    async with stdio_client(params) as io, ClientSession(*io) as session:
        check((await session.initialize()).serverInfo.version == __version__, "version mismatch")
        tools = {t.name for t in (await session.list_tools()).tools}

        async def call(name_, **kwargs):
            result = await session.call_tool(name_, kwargs)
            if result.isError or result.structuredContent is None:
                raise RuntimeError(f"{name_}: {result.content}")
            return result.structuredContent

        yield tools, call
