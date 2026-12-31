"""Exercise v0.25 through two real stdio sessions with a temporary local file profile."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fpwin_mcp import COPY_MODE_TOOLS, READ_ONLY_TOOLS, __version__
from fpwin_mcp._verify import client
from fpwin_mcp.project import check, digest


def sample():
    return dict(
        model="FP_XH_T",
        serial_ports={
            "COM1": dict(
                protocol="general_purpose",
                station=1,
                baud_rate=9600,
                parity="none",
                rx_start=8000,
                rx_words=20,
                header="STX",
                terminator="ETX",
            )
        },
        programs=[
            dict(
                name="Arrival",
                networks=[
                    dict(stages=["X1", "R1"], outputs=[dict(coil="R2", mode="SET")]),
                    dict(stages=["X0"], outputs=[dict(coil="R3", mode="SET")]),
                ],
            ),
            dict(
                name="Second",
                networks=[
                    dict(stages=["X0"], outputs=[dict(coil="R3", mode="RST")]),
                    dict(stages=["X3"], outputs=[dict(function="F159", operands=["DT50", "K0", "K1"])]),
                ],
            ),
        ],
    )


async def exercise(root):
    profile = root / "temporary.fpxparam"
    profile.write_bytes(os.urandom(32))
    args = ["--root", root, "--fpx-profile", profile]
    read = "get_gr7_system_registers"
    verify = "check_gr7_communication"
    edit = "set_gr7_serial_ports"
    async with client("fpwin_mcp", *args, "--output", root / "copies") as (tools, call):
        check(len(tools) == COPY_MODE_TOOLS and edit in tools, "copy registration")
        spec = sample()
        plan = await call("inspect_new_gr7_project", spec=spec)
        original = await call(
            "create_gr7_project", spec=spec, name="Original", plan_sha256=plan["plan_sha256"]
        )
        source = original["path"]
        before = digest(Path(source).read_bytes())
        await call("open_project", path=source)
        regs = await call(read, offset=410, limit=18)
        check(regs["sha256"] == before and len(regs["items"]) == 18, "register identity")
        mismatch = await call(verify, port="COM1", expected=dict(station=1), preset="ky_2_28")
        fields = mismatch["suggested_fields"]
        check(fields == dict(protocol="MEWTOCOL-COM", baud_rate=115200), "expected protocol mismatch")
        change = {"COM1": fields}
        await call("inspect_gr7_batch", edits=[dict(operation="serial", serial_ports=change)])
        await call(edit, serial_ports=change, expected_sha256=before)
        diff = await call("preview_changes")
        result = await call("save_project", name="Updated", diff_sha256=diff["diff_sha256"])
        copy = result["path"]
        check(source != copy and digest(Path(source).read_bytes()) == before, "source preservation")
        await call("open_project", path=copy)
        rule = dict(timer_counter_start=1012, wr_start=480, dt_start=32000)
        await call("set_gr7_retention", retention=rule, expected_sha256=(await call(read))["sha256"])
        hold = await call(
            "save_project", name="Retention", diff_sha256=(await call("preview_changes"))["diff_sha256"]
        )

    async with client("fpwin_mcp", *args, "--read-only") as (tools, call):
        check(len(tools) == READ_ONLY_TOOLS and edit not in tools, "read-only registration")
        check("set_gr7_retention" not in tools, "retention permissions")
        await call("open_project", path=hold["path"])
        check((await call(read, offset=5, limit=4))["retention"] == rule, "hold region readback")
        extra = await call("compare_gr7_readback", reference_path=copy, readback_path=hold["path"])
        check(
            [v["register"] for v in extra["system_register_changes"]] == [6, 7, 8], "hold register patch"
        )
        await call("open_project", path=copy)
        updated = await call(read, offset=410, limit=18)
        actual = await call(verify, port="COM1", expected=dict(station=1), preset="ky_2_28")
        check(
            actual["parameters_match"] and actual["warnings"][0]["code"] == "f159_mode",
            "conditional F159 conflict",
        )
        check(
            all(regs["serial_ports"][k] == updated["serial_ports"][k] for k in ("COM0", "COM2", "COM3")),
            "other ports changed",
        )
        audit = await call("compare_gr7_readback", reference_path=source, readback_path=copy)
        ids = [r["register"] for r in audit["system_register_changes"]]
        check(
            ids == [412, 413, 415] and audit["same_program_words"] and audit["same_grids"],
            "serial-only edit",
        )
        compare = await call(
            "analyze_gr7_timing",
            points=["R2", "R3"],
            inputs=dict(
                bit_values=dict(X0=True, X3=False, R2=False, R3=False),
                dt_values={},
                offline_model="fp_xh",
                scans=[dict(X1=False), dict(X1=True)],
            ),
            pulse="R1",
            starts=[1, 2],
        )
        check(
            compare["final_sensitive_points"] == ["R2"] and compare["cases"][0]["overwrite_count"] == 2,
            "pulse or same-scan overwrite",
        )
        return dict(
            version=__version__,
            copy_tools=COPY_MODE_TOOLS,
            read_only_tools=len(tools),
            hardware_access=False,
            ide_started=False,
            temporary_profile=True,
            source_preserved=True,
            registers_changed=ids,
            program_unchanged=True,
            retention_changed=[6, 7, 8],
            warning=actual["warnings"][0]["code"],
            pulse_sensitive=compare["final_sensitive_points"],
            overwrites_per_case=[v["overwrite_count"] for v in compare["cases"]],
        )


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        print(json.dumps(asyncio.run(exercise(Path(folder).resolve()))))
