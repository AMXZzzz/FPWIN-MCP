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
    PREFIX + "docs/assets/readme-mark.svg",
    PREFIX + "docs/assets/readme-checks.svg",
    PREFIX + "docs/assets/readme-runtime.svg",
}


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
        subprocess.run(
            ["git", "archive", "--format=zip", "--prefix=" + PREFIX, "--output", str(source), revision],
            check=True,
            cwd=HERE,
        )
        with zipfile.ZipFile(source) as z:
            missing = README_ASSETS.difference(z.namelist())
            if missing:
                raise SystemExit(f"Missing README assets in source package: {sorted(missing)}")
            for f in z.namelist():
                if f.endswith("/") or f == PREFIX + ".gitignore" or f in README_ASSETS:
                    continue
                if Path(f).suffix.lower() not in (".py", ".md", ".toml") and f not in (
                    PREFIX + ".gitattributes",
                    PREFIX + "fpwin_mcp/ProjectFileCodec.cs",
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
        outputs = [source, wheel]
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
