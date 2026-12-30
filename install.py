"""Install into this project's private venv. Never edit a host application's settings."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import venv
from pathlib import Path

from fpwin_mcp import COPY_MODE_TOOLS, READ_ONLY_TOOLS, __version__

HERE = Path(__file__).resolve().parent


def check_wheels(folder):
    manifest = folder / "SHA256SUMS"
    if not manifest.is_file():
        raise SystemExit(f"Missing {manifest}")
    entries = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        entries[name] = expected
    files = {p.name: p for p in folder.glob("*.whl")}
    if not files or files.keys() != entries.keys():
        raise SystemExit("The wheelhouse does not match SHA256SUMS.")
    for name, p in files.items():
        if hashlib.sha256(p.read_bytes()).hexdigest() != entries[name]:
            raise SystemExit(f"Wheel checksum mismatch for {name}")
    wheel = folder / f"fpwin_mcp-{__version__}-py3-none-any.whl"
    if not wheel.is_file():
        raise SystemExit(f"Missing {wheel.name}")
    return wheel


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", action="append", type=Path, help="Existing project directory, repeatable")
    cli.add_argument("--output", type=Path, help="Destination for new copies, defaults to work/")
    cli.add_argument("--read-only", action="store_true", help="Hide editing and saving tools")
    cli.add_argument("--help-dir", type=Path, help="Local Pro7 or OfflineHelp directory")
    cli.add_argument("--gr7-dir", type=Path, help="Local GR7 directory containing the PDF guides")
    cli.add_argument(
        "--skip-index", action="store_true", help="Keep an existing index or skip manual discovery"
    )
    cli.add_argument("--manual-index", type=Path, help="Custom local SQLite index file")
    cli.add_argument(
        "--fpx-profile", type=Path, help="Use a private offline FPX profile without any DLL fallback"
    )
    cli.add_argument("--source", action="store_true", help="Install from source even with a wheelhouse")
    args = cli.parse_args()
    if args.skip_index and (args.help_dir or args.gr7_dir):
        cli.error("--skip-index cannot be combined with manual sources")
    if sys.version_info < (3, 11):  # noqa: UP036 - this script runs before pip checks Requires-Python
        cli.error("Python 3.11 or later is required")
    if not args.root:
        args.root = [HERE / "projects"]
        args.root[0].mkdir(exist_ok=True)
    params = []
    if args.fpx_profile:
        params.extend(["--fpx-profile", str(args.fpx_profile.resolve(strict=True))])
    if args.manual_index:
        params.extend(["--manual-index", str(args.manual_index.expanduser().absolute())])
    for p in args.root:
        if not p.is_dir():
            cli.error(f"Missing project directory {p}")
        params.extend(["--root", str(p.resolve())])
    if args.read_only:
        params.append("--read-only")
    if args.output or not args.read_only:
        output = (args.output or HERE / "work").resolve()
        if output.exists() and not output.is_dir():
            cli.error(f"Not a directory {output}")
        params.extend(["--output", str(output)])
    wheels = HERE / "wheelhouse"
    target = [str(HERE)]
    if wheels.is_dir() and not args.source:
        wheel = check_wheels(wheels)
        target = ["--no-index", "--find-links", str(wheels), str(wheel)]
    env = HERE / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        venv.EnvBuilder(with_pip=True).create(env)
    run = [str(python), "-I", "-X", "utf8", "-m"]
    pip = [*run, "pip", "--disable-pip-version-check", "--no-input"]
    subprocess.run([*pip, "install", "--upgrade", *target], check=True, cwd=HERE)
    subprocess.run([*pip, "check"], check=True, cwd=HERE)

    def invoke(*opts):
        return subprocess.check_output([*run, "fpwin_mcp", *params, *opts], cwd=HERE, encoding="utf-8")

    if not args.skip_index:
        options = []
        for flag, folder in (("--help-dir", args.help_dir), ("--gr7-dir", args.gr7_dir)):
            if folder:
                options.extend([flag, str(folder.expanduser().resolve())])
        invoke("--build-index", *(options or ["--if-present"]))
    info = json.loads(invoke("--doctor"))
    expected_count = READ_ONLY_TOOLS if args.read_only else COPY_MODE_TOOLS
    if info["version"] != __version__ or len(info["tools"]) != expected_count:
        raise SystemExit("Unexpected version or incomplete tool list")
    print(f"FPWIN-MCP {info['version']} | {info['status']['mode']} | {len(info['tools'])} tools")
    sul = info["sul_native"]
    print("Pro7 SUL", sul["backend"], sul["note"] if sul["available"] else sul["reason"])
    native = info["gr7_native"]
    print(
        "GR7 native FPX",
        native["backend"],
        native.get("codec", native.get("note", native.get("reason"))),
    )
    manual = info["manual"]
    if manual["ready"]:
        print("Local index", manual["path"])
        for lang, meta in manual["languages"].items():
            print(
                f"{lang} {meta['version']} | {meta['topics']} topics | {len(meta['missing_topics'])} missing details"
            )
        for lang, meta in manual.get("gr7", {}).items():
            print(f"GR7 {lang} {meta['version']} | {meta['indexed_pages']}/{meta['pages']} pages")
    else:
        print("Offline manual unavailable. Use --help-dir or --gr7-dir with install.py.")
    for fmt in ("toml", "json"):
        path = HERE / f"fpwin.local.{fmt}"
        path.write_text(invoke("--config", fmt), encoding="utf-8", newline="\n")
        print(path)
    print("MCP handshake passed. No host configuration was changed.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode) from exc
