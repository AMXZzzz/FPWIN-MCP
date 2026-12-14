"""Run a complete, read-only MCP comparison on two generated ASC files."""

from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from . import __version__
from .project import VERSION

SAMPLE = """(*FPWIN Pro:DEMO
  VERSION:{version}*)
FUNCTION_BLOCK FB_Count
VAR_INPUT
    bRun : BOOL;
END_VAR
VAR_OUTPUT
    value : INT;
END_VAR
'ST'
BODY
IF bRun THEN
    value := value + {step};
END_IF;
END_BODY
END_FUNCTION_BLOCK
PROGRAM Main
VAR
    counter : FB_Count;
END_VAR
'LD'
BODY
    WORKSPACE
        NETWORK_LIST_TYPE := NWTYPELD ;
    END_WORKSPACE
    NET_WORK
        NETWORK_TYPE := NWTYPELD ;
        NETWORK_TITLE := Batch counter ;
        NETWORK_BODY
            B(B_FB,FB_Count!,counter,10,2,20,8,,?BEN?BbRun?AENO?Avalue);
        END_NETWORK_BODY
    END_NET_WORK
END_BODY
END_PROGRAM
"""


async def run_demo():
    with TemporaryDirectory(prefix="fpwin-demo-") as tmp:
        root = Path(tmp).resolve()
        for name, step in (("Reference.asc", 1), ("Line_B.asc", 2)):
            (root / name).write_text(
                SAMPLE.format(version=VERSION, step=step), encoding="utf-8-sig", newline="\r\n"
            )
        # Use only the package containing this demo and the synthetic workspace.
        # This also works in a checkout before installing a wheel.
        config = StdioServerParameters(
            command=sys.executable,
            cwd=Path(__file__).resolve().parents[1],
            args=[
                "-E",
                "-s",
                "-B",
                "-X",
                "utf8",
                "-m",
                "fpwin_mcp",
                "--read-only",
                "--root",
                str(root),
                "--manual-index",
                str(root / "unused.sqlite3"),
            ],
        )
        async with stdio_client(config) as io, ClientSession(*io) as client:
            init = await client.initialize()

            async def call(tool, **params):
                result = await client.call_tool(tool, params)
                if result.isError or not result.structuredContent:
                    raise RuntimeError(f"{tool} failed: {result.content[0].text}")
                return result.structuredContent

            status = await call("open_project", path="Line_B.asc")
            report = await call("compare_libraries", other_paths=["Reference.asc"])
            block = report["items"][0]
            diff = await call("get_object_diff", name=block["name"], other_path="Reference.asc")
            graph = await call("get_call_graph", name=block["name"])
            edge = graph["items"][0]
            network = await call("get_ladder_network", name=edge["caller"], number=edge["network"])
            changes = [line for line in diff["diff"].splitlines() if line.startswith(("- ", "+ "))]
            return dict(
                server=init.serverInfo.name,
                version=__version__,
                mode=status["mode"],
                inputs=["Reference.asc", "Line_B.asc"],
                synthetic=True,
                counts=report["counts"],
                function_block=block["name"],
                changes=changes,
                caller=edge["caller"],
                network=network["number"],
                title=network["title"],
                instance=edge["instance"],
            )
