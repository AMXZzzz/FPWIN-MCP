"""Check GR7 offline scan continuation under explicit synthetic inputs. No PLC or IDE session."""

from __future__ import annotations

import argparse
import json
from copy import deepcopy
from pathlib import Path

from fpwin_mcp import __version__
from fpwin_mcp.fpx_trace import blockers, requirements, trace_project
from fpwin_mcp.gr7_simulator import next_image
from fpwin_mcp.project import check
from fpwin_mcp.workspace import Workspace


def _inputs(native, policy, linear):
    image = dict(bit_values={}, dt_values={}, edge_memory={}, zero_timer_mode=policy)
    words = {}
    offset = 0
    while offset is not None:
        page = requirements(native, offset=offset, limit=500, zero_timer_mode=policy)
        check(not page["indexed_addresses"], "indexed_dt")
        for item in page["items"]:
            if not item["initial"]:
                continue
            kind = item["kind"]
            key = item["address"]
            if kind == "position_state.words":
                words[key] = 0
            else:
                image[kind][key] = 0 if kind == "dt_values" else False
        offset = page["next_offset"]
    if linear:
        check(bool(page["linear_coordinates"]), "no_linear_channels")
        for key in page["linear_coordinates"]:
            words.setdefault(key, 0)
    if words or linear:
        image["position_state"] = dict(mode="linear" if linear else "requests", words=words)
    return image, page


def _run(native, initial, cycles, step_ms, batch):
    image = deepcopy(initial)
    elapsed = 0
    for start in range(0, cycles, batch):
        count = min(cycles - start, batch)
        result = trace_project(
            native, **image, scans=[{} for _ in range(count)], elapsed_ms=[step_ms] * count, limit=1
        )
        check(not result["hardware_access"] and not result["live_verified"], "offline only")
        check(result["cycles"] == count, "incomplete batch")
        elapsed += result["duration_ms"]
        # Exercise the same JSON round trip that separates client calls.
        image = json.loads(json.dumps(next_image(result, image), allow_nan=False))
    check(elapsed == cycles * step_ms, "elapsed time mismatch")
    return image


def verify(native, *, cycles=32, step_ms=10, policy="strict", linear=False):
    """Use false/zero initial values and no external transitions. Return only aggregate counts."""
    check(type(cycles) is int and 2 <= cycles <= 256, "cycles")
    check(type(step_ms) is int and 1 <= step_ms <= 60000, "step_ms")
    check(type(linear) is bool and policy in ("strict", "immediate"), "policy")
    strict = blockers(native, limit=1)
    active = strict if policy == "strict" else blockers(native, limit=1, zero_timer_mode=policy)
    report = dict(
        version=__version__,
        status="blocked",
        synthetic_zero=True,
        zero_timer_mode=policy,
        position_mode="linear" if linear else "requests",
        strict_blockers=strict["total"],
        blockers=active["total"],
        categories=active["by_category"],
        hardware_access=False,
        live_verified=False,
    )
    if active["total"]:
        return report
    image, page = _inputs(native, policy, linear)
    steps = sum(p["steps"] for p in native.programs if p["enabled"])
    check(0 < steps <= 65535, "program size")
    batch = min(cycles, 131072 // steps)
    small = max(1, batch // 2)
    first = _run(native, image, cycles, step_ms, batch)
    second = _run(native, image, cycles, step_ms, small)
    keys = (first.keys() | second.keys()) - {"zero_timer_mode"}
    checks = {k: k in first and k in second and first[k] == second[k] for k in sorted(keys)}
    return report | dict(
        status="consistent" if all(checks.values()) else "different",
        inputs=page["inputs_by_kind"],
        modeled=page["modeled"],
        blocks=len(page["program_order"]),
        cycles=cycles,
        duration_ms=cycles * step_ms,
        batch_sizes=[batch, small],
        equal_final_state=checks,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument(
        "--synthetic-zero",
        required=True,
        action="store_true",
        help="Assume zero/false initial inputs and no input transitions.",
    )
    parser.add_argument("--cycles", type=int, default=32)
    parser.add_argument("--step-ms", type=int, default=10)
    parser.add_argument("--zero-timer-mode", choices=("strict", "immediate"), default="strict")
    parser.add_argument("--linear", action="store_true", help="Approximate FP-XH linear positioning.")
    args = parser.parse_args()
    try:
        path = args.file.resolve(strict=True)
        check(path.suffix.casefold() == ".fpx" and path.is_file(), "file")
        ws = Workspace([path.parent], read_only=True)
        doc = ws.read(path, gr7=True)
        result = verify(
            doc.native(),
            cycles=args.cycles,
            step_ms=args.step_ms,
            policy=args.zero_timer_mode,
            linear=args.linear,
        )
    except Exception as exc:
        # Do not disclose paths, point names or code from PLC projects.
        result = dict(
            status="unverified", error=type(exc).__name__, hardware_access=False, live_verified=False
        )
    print(json.dumps(result, indent=2))
    return {"consistent": 0, "different": 1}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
