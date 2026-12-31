"""Build and exercise a standalone Windows x64 stdio server from reviewed local artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from fpwin_mcp import COPY_MODE_TOOLS, IDE_MODE_TOOLS, READ_ONLY_TOOLS, __version__
from release import BASENAME, DEMO_SHA256, HERE

# Windows embeddable package (64-bit), https://www.python.org/downloads/release/python-31411/
RUNTIME_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
FOLDER = "FPWIN-MCP"
ARCHIVE = f"{BASENAME}-win-x64-portable.zip"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_files(folder):
    """No project files beyond the release list and no locally generated configuration."""
    allowed = {f"demo/{k}": v for k, v in DEMO_SHA256.items()}
    for f in folder.rglob("*"):
        if f.is_dir():
            continue
        name = f.relative_to(folder).as_posix()
        if name in allowed:
            if sha(f) != allowed.pop(name):
                raise ValueError("Unrecognized demo: " + name)
        elif (
            ".local." in name
            or f.name == "direct_url.json"
            or f.suffix.lower()
            in {".sqlite", ".sqlite3", ".scb", ".pro", ".sul", ".fpx", ".asc", ".log", ".bak"}
        ):
            raise ValueError("Excluded artifact: " + name)
    if allowed:
        raise ValueError("Missing demo files")
    installed = folder / "runtime/Lib/site-packages/fpwin_mcp"
    for f in (HERE / "fpwin_mcp").iterdir():
        if f.suffix in {".py", ".cs"} and f.read_bytes() != (installed / f.name).read_bytes():
            raise ValueError("Wheel does not match source: " + f.name)


def stage(folder, runtime, wheel, wheels):
    if sha(runtime) != RUNTIME_SHA256:
        raise ValueError("Expected the official CPython 3.14.11 Windows x64 embedded ZIP")
    if wheel.name != f"fpwin_mcp-{__version__}-py3-none-any.whl" or not wheel.is_file():
        raise ValueError("Build the current wheel first")
    engine = folder / "runtime"
    with zipfile.ZipFile(runtime) as z:
        z.extractall(engine)
    (engine / "python314._pth").write_text(
        "python314.zip\n.\nLib/site-packages\nimport site\n", encoding="ascii"
    )
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        # Install by name from a wheel-only directory to avoid embedding the builder's absolute path.
        shutil.copy2(wheel, tmp / wheel.name)
        site = engine / "Lib/site-packages"
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "pip",
                "--disable-pip-version-check",
                "install",
                "--no-index",
                "--no-compile",
                "--no-warn-script-location",
                "--only-binary=:all:",
                "--platform",
                "win_amd64",
                "--implementation",
                "cp",
                "--abi",
                "cp314",
                "--python-version",
                "3.14",
                "--find-links",
                str(tmp),
                "--find-links",
                str(wheels),
                "--target",
                str(tmp / "packages"),
                f"fpwin-mcp=={__version__}",
            ],
            check=True,
        )
        shutil.copytree(
            tmp / "packages", site, ignore=shutil.ignore_patterns("bin", "Scripts", "__pycache__")
        )
    for name in (*DEMO_SHA256, "README.md"):
        file = Path("demo") / name
        (folder / file).parent.mkdir(exist_ok=True)
        shutil.copy2(HERE / file, folder / file)
    (folder / "examples").mkdir()
    for example in (
        "native_copy.py",
        "native_program.py",
        "new_project.py",
        "verify_v018.py",
        "verify_v019.py",
        "verify_v020.py",
        "verify_v021.py",
        "verify_v022.py",
        "verify_v023.py",
        "verify_v023_session.py",
        "verify_v023_dev2.py",
        "verify_v023_dev3.py",
        "verify_v025.py",
        "verify_v026.py",
        "verify_project_tools.py",
        "verify_gr7_scans.py",
        "verify_gr7_readback.py",
        "verify_gr7_blocks.py",
        "gr7_parallel.py",
        "pro7.py",
        "process.json",
        "ethernet.json",
        "sequence.json",
        "serial.json",
    ):
        shutil.copy2(HERE / "examples" / example, folder / "examples")
    (folder / "docs").mkdir()
    for guide in (
        "new-projects.md",
        "sfc-creation.md",
        "offline-validation.md",
        "gr7-native.md",
        "gr7-020.md",
        "gr7-portable.md",
        "pro7-automation.md",
        "pro7-775.md",
        "plc-configuration.md",
        "native-edits.md",
        "native-projects.md",
        "offline-manual.md",
        "pmx.md",
        "mewtocol.md",
        "v021.md",
        "v022.md",
        "v023.md",
        "v024.md",
        "v025.md",
        "v026.md",
        "v023-dev0.md",
        "v023-dev1.md",
        "v023-dev2.md",
        "v023-dev3.md",
        "axis-control.md",
        "gr7-readback.md",
        "gr7-extra-ops.md",
        "gr7-offline-xh.md",
        "dt-recovery.md",
        "pro-edits-extra.md",
    ):
        # Tests and historical development notes stay in the source kit.
        text = (HERE / "docs" / guide).read_text(encoding="utf-8")
        if ".dev" in __version__:
            # Local development builds have no corresponding public source tag.
            text = re.sub(
                r"\[([^\]]+)\]\((\.\./tests/[^)]+|v021-(?:offline|dev5)\.md[^)]*)\)",
                r"\1 (\2)",
                text,
            )
        else:
            source = f"https://github.com/AMXZzzz/FPWIN-MCP/blob/v{__version__}/"
            text = text.replace("](../tests/", f"]({source}tests/")
            for note in ("v021-offline.md", "v021-dev5.md"):
                text = text.replace(f"]({note}", f"]({source}docs/{note}")
        (folder / "docs" / guide).write_text(text, encoding="utf-8", newline="\n")
    # The guide lives in docs/ in the source tree, one level higher in the ZIP.
    guide = (HERE / "docs/portable.md").read_text(encoding="utf-8")
    if ".dev" in __version__:
        guide = (
            f"# FPWIN-MCP {__version__} Windows x64 开发包\n\n"
            "[版本验证范围](./v026.md)\n" + guide.split("\n", 1)[1]
        )
    (folder / "README.md").write_text(guide.replace("](./", "](docs/"), encoding="utf-8")
    (folder / "demo-check.cmd").write_text(
        '@echo off\nsetlocal\nset "HOME_DIR=%~dp0"\n'
        '"%HOME_DIR%runtime\\python.exe" -I -B -X utf8 -m fpwin_mcp --root "%HOME_DIR%demo" --read-only --doctor\n'
        "if errorlevel 1 exit /b 1\n"
        '"%HOME_DIR%runtime\\python.exe" -I -B -X utf8 -m fpwin_mcp --root "%HOME_DIR%demo" --read-only --config json\n',
        encoding="ascii",
    )
    check_files(folder)
    files = sorted(f for f in folder.rglob("*") if f.is_file())
    (folder / "SHA256SUMS").write_text(
        "".join(f"{sha(f)}  {f.relative_to(folder).as_posix()}\n" for f in files),
        encoding="utf-8",
        newline="\n",
    )


def verify(folder):
    """Execute the extracted package at a different path with no repository imports."""
    check_files(folder)
    for line in (folder / "SHA256SUMS").read_text("utf-8").splitlines():
        expected, path = line.split("  ", 1)
        if sha(folder / path) != expected:
            raise RuntimeError(f"Hash mismatch in {path}")
    engine = folder / "runtime/python.exe"
    for mode, expected in [
        (["--read-only"], READ_ONLY_TOOLS),
        (["--output", str(folder / "copies")], COPY_MODE_TOOLS),
    ]:
        command = [
            str(engine),
            "-I",
            "-B",
            "-X",
            "utf8",
            "-m",
            "fpwin_mcp",
            "--root",
            str(folder / "demo"),
            "--doctor",
            "--manual-index",
            str(folder / "manual.sqlite3"),
            *mode,
        ]
        result = json.loads(subprocess.check_output(command, cwd=folder))
        if result["version"] != __version__ or len(result["tools"]) != expected:
            raise RuntimeError("Unexpected tool list or version")
        print(result["server"], result["version"], expected)
    verify_examples(folder)


def verify_examples(folder):
    """Run only local file and simulation examples, independently of the environment probe."""
    engine = folder / "runtime/python.exe"
    for example in ("native_copy", "new_project", "verify_v018", "verify_v019", "verify_v020"):
        demo = json.loads(
            subprocess.check_output(
                [
                    str(engine),
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    f"examples/{example}.py",
                    "--output",
                    str(folder / ("trial_" + example)),
                ],
                cwd=folder,
            )
        )
        if demo["version"] != __version__ or not demo["verified"] or demo["compiled"]:
            raise RuntimeError(f"The {example} demo could not verify the generated copies")
        print(f"{example} verified")
        for name, report in demo.get("projects", {}).items():
            print(name, report["sha256"])
    sample = json.loads(
        subprocess.check_output(
            [str(engine), "-I", "-B", "-X", "utf8", "examples/verify_v021.py"], cwd=folder
        )
    )
    if (
        sample["version"] != __version__
        or len(sample["models"]) != 6
        or sample["connected_to_plc"]
        or sample["started_ide"]
    ):
        raise RuntimeError("Unexpected v0.21 offline verification")
    print("verify_v021 verified")
    simulation = json.loads(
        subprocess.check_output(
            [str(engine), "-I", "-B", "-X", "utf8", "examples/verify_v022.py"], cwd=folder
        )
    )
    if (
        simulation["version"] != __version__
        or simulation["services"] != 3
        or simulation["hardware_access"]
        or not simulation["download_verified"]
        or not simulation["restore_verified"]
        or simulation["final_mode"] != "PROG"
    ):
        raise RuntimeError("Unexpected v0.22 simulated transfer or mode result")
    print("verify_v022 verified")
    mixed = json.loads(
        subprocess.check_output(
            [str(engine), "-I", "-B", "-X", "utf8", "examples/verify_v023.py"], cwd=folder
        )
    )
    if (
        mixed["version"] != __version__
        or mixed["hardware_access"]
        or mixed["ide_started"]
        or len(mixed["models"]) != 6
        or not all(m["verified"] and m["byte_restore"] for m in mixed["models"])
    ):
        raise RuntimeError("Unexpected v0.23 mixed network verification")
    print("verify_v023 verified")
    for cmd in (
        ["examples/verify_v023.py", "--catalog"],
        ["examples/verify_v023_session.py"],
        ["examples/verify_v023_dev2.py"],
        ["examples/verify_v023_dev3.py"],
        ["examples/verify_v025.py"],
        ["examples/verify_v026.py"],
        ["examples/verify_project_tools.py"],
    ):
        report = json.loads(
            subprocess.check_output([str(engine), "-I", "-B", "-X", "utf8", *cmd], cwd=folder)
        )
        if report["version"] != __version__ or report["hardware_access"] or report["ide_started"]:
            raise RuntimeError("Unexpected offline result")
        if "--catalog" in cmd:
            if (
                report["converted_bodies"] != 55
                or len(report["models"]) != 6
                or not all(
                    m["verified"]
                    and m["edited"]
                    and m["networks"] == 55
                    and m["steps"] == 492
                    and m["scan_events"] == 110
                    for m in report["models"]
                )
            ):
                raise RuntimeError("Unexpected restricted instruction verification")
        elif cmd[0] == "examples/verify_v023_dev2.py":
            if (
                report["ide_mode_tools"] != IDE_MODE_TOOLS
                or report["csv_changes"] != 3
                or report["memory_values"] != 12
                or not report["restored"]
                or not report["transfer_rollback"]
            ):
                raise RuntimeError("Unexpected v0.23 dev2 integration result")
        elif cmd[0] == "examples/verify_v023_dev3.py":
            if (
                not report["mock_file_roundtrip"]
                or not report["migrated"]
                or report["watch_tables"] != 2
                or report["breakpoint"] != "OT"
                or report["k0_match"] != ["next_scan"]
                or not report["mismatch_detected"]
                or not report["reopened_and_restored"]
            ):
                raise RuntimeError("Unexpected v0.23 dev3 transfer or monitoring result")
        elif cmd[0] == "examples/verify_v025.py":
            if (
                report["registers_changed"] != [412, 413, 415]
                or not report["program_unchanged"]
                or report["hardware_access"]
            ):
                raise RuntimeError("Unexpected GR7 serial verification result")
        elif cmd[0] == "examples/verify_v026.py":
            if (
                report["read_tools"] != READ_ONLY_TOOLS
                or report["copy_tools"] != COPY_MODE_TOOLS
                or report["ide_tools"] != IDE_MODE_TOOLS
                or not report["source_preserved"]
                or report["indexed_round_trip"] != 0x1234
                or report["linked_transitions"] != 4
                or report["matched"] != [{"profile": "late", "start": 2}]
            ):
                raise RuntimeError("Unexpected GR7 or SFC verification result")
        elif cmd[0] == "examples/verify_project_tools.py":
            if (
                report["with_ide"] != IDE_MODE_TOOLS
                or report["sfc_transitions"] != 7
                or report["hardware_access"]
                or report["ide_started"]
                or report["simulated_points"] != 18
            ):
                raise RuntimeError("Unexpected project snapshot or simulator result")
        elif report["simulated_words"] != 32765 or not report["event_preview"]:
            raise RuntimeError("Unexpected v0.23 session result")
        print(" ".join(cmd), "verified")
    subprocess.run(
        [
            str(engine),
            "-I",
            "-B",
            "-c",
            "import sys,win32api,win32gui,win32event,win32file,win32process,serial,sqlite3,ssl,zopfli.zlib;"
            "assert sys.flags.isolated and sys.version_info[:3]==(3,14,11)",
        ],
        check=True,
        cwd=folder,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("runtime", "wheel", "wheels"):
        parser.add_argument("--" + key, required=True, type=Path)
    parser.add_argument("--out", type=Path, default=HERE / "dist")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Run the validation build on Windows x64")
    args.out.mkdir(parents=True, exist_ok=True)
    dest = args.out / ARCHIVE
    if dest.exists():
        parser.error("Output already exists, use a different --out directory")
    with tempfile.TemporaryDirectory(dir=args.out.resolve()) as tmp:
        tmp = Path(tmp)
        root = tmp / FOLDER
        stage(root, args.runtime.resolve(), args.wheel.resolve(), args.wheels.resolve())
        package = tmp / ARCHIVE
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(root.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(tmp))
        extracted = tmp / "中文 目录"
        with zipfile.ZipFile(package) as z:
            z.extractall(extracted)
        verify(extracted / FOLDER)
        package.rename(dest)
    print(sha(dest), dest)


if __name__ == "__main__":
    main()
