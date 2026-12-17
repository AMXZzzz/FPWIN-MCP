"""Create, reopen and change a Pro7 user library through the installed MCP server."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

DUT = """TYPE
    ST_McpState:
        STRUCT
            iCount: INT:=0;
                (*计数值*)
        END_STRUCT;
END_TYPE"""
FUN = """FUNCTION F_McpAdd: INT
(**)
(**)
    VAR_INPUT
        iValue: INT;
    END_VAR
'ST'
BODY
F_McpAdd := iValue + 1;
END_BODY
END_FUNCTION"""
FB = """FUNCTION_BLOCK FB_McpInvert
(**)
(**)
    VAR_INPUT
        EN: BOOL:=FALSE;
    END_VAR
    VAR_OUTPUT
        ENO: BOOL:=FALSE;
    END_VAR
    VAR_INPUT
        bIn: BOOL;
    END_VAR
    VAR_OUTPUT
        bOut: BOOL;
    END_VAR
'ST'
BODY
bOut := NOT bIn;
END_BODY
END_FUNCTION_BLOCK"""
GVL = """CONFIGURATION scConfiguration
    (**)
    RESOURCE scResource ON scResourceType

        VAR_GLOBAL
            gMcpTest: INT:=0;
        END_VAR


    END_RESOURCE
END_CONFIGURATION"""
OBJECTS = [DUT, FUN, FB, GVL]


async def run(output: Path, name: str, fmt: int):
    output.mkdir(parents=True, exist_ok=True)
    opts = StdioServerParameters(
        command=sys.executable,
        args=["-I", "-X", "utf8", "-m", "fpwin_mcp", "--root", str(output), "--output", str(output)],
    )
    async with stdio_client(opts) as streams, ClientSession(*streams) as session:
        await session.initialize()

        async def call(tool, **kwargs):
            result = await session.call_tool(tool, kwargs)
            if result.isError:
                raise RuntimeError(result.content[0].text)
            return result.structuredContent

        async def save(label):
            preview = await call("preview_changes")
            saved = await call("save_project", name=label, diff_sha256=preview["diff_sha256"])
            check = await call("verify_saved_project", path=saved["path"])
            if not (check["same_binary"] and check["same_library_content"]):
                raise RuntimeError("SUL verification failed")
            return saved

        status = await call("get_sul_status")
        if not status["available"]:
            raise RuntimeError(status["reason"])
        start = await call("create_sul_library", objects=OBJECTS, format_code=fmt)
        first = await save(name)
        await call("close_project")
        await call("open_project", path=first["path"])
        fun = await call("get_pou_code", name="F_McpAdd")
        await call(
            "set_pou_code",
            name="F_McpAdd",
            expected_sha256=fun["sha256"],
            code=fun["code"].replace("+ 1", "+ 2"),
        )
        second = await save(name + "V2")
        body = await call("get_sul_object", name="F_McpAdd")
        if "F_McpAdd := iValue + 2;" not in body["definition"]:
            raise RuntimeError("Unexpected function body")
        return dict(
            backend=status["backend"],
            vendor_dll=status["vendor_dll"],
            format_code=fmt,
            counts=start["counts"],
            created=first["path"],
            edited=second["path"],
            verified=True,
            compiled=False,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--name", default="McpCheck")
    parser.add_argument("--format-code", type=int, choices=(99, 101), default=101)
    args = parser.parse_args()
    print(
        json.dumps(
            asyncio.run(run(args.output.resolve(), args.name, args.format_code)),
            ensure_ascii=False,
            indent=2,
        )
    )
