"""Launch a private stdio session or test an installed client configuration."""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

from . import __version__
from .manual import index_status
from .manual_index import build_index, default_index, discover, discover_gr7
from .server import create_server
from .workspace import Workspace


def client_config(ws, manual_index=None):
    args = ["-I", "-X", "utf8", "-m", "fpwin_mcp"]
    if ws.fpx_provider is not None:
        args.extend(["--fpx-profile", str(ws.fpx_provider.path)])
    if manual_index:
        args.extend(["--manual-index", str(manual_index)])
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
        if init.serverInfo.version != __version__:
            raise RuntimeError(
                f"启动器版本 {__version__} 与 MCP 服务版本 {init.serverInfo.version} 不一致。"
                "请在目标 Python 环境安装同一版本，再执行 --doctor。"
            )
        tools = await client.list_tools()
        status = await client.call_tool("get_project_status", {})
        knowledge = await client.call_tool("get_manual_status", {})
        native = await client.call_tool("get_gr7_native_status", {})
        sul = await client.call_tool("get_sul_status", {})
        pro7 = await client.call_tool("get_pro7_status", {})
        if pro7.isError or not pro7.structuredContent:
            raise RuntimeError("无法读取本机 Pro7 环境状态")
        if sul.isError or not sul.structuredContent:
            raise RuntimeError("无法读取独立 SUL 编解码器状态")
        if native.isError or not native.structuredContent:
            raise RuntimeError("无法读取 GR7 文件组件状态")
        if knowledge.isError or not knowledge.structuredContent:
            raise RuntimeError("无法读取离线帮助状态")
        if status.isError or init.serverInfo.name != "fpwin" or not status.structuredContent:
            raise RuntimeError("MCP 握手或状态读取失败")
        return dict(
            server=init.serverInfo.name,
            protocol=init.protocolVersion,
            version=init.serverInfo.version,
            tools=[item.name for item in tools.tools],
            status=status.structuredContent,
            manual=knowledge.structuredContent,
            gr7_native=native.structuredContent,
            sul_native=sul.structuredContent,
            pro7=pro7.structuredContent,
        )


def main():
    parser = argparse.ArgumentParser(description="FPWIN-MCP | offline stdio server")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument("--root", type=Path, action="append", help="离线工程目录，可重复")
    parser.add_argument(
        "--fpx-profile", type=Path, help="指定本地 FPX 离线档案或自备参数文件，不加载松下 DLL"
    )
    parser.add_argument(
        "--manual-index", type=Path, default=default_index(), help="本机帮助 SQLite 索引路径"
    )
    parser.add_argument("--help-dir", type=Path, help="建库时指定 Pro7 安装目录或 OfflineHelp 路径")
    parser.add_argument("--gr7-dir", type=Path, help="建库时指定 GR7 操作指南所在的目录")
    parser.add_argument("--if-present", action="store_true", help="自动建库时若未安装 Pro7 则跳过")
    parser.add_argument("--output", type=Path, help="副本输出目录，写入模式必需")
    parser.add_argument("--read-only", action="store_true", help="隐藏所有修改和保存工具")
    parser.add_argument(
        "--pro7-ide",
        action="store_true",
        help="副本模式额外启用 Pro7 隔离窗口、变量 CSV 导出、预览、导入和复核",
    )
    parser.add_argument(
        "--approve-pro7-once",
        metavar="OPERATION:SHA256",
        help="仅供用户临时启动，一次性授权首个匹配的无外部库离线任务确认启动弹窗，5 分钟内有效。勿写入常驻配置",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--demo",
        action="store_true",
        help="Run a read-only MCP diff on two generated files / 用合成工程演示只读比较",
    )
    mode.add_argument(
        "--build-index", action="store_true", help="从本机离线帮助原子重建索引，无需指定工程目录"
    )
    mode.add_argument("--index-status", action="store_true", help="显示本机索引状态")
    mode.add_argument(
        "--config", choices=("json", "toml"), help="打印已安装服务的客户端配置，不修改全局配置"
    )
    mode.add_argument(
        "--doctor", action="store_true", help="启动已安装的 stdio 子进程，验证握手和工具列表"
    )
    args = parser.parse_args()
    if args.pro7_ide and (args.read_only or args.demo or args.build_index or args.index_status):
        parser.error("--pro7-ide 仅适用于副本模式")
    if args.approve_pro7_once is not None:
        if (
            args.read_only
            or args.demo
            or args.config
            or args.doctor
            or args.build_index
            or args.index_status
        ):
            parser.error("一次性授权只适用于副本模式的临时 stdio 会话")
        from .pro7_dialog import Approval

        try:
            Approval(args.approve_pro7_once)
        except ValueError as exc:
            parser.error(str(exc))
    path = args.manual_index.expanduser().absolute()
    if not args.build_index and (args.help_dir or args.gr7_dir or args.if_present):
        parser.error("--help-dir、--gr7-dir 和 --if-present 仅用于 --build-index")
    if args.demo:
        from .demo import run_demo

        print(json.dumps(asyncio.run(run_demo()), indent=2, ensure_ascii=False))
        return
    try:
        if args.build_index or args.index_status:
            if args.build_index:
                auto = not (args.help_dir or args.gr7_dir)
                folders = discover(args.help_dir) if auto or args.help_dir else {}
                guides = discover_gr7(args.gr7_dir) if auto or args.gr7_dir else {}
                if folders or guides or not args.if_present:
                    build_index(path, folders, guides)
            print(json.dumps(index_status(path), indent=2, ensure_ascii=False))
            return
        if not args.root:
            parser.error("启动工程服务时需要 --root")
        ws = Workspace(args.root, args.output, args.read_only, args.fpx_profile)
    except (ValueError, OSError, sqlite3.Error) as e:
        parser.error(str(e))
    config = client_config(ws, path)
    if args.pro7_ide:
        config["args"].append("--pro7-ide")
    if args.config == "json":
        print(json.dumps({"mcpServers": {"fpwin": config}}, indent=2, ensure_ascii=False))
    elif args.config == "toml":
        print("[mcp_servers.fpwin]")
        for k, v in config.items():
            print(k, "=", json.dumps(v, ensure_ascii=False))
    elif args.doctor:
        print(json.dumps(asyncio.run(doctor(config)), indent=2, ensure_ascii=False))
    else:
        create_server(ws, path, approve_once=args.approve_pro7_once, pro7_ide=args.pro7_ide).run(
            transport="stdio"
        )


if __name__ == "__main__":
    main()
