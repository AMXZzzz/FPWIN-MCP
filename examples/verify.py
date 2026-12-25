"""Run a real stdio client against an offline ST or LD project, without overwriting it."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from hashlib import sha256
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def verify(project, output, label, st, ld):
    original = project.read_bytes()
    server = StdioServerParameters(
        command=sys.executable,
        cwd=Path(__file__).resolve().parents[1],
        args=[
            "-X",
            "utf8",
            "-B",
            "-m",
            "fpwin_mcp",
            "--root",
            str(project.parent),
            "--output",
            str(output),
        ],
    )
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        init = await client.initialize()
        print("MCP", init.protocolVersion, init.serverInfo.name)
        tools = (await client.list_tools()).tools
        print(len(tools), "tools", ", ".join(t.name for t in tools))

        async def call(tool, fail=False, **args):
            result = await client.call_tool(tool, args)
            if result.isError != fail:
                raise RuntimeError((tool, result.content[0].text[:500]))
            if fail:
                return result.content[0].text
            return result.structuredContent or json.loads(result.content[0].text)

        assert str(project) in (await call("list_projects"))["paths"]
        status = await call("open_project", path=str(project))
        print(status["plc"], status["counts"], status["networks"], "LD networks")
        assert status["sha256"] == sha256(original).hexdigest()
        assert (await call("get_project_status"))["project"] == str(project)
        assert len(tools) == 75
        if status["format"] == "pro":
            config = await call("get_plc_configuration")
            assert config["config_sha256"] == status["config_sha256"]
            assert (await call("get_system_registers"))["total"] == config["system_fields"]
            connection = await call("get_communication_parameters", side="connection")
            assert connection["total"] == config["connection_fields"]
            print(
                "Configuration",
                config["system_fields"],
                "system fields,",
                connection["total"],
                "PC fields",
            )
            if config["pmx"]:
                pmx = await call("get_pmx_configuration")
                assert pmx["config_sha256"] == status["config_sha256"]
                for axis in pmx["channels"]:
                    tables = await call("get_pmx_table", channel=axis["channel"])
                    assert len(tables["tables"]) == pmx["tables_per_channel"]
                print("PMX", len(pmx["channels"]), "channels,", pmx["tables_per_channel"], "tables each")
        print("F385 call sites", (await call("get_pmx_runtime_writes"))["total"])
        assert not (await call("validate_project"))["compiled"]
        assert (await call("get_call_graph"))["programs"] == status["counts"].get("PRG", 0)
        assert not (await call("compare_libraries", other_paths=[str(project)]))["items"]
        items = (await call("list_objects"))["items"]
        print("I/O", (await call("get_variables", io_only=True))["total"])
        assert not (await call("compare_project", other_path=str(project)))["differences"]
        programs = [i for i in items if i["editable"]]
        st = st or next((i["name"] for i in programs if i.get("language") == "ST"), None)
        ld = ld or next((i["name"] for i in programs if i.get("language") == "LD"), None)
        if not (st or ld):
            raise ValueError("需要至少一个可编辑的 ST 或 LD 程序")
        print("Selected", dict(ST=st, LD=ld))
        if st:
            body = await call("get_pou_code", name=st, max_lines=5000)
            assert body["next_line"] is None
            edited = (
                "(* MCP_ST_01 离线副本验证 *)"
                + ("\r\n" if "\r\n" in body["code"] else "\n")
                + body["code"]
            )
            await call("set_pou_code", name=st, code=edited, expected_sha256=body["sha256"])
            await call("set_pou_code", fail=True, name=st, code=edited, expected_sha256=body["sha256"])
            await call("open_project", fail=True, path=str(project))
            await call("discard_changes")
            assert (await call("get_pou_code", name=st))["sha256"] == body["sha256"]
            await call("set_pou_code", name=st, code=edited, expected_sha256=body["sha256"])
            for entry in items:
                if entry["library"] and entry.get("language") == "ST":
                    lib = await call("get_pou_code", name=entry["name"])
                    error = await call(
                        "set_pou_code",
                        fail=True,
                        name=entry["name"],
                        code=edited,
                        expected_sha256=lib["sha256"],
                    )
                    assert "只读" in error
                    break
        if ld:
            nets = (await call("list_ladder_networks", name=ld))["items"]
            n = next(t["number"] for t in nets if t["title"])
            net = await call("get_ladder_network", name=ld, number=n)
            title = net["title"]
            title_line = next(line for line in net["code"].splitlines() if "NETWORK_TITLE" in line)
            renamed = title_line.replace(title, title + " MCP_LD_01", 1)
            args = dict(name=ld, number=n, expected_sha256=net["sha256"])
            await call("set_ladder_network", fail=True, code="BAD", **args)
            await call("set_ladder_network", code=net["code"], **args)
            await call("replace_pou_text", old=title_line, new=renamed, **args)
            assert (await call("search_code", query="MCP_LD_01"))["items"][0]["network"] == n
        preview = await call("preview_changes")
        print(preview["diff"][:950])
        assert not preview["truncated"]
        await call("save_project", fail=True, name=label, diff_sha256="0" * 64)
        await call("save_project", fail=True, name="../bad", diff_sha256=preview["diff_sha256"])
        saved = await call("save_project", name=label, diff_sha256=preview["diff_sha256"])
        assert saved["sha256"] == sha256(Path(saved["path"]).read_bytes()).hexdigest()
        assert project.read_bytes() == original
        review = await call("verify_saved_project", path=saved["path"])
        assert all(review[k] for k in ("same_binary", "same_objects", "same_libraries", "same_metadata"))
        if status["format"] == "pro":
            assert review["same_configuration"]
            assert (await call("compare_plc_configuration", other_path=str(project)))[
                "same_configuration"
            ]
        await call("open_project", path=saved["path"])
        if st:
            assert (await call("get_pou_code", name=st, max_lines=5000))["code"] == edited
            assert (
                "MCP_ST_01" in (await call("get_object_diff", name=st, other_path=str(project)))["diff"]
            )
        if ld:
            assert (await call("get_ladder_network", name=ld, number=n))["title"] == title + " MCP_LD_01"
        delta = (await call("compare_project", other_path=str(project)))["differences"]
        assert {x["name"] for x in delta} == {x for x in (st, ld) if x}
        assert all(x["different"] == ["source"] for x in delta)
        assert (await call("close_project"))["project"] is None
        print("PASS", json.dumps(saved, ensure_ascii=False))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("name")
    cli.add_argument("--st")
    cli.add_argument("--ld")
    args = cli.parse_args()
    asyncio.run(verify(args.project.resolve(), args.output.resolve(), args.name, args.st, args.ld))
