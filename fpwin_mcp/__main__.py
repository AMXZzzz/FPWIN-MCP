"""Launch a private stdio session or test an installed client configuration."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from . import __version__
from .server import create_server
from .workspace import Workspace


def client_config(ws):
    args = ["-I", "-X", "utf8", "-m", "fpwin_mcp"]
    for root in ws.roots:
        args.extend(["--root", str(root)])
    if ws.output:
        args.extend(["--output", str(ws.output)])
    if ws.read_only:
        args.append("--read-only")
    return dict(command=sys.executable, args=args)


async def doctor(config):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async with stdio_client(StdioServerParameters(**config)) as io, ClientSession(*io) as client:
        init = await client.initialize()
        tools = await client.list_tools()
        status = await client.call_tool("get_project_status", {})
        if status.isError or init.serverInfo.name != "fpwin" or not status.structuredContent:
            raise RuntimeError("MCP 握手或状态读取失败")
        return dict(
            server=init.serverInfo.name,
            protocol=init.protocolVersion,
            version=__version__,
            tools=[item.name for item in tools.tools],
            status=status.structuredContent,
        )


def main():
    parser = argparse.ArgumentParser(description="FPWIN-MCP | offline stdio server")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument("--root", type=Path, required=True, action="append", help="离线工程目录，可重复")
    parser.add_argument("--output", type=Path, help="副本输出目录，写入模式必需")
    parser.add_argument("--read-only", action="store_true", help="隐藏所有修改和保存工具")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--config", choices=("json", "toml"), help="打印已安装服务的客户端配置，不修改全局配置"
    )
    mode.add_argument(
        "--doctor", action="store_true", help="启动已安装的 stdio 子进程，验证握手和工具列表"
    )
    args = parser.parse_args()
    try:
        ws = Workspace(args.root, args.output, args.read_only)
    except (ValueError, OSError) as e:
        parser.error(str(e))
    config = client_config(ws)
    if args.config == "json":
        print(json.dumps({"mcpServers": {"fpwin": config}}, indent=2, ensure_ascii=False))
    elif args.config == "toml":
        print("[mcp_servers.fpwin]")
        for k, v in config.items():
            print(k, "=", json.dumps(v, ensure_ascii=False))
    elif args.doctor:
        print(json.dumps(asyncio.run(doctor(config)), indent=2, ensure_ascii=False))
    else:
        create_server(ws).run(transport="stdio")


if __name__ == "__main__":
    main()
