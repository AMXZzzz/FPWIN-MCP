"""Opt-in x86 loader checks for the Pro7 modules used by this server."""

from __future__ import annotations

import subprocess
from pathlib import Path

from . import native_bridge
from .fpx_codec import DLL_VERSIONS
from .project import check, digest

MODULES = {
    "sc_app.dll": {
        "c803120691db98d58aab1b7ba57c4d50b8da6133ceb03f9b5d1ff4c2d232549c": "7.7.4.0",
        "a3261dada936c7a4b078ce1bc9f40223be1009f445b5b21e8421e35a7a995581": "7.7.5.0",
    },
    "sc_base.dll": {
        "4ee555515801fc903dfd197eb83b16a6cb6601a874849eeee8204612cb907f3f": "7.7.4.0",
        "effdaac52be68b8d0da55871711de98e836ef982f3992bc615a125cf5183d1eb": "7.7.5.0",
    },
    "mew_lib.dll": DLL_VERSIONS,
    "fp2asc.dll": {
        "ee0b22722b9ff9a87ec4b3d68cf31def138e97715345ce99153d482445aa128f": "7.7.4.0",
        "0f5955ccbc994102801ace6e76c0d08f43c25b2e99c82cc9b0d740fa6583d6c5": "7.7.5.0",
    },
    "us_cg.dll": {
        "e8ccd7dffaa370822be669e0143ee4961e88341ec30b96d980b9a25eb5d314c6": "7.7.4.0",
        "5afb4b346e27e4be198e972df74d003ac27620125c8e2059aab82d4822341e3f": "7.7.5.0",
    },
}
ERRORS = {
    5: "access_denied",
    126: "dependency_missing",
    127: "entry_point_missing",
    193: "bad_image",
    1114: "initialization_failed",
    14001: "side_by_side_configuration",
}


def _load(backend, name, sha):
    temp, helper, expected = backend
    check(helper.resolve() == helper and digest(helper.read_bytes()) == expected, "加载诊断器已变化")
    try:
        proc = subprocess.run(
            [str(helper), name, sha],
            cwd=temp.name,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return dict(state="timeout")
    data = proc.stdout.strip()
    if proc.returncode == 0 and data == b"x86":
        return dict(state="loaded", architecture="x86")
    if proc.returncode == 4 and data.isdigit() and len(data) <= 10:
        error = int(data)
        return dict(state=ERRORS.get(error, "load_failed"), win32_error=error)
    reason = {2: "wrong_host", 3: "file_changed", 5: "unload_failed", 6: "path_mismatch", 7: "io_error"}
    return dict(state=reason.get(proc.returncode, "probe_failed"), exit_code=proc.returncode)


def diagnose_pxmewnet():
    """Check the independently versioned, delay-loaded PxMEWNET client in its own x86 process."""
    name = "PxMewUserIF.dll"
    known = {"f2a2f5233a23290b74d8d84759d083381f105d7a4de263954bfe0aff4d709217": "2.8.1.1"}
    result = dict(file=name, scope="local_library", plc_access=False)
    try:
        _, compiler, sha = native_bridge.component(name, known)
        result.update(version=known[sha], sha256=sha)
        backend = native_bridge.build(compiler, "ComponentProbe.cs")
        try:
            result.update(_load(backend, name, sha))
        finally:
            backend[0].cleanup()
    except (OSError, ImportError, ValueError, subprocess.SubprocessError) as exc:
        result.update(state="unavailable", reason=str(exc))
    return result


def diagnose(exe: Path, version: str, inventory: list[dict]) -> dict:
    """Fail closed on unknown builds, and keep file and load evidence distinct."""
    backend = None
    rows = []
    try:
        for record in inventory:
            name = record["file"]
            row = dict(file=name, state="not_checked")
            rows.append(row)
            if record["state"] != "match":
                row["state"] = record["state"]
                continue
            try:
                dll, csc, sha = native_bridge.component(name, MODULES[name])
                check(dll == exe.with_name(name), "组件不在当前 IDE 目录")
                check(MODULES[name].get(sha) == version, "组件摘要与当前版本不一致")
                if backend is None:
                    backend = native_bridge.build(csc, "ComponentProbe.cs")
                row.update(_load(backend, name, sha))
            except (OSError, ImportError, ValueError, subprocess.SubprocessError) as exc:
                row.update(state="unavailable", reason=str(exc))
    finally:
        if backend:
            backend[0].cleanup()
    return dict(
        components=rows,
        all_loaded=len(rows) == len(MODULES) and all(x["state"] == "loaded" for x in rows),
        note="仅验证指定 x86 模块及其加载时依赖。不调用 PLC 功能，不证明工程可编译。",
    )
