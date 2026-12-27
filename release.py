"""Create a source ZIP, wheel and optional offline kit from a clean Git commit."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
from pathlib import Path

from fpwin_mcp import __version__

HERE = Path(__file__).resolve().parent
PREFIX = "FPWIN-MCP/"
BASENAME = f"FPWIN-MCP-{__version__}"
README_ASSETS = {
    PREFIX + "docs/assets/readme-header.svg",
    PREFIX + "docs/assets/readme-mark.svg",
    PREFIX + "docs/assets/readme-checks.svg",
    PREFIX + "docs/assets/readme-runtime.svg",
}
# Keep the exception to the no-project-files policy exact. Replacing an example
# with another project of the same name must fail the release build.
DEMO_SHA256 = {
    "Branch20.fpx": "0a42720f6f276d517755c25fb6a760ae248eac0ca551ef468d121c2583678b16",
    "Demo.sul": "0e195efdb43400b25fa624f256f47f650266a5f7031e6d2b7ad601974bbd1e89",
    "Legacy.pro": "0847467d32211f99d33fa3f86a54c8fbd34180c282348f885c9656e416f401d9",
    "Line_B.asc": "7447021f9a7693074c477a376b25758c9faef516be7e0274d865df1243a9565b",
    "Mixed.pro": "caa92750b83dcaca470529fee2d0a64364e81c5b534fb9a192164e7e3affac97",
    "Parallel.fpx": "a9d932833b95246299b0d244a2cf8a5d4d84924cd865e4df7f28deb51de0fcda",
    "Process.fpx": "c9eb1cc401161db0deb817d2246ba9c049642ee1d115696990fc2185cabdb33f",
    "Sequence.pro": "7c7981597beeb97f3e8c6d8d6f2e69e468860af94456b8026fa160dbe2ee001f",
    "Reference.asc": "05a9c947568a5518897b9cabba636aa30580ba470b86d5e575ae04e541ba86fa",
}


def package_demo(source, output):
    """Check the Git archive before producing a separate, self-contained demo ZIP."""
    root = PREFIX + "demo/"
    names = {root + f for f in (*DEMO_SHA256, "README.md")}
    files = [f for f in source.namelist() if f.startswith(root) and not f.endswith("/")]
    if len(files) != len(names) or set(files) != names:
        raise SystemExit("Missing, duplicate or unreviewed files in demo/")
    for name, expected in DEMO_SHA256.items():
        if hashlib.sha256(source.read(root + name)).hexdigest() != expected:
            raise SystemExit(f"Demo file changed: {name}")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.writestr(f.removeprefix(PREFIX), source.read(f))
    return names


def checksums(files):
    return "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(files))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--offline", action="store_true", help="Bundle wheels for the current interpreter and platform"
    )
    parser.add_argument(
        "--wheels", type=Path, help="Resolve dependencies only from this local directory"
    )
    args = parser.parse_args()
    if args.wheels and not args.offline:
        parser.error("--wheels requires --offline")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=HERE):
        parser.error("Commit or set aside pending changes before packaging")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=HERE, text=True).strip()
    dist = HERE / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        source = tmp / f"{BASENAME}-source.zip"
        demo = tmp / f"{BASENAME}-demo.zip"
        subprocess.run(
            ["git", "archive", "--format=zip", "--prefix=" + PREFIX, "--output", str(source), revision],
            check=True,
            cwd=HERE,
        )
        with zipfile.ZipFile(source) as z:
            reviewed = package_demo(z, demo)
            missing = README_ASSETS.difference(z.namelist())
            if missing:
                raise SystemExit(f"Missing README assets in source package: {sorted(missing)}")
            for f in z.namelist():
                if f.endswith("/") or f == PREFIX + ".gitignore" or f in README_ASSETS or f in reviewed:
                    continue
                if Path(f).suffix.lower() not in (".py", ".md", ".toml") and f not in (
                    PREFIX + ".gitattributes",
                    PREFIX + "fpwin_mcp/ProjectFileCodec.cs",
                    PREFIX + "fpwin_mcp/ComponentProbe.cs",
                    PREFIX + "examples/process.json",
                    PREFIX + "examples/ethernet.json",
                    PREFIX + "examples/sequence.json",
                    PREFIX + "examples/serial.json",
                ):
                    raise SystemExit(f"Unexpected tracked file {f}")
                if ".local." in f or any(t in Path(f).parts for t in ("work", "projects", ".venv")):
                    raise SystemExit(f"Refusing to distribute local data {f}")
            z.extractall(tmp)
        project = tmp / PREFIX
        subprocess.run(
            [sys.executable, "-m", "build", "--no-isolation", "--wheel", "--outdir", str(tmp)],
            cwd=project,
            check=True,
        )
        wheel = tmp / f"fpwin_mcp-{__version__}-py3-none-any.whl"
        outputs = [source, wheel, demo]
        if args.offline:
            platform = sysconfig.get_platform()
            tag = f"{sys.implementation.name}{sys.version_info.major}{sys.version_info.minor}"
            kit = tmp / f"{BASENAME}-{platform}-{tag}-offline.zip"
            repo = tmp / "wheelhouse"
            local = (
                ["--no-index", "--find-links", str(args.wheels.resolve(strict=True))]
                if args.wheels
                else []
            )
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "--disable-pip-version-check",
                    "download",
                    "--only-binary=:all:",
                    "--dest",
                    str(repo),
                    *local,
                    str(wheel),
                ],
                cwd=tmp,
                check=True,
            )
            all_wheels = sorted(repo.glob("*.whl"))
            shutil.copyfile(source, kit)
            with zipfile.ZipFile(kit, "a", compression=zipfile.ZIP_STORED) as z:
                for f in all_wheels:
                    z.write(f, PREFIX + "wheelhouse/" + f.name)
                z.writestr(PREFIX + "wheelhouse/SHA256SUMS", checksums(all_wheels))
            outputs.append(kit)
        manifest = tmp / "SHA256SUMS"
        manifest.write_text(checksums(outputs), encoding="utf-8", newline="\n")
        for output in [*outputs, manifest]:
            shutil.copyfile(output, dist / output.name)
            print(dist / output.name)
    print(f"Built from {revision}")


if __name__ == "__main__":
    main()
