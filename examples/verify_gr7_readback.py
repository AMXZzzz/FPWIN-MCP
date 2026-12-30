"""Verify two saved GR7 files through a read-only MCP session. Emit only a JSON summary."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from collections import Counter
from pathlib import Path

from fpwin_mcp.fpx_instructions import decode
from fpwin_mcp.fpx_program import _read_body

if __package__:
    from .verify_v021 import server
else:
    # Isolated embedded Python excludes the script directory from sys.path.
    from runpy import run_path

    server = run_path(str(Path(__file__).resolve().with_name("verify_v021.py")))["server"]

CHECKS = (
    "same_except_timestamps",
    "same_profile",
    "same_pb_order",
    "same_enable_flags",
    "same_word_stream",
    "same_network_boundaries",
    "same_program_words",
    "same_grids",
    "same_program_sections",
    "same_address_comments",
    "same_network_comment_section",
    "same_network_comments",
)
TOTALS = (
    "networks",
    "steps",
    "zero_step_networks",
    "zero_start_networks",
    "instructions",
    "ed_instructions",
    "raw_instructions",
    "raw_words",
    "unknown_instruction_networks",
    "structural_instructions",
    "structural_words",
    "structural_networks",
)


def require(ok):
    if not ok:
        raise ValueError("inconsistent readback")


async def _block(call, index, program, stream):
    # PB ordinals also work for duplicate labels. Never pass real labels to the CLI.
    inspect = "inspect_gr7_program_body"
    pb = await call(inspect, name=f"#{index}", view="layouts", include_bytes=True, limit=1)
    body = pb["body"]
    rebuilt = await call(inspect, body=body, view="layouts", limit=1)
    code, drawing = (bytes.fromhex(body[k]) for k in ("code_hex", "drawing_hex"))
    for data, key in ((code, "code_sha256"), (drawing, "drawing_sha256")):
        require(hashlib.sha256(data).hexdigest() == pb[key] == rebuilt[key])
    require(
        all(
            pb[k] == rebuilt[k]
            for k in ("steps", "total", "zero_start_networks", "reassembled", "structural_networks")
        )
    )
    # Repeat the counts from the two actual exported byte arrays, independently of the
    # project summary. The server verifies the reconstructed arrays byte for byte.
    nets = _read_body(code, drawing)
    stats = Counter()
    ends_with_ed = False
    for net in nets:
        stream.update(net.words)
        stats["steps"] += net.count
        stats["zero_step_networks"] += not net.count
        stats["zero_start_networks"] += net.logical_start is not None
        ops = decode(net)
        if net.count:
            ends_with_ed = bool(ops and ops[-1].get("mnemonic") == "ED")
        stats["ed_instructions"] += sum(op.get("mnemonic") == "ED" for op in ops)
        stats["instructions"] += len(ops)
        stats["unknown_instruction_networks"] += any(op["source"] == "raw" for op in ops)
        stats["structural_networks"] += any(op.get("structural_only") for op in ops)
        for op in ops:
            if op["source"] == "raw":
                stats["raw_instructions"] += 1
                stats["raw_words"] += len(op["words"])
            if op.get("structural_only"):
                stats["structural_instructions"] += 1
            if op["source"] == "structural":
                stats["structural_words"] += len(op["words"])
    stats["networks"] = len(nets)
    require(len(nets) == pb["total"] == program["networks"])
    require(stats["steps"] == pb["steps"] == program["steps"])
    require(stats["zero_step_networks"] == len(nets) - program["networks_with_steps"])
    require(stats["zero_start_networks"] == pb["zero_start_networks"])
    return dict(
        pb=index,
        code_bytes=len(code),
        drawing_bytes=len(drawing),
        code_sha256=pb["code_sha256"],
        drawing_sha256=pb["drawing_sha256"],
        byte_roundtrip=pb["reassembled"],
        ends_with_ed=ends_with_ed,
        **{k: stats[k] for k in TOTALS},
    )


async def _side(call, path, summary, ide_steps):
    opened = await call("open_project", path=str(path))
    project = await call("get_gr7_program")
    require(opened["sha256"] == project["sha256"] == summary["sha256"])
    require(project["profile_code"] == summary["profile_code"])
    stream = hashlib.sha256()
    blocks = [await _block(call, i, p, stream) for i, p in enumerate(project["programs"], 1)]
    totals = {k: sum(row[k] for row in blocks) for k in TOTALS}
    require(len(blocks) == summary["programs"])
    require(stream.hexdigest() == summary["word_stream_sha256"])
    require(totals["networks"] == project["total_networks"] == summary["networks"])
    require(totals["steps"] == project["steps"] == summary["steps"])
    require(totals["zero_step_networks"] == project["total_networks"] - project["networks_with_steps"])
    require(totals["instructions"] == project["instruction_count"])
    require(totals["raw_instructions"] == project["instruction_counts"].get("raw", 0))
    for kind in ("raw", "structural"):
        require(totals[kind + "_words"] == project["instruction_words"].get(kind, 0))
    for key in ("zero_start_networks", "unknown_instruction_networks", "structural_networks"):
        require(totals[key] == project[key])
    return dict(
        sha256=summary["sha256"],
        profile_code=summary["profile_code"],
        programs=len(blocks),
        **totals,
        all_pb_roundtrips=all(row["byte_roundtrip"] for row in blocks),
        ide_minus_pb_steps=None if ide_steps is None else ide_steps - totals["steps"],
        blocks=blocks,
    )


async def run(reference, readback, ide_steps=None, fpx_profile=None):
    paths = [Path(name).expanduser().resolve(strict=True) for name in (reference, readback)]
    require(all(p.is_file() and p.suffix.lower() == ".fpx" for p in paths))
    require(ide_steps is None or (type(ide_steps) is int and ide_steps >= 0))
    args = ["--read-only"]
    for root in dict.fromkeys(p.parent for p in paths):
        args.extend(["--root", str(root)])
    if fpx_profile is not None:
        profile = Path(fpx_profile).expanduser().resolve(strict=True)
        require(profile.is_file())
        args.extend(["--fpx-profile", str(profile)])
    async with server("fpwin_mcp", *args) as (version, call):
        diff = await call(
            "compare_gr7_readback",
            reference_path=str(paths[0]),
            readback_path=str(paths[1]),
            alignment_offset=0,
            limit=1,
        )
        a = await _side(call, paths[0], diff["reference"], ide_steps)
        b = await _side(call, paths[1], diff["readback"], ide_steps)
    for path, side in zip(paths, (a, b), strict=True):
        with path.open("rb") as src:
            require(hashlib.file_digest(src, "sha256").hexdigest() == side["sha256"])
    # The two reports include counts over every row, regardless of their current page.
    align = diff["alignment"]
    first = diff["first_program_difference"]
    checks = {k: diff[k] for k in CHECKS}
    checks["same_pb_bytes"] = [(p["code_sha256"], p["drawing_sha256"]) for p in a["blocks"]] == [
        (p["code_sha256"], p["drawing_sha256"]) for p in b["blocks"]
    ]
    changed = (
        diff["total"] != diff["counts"].get("timestamps", 0)
        or bool(diff["changed_sections"])
        or not all(checks.values())
    )
    verified = a["all_pb_roundtrips"] and b["all_pb_roundtrips"]
    return dict(
        status="different" if changed else "match" if verified else "unverified",
        version=version,
        reference=a,
        readback=b,
        ide_steps=ide_steps,
        same_binary=diff["same_binary"],
        **checks,
        changed_sections=diff["changed_sections"],
        other_changed_sections=[n for n in diff["changed_sections"] if n not in (2, 3, 40, 61, 62)],
        first_program_difference={k: first.get(k) for k in ("pb", "network", "word_offset")}
        if first
        else None,
        timestamps=dict(
            same=diff["same_timestamps"],
            same_bytes=diff["same_timestamp_bytes"],
            reference=diff["reference"]["timestamps"],
            readback=diff["readback"]["timestamps"],
        ),
        alignment={k: align[k] for k in ("complete", "ambiguous", "budget_exhausted", "counts")},
        hardware_access=False,
        provenance_verified=False,
        live_verified=False,
        restore_verified=False,
        note="File comparison only. IDE steps are user supplied. No cause for a count difference or behavioral equivalence is inferred.",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("reference", type=Path)
    parser.add_argument("readback", type=Path)
    parser.add_argument(
        "--ide-steps", type=int, help="Reported IDE count for separate arithmetic comparison"
    )
    parser.add_argument(
        "--fpx-profile", type=Path, help="Optional local FPX profile for the file backend"
    )
    args = parser.parse_args()
    try:
        result = asyncio.run(run(**vars(args)))
    except Exception:
        # MCP errors may contain a filename, source code or PB labels.
        result = dict(
            status="unverified",
            hardware_access=False,
            error="Check file access, FPX backend and PB integrity. Verification incomplete.",
        )
    print(json.dumps(result, indent=2))
    return {"match": 0, "different": 1, "unverified": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
