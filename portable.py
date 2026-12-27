"""Build and exercise a standalone Windows x64 stdio server from reviewed local artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from fpwin_mcp import __version__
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
    ):
        shutil.copy2(HERE / "docs" / guide, folder / "docs")
    # The guide lives in docs/ in the source tree, one level higher in the ZIP.
    guide = (HERE / "docs/portable.md").read_text(encoding="utf-8")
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
    for mode, expected in [(["--read-only"], 65), (["--output", str(folder / "copies")], 108)]:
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
