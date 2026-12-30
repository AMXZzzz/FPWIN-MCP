"""Reopen the synthetic projects from verify_v021.py and check every predicted scan offline."""

import argparse
import asyncio
import hashlib
import json
import random
from pathlib import Path

from verify_v021 import MODELS, require, server, wide_edits

DT = [f"DT{i}" for i in (10, 11, 20, 21, 22, 30, 31, 34, 35, 36, 37, 40, 41)]
INITIAL = [65535, -65535, -51, 0, 1, 4096]


def pair(value):
    buf = value.to_bytes(4, "little", signed=True)
    return [int.from_bytes(word, "little", signed=True) for word in (buf[:2], buf[2:])]


def expected(index, initial):
    """Closed-form reference. No PLC decoder, simulator or MCP calls."""
    rng = random.Random(21002 + index)
    frames = [{} for _ in range(256)]
    pulses = []
    for i in range(12):
        start = 21 * i + rng.randint(1, 9)
        pulses.append(start)
        frames[start] = {"X0": True}
        frames[start + rng.randint(1, 10)] = {"X0": False}
    inputs = dict(
        points=["R0", *DT],
        bit_values={"X0": False},
        dt_values=dict(zip(DT, pair(initial) + [0] * 11, strict=True)),
        edge_memory={"1/1/1": False},
        scans=frames,
    )
    records = [[], []]
    differences = []
    for t in range(len(frames)):
        n = sum(k <= t for k in pulses)
        active = t in pulses
        # F11 fills three words. F30 computes 33, F31 shifts it by one word.
        # The signed 16-bit words of the F33 quotient 432537 are -26215 and 6.
        extra = [3, 3, 3, 33, 0, 0, 33, 0, 0, -26215, 6] if n else [0] * 11
        old = pair(initial + n) + [0] * 11
        new = pair(initial * 2**n) + extra
        delta = {}
        for side, values in enumerate((old, new)):
            counts = [int(active)] * 2 + [int(active) * side] * 11
            records[side].append(
                dict(
                    cycle=t + 1,
                    values={"R0": active, **dict(zip(DT, values, strict=True))},
                    writes={"R0": 1, **dict(zip(DT, counts, strict=True))},
                )
            )
        for field in ("values", "writes"):
            left, right = (rows[-1][field] for rows in records)
            changes = {k: dict(before=v, after=right[k]) for k, v in left.items() if v != right[k]}
            if changes:
                delta[field] = changes
        if delta:
            differences.append(dict(cycle=t + 1, **delta))
    return inputs, pulses, records, differences


async def compare(call, inputs, differences, model):
    items = []
    token = None
    offset = 0
    while offset is not None:
        plan = await call(
            "inspect_gr7_batch",
            edits=wide_edits(),
            after_edge_memory=inputs["edge_memory"],
            **inputs,
            offset=offset,
            limit=47,
        )
        require(not (plan["staged"] or plan["saved"] or plan["hardware_access"]), "preview only")
        token = token or plan["batch_sha256"]
        c = plan["comparison"]
        require(plan["batch_sha256"] == token, "stable batch across pages")
        require(c["first_difference"] == differences[0]["cycle"] and c["cycles"] == 256, model)
        require(c["write_change_cycles"] == 12, "one write per rising edge")
        items.extend(c["items"])
        offset = c["next_offset"]
        require(offset is None or (c["items"] and offset == len(items) <= 256), "page progress")
    require(items == differences, f"{model} changed values and write counts")


async def run(folder):
    base = (folder / "copies").resolve(strict=True)
    paths = {}
    for model in MODELS:
        for kind in ("Base", "Pulse", "Wide"):
            name = f"{kind}_{model}"
            path = base / name / f"{name}.fpx"
            require(path.resolve(strict=True) == path, "expected synthetic file path")
            paths[kind, model] = path

    def hashes():
        return {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in paths.items()}

    original = hashes()
    results = {}
    async with server("fpwin_mcp", "--root", str(base), "--read-only") as (version, call):
        for index, (model, initial) in enumerate(zip(MODELS, INITIAL, strict=True)):
            inputs, pulses, expected_rows, differences = expected(index, initial)
            for side, kind in enumerate(("Pulse", "Wide")):
                await call("open_project", path=str(paths[kind, model]))
                if side == 0:
                    await compare(call, inputs, differences, model)
                rows = []
                for offset in range(0, 256, 57):
                    page = await call(
                        "trace_gr7_program", view="watch", **inputs, offset=offset, limit=57
                    )
                    require(page["cycles"] == 256 and not page["hardware_access"], "offline scans")
                    rows.extend({k: r[k] for k in ("cycle", "values", "writes")} for r in page["items"])
                require(rows == expected_rows[side], f"{model} {kind} readback")
            results[model] = dict(
                initial=initial,
                rising_cycles=[t + 1 for t in pulses],
                cycles=256,
                devices=len(inputs["points"]),
                differences=len(differences),
                write_change_cycles=12,
                matched=True,
            )
    require(hashes() == original, "all input files unchanged")
    return dict(
        version=version,
        cases=results,
        scan_pairs=256 * len(results),
        changed_source_files=0,
        connected_to_plc=False,
        started_ide=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="The original --write-fpx directory")
    print(json.dumps(asyncio.run(run(parser.parse_args().folder)), indent=2))
