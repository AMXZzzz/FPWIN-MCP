"""Exercise complete synthetic GR7 files, independent reads and offline edits. No PLC, no IDE."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fpwin_mcp import __version__
from fpwin_mcp.fpx_defaults import MODELS
from fpwin_mcp.fpx_instructions import decode, matches, set_operand
from fpwin_mcp.fpx_project import export_spec, plan
from fpwin_mcp.fpx_trace import trace_project
from fpwin_mcp.gr7 import Gr7File
from fpwin_mcp.gr7_transfer import Transfers
from fpwin_mcp.ladder_watch import describe, ladder
from fpwin_mcp.mewtocol import Monitor, parse_target
from fpwin_mcp.project import check
from fpwin_mcp.workspace import Workspace


def networks():
    result = []
    for codes, args in [
        ([10, 18], ["DT0", "DT1", "DT8"]),
        ([15, 16], ["DT0", "DT8"]),
        ([40, 41, 45, 46], ["DT0", "DT8"]),
        ([42, 43, 47, 48, 50, 51, 52, 53], ["DT0", "DT4", "DT8"]),
        ([55, 56, 57, 58], ["DT8"]),
    ]:
        for code in codes:
            result.append(dict(stages=["R0"], outputs=[dict(function=f"F{code}", operands=args)]))
    result.append(
        dict(stages=[dict(compare="<", bits=32, left="DT0", right="DT4")], outputs=[dict(coil="R1")])
    )
    return result


def exercise(root, model, ws, files):
    spec = dict(model=model, programs=[dict(name="Main", networks=networks())])
    preview, _ = plan(spec)
    result = ws.create_gr7("Demo" + model, preview["plan_sha256"], spec)
    original = Path(result["path"])
    source = ws.read(original, gr7=True)
    native = source.native()
    check(export_spec(native)["matching_except_timestamps"], "spec round trip")
    nets = native.networks[0]
    check(len(nets) == 21 and all(matches(n, decode(n)) for n in nets), "word round trip")
    # F10: move two words. Change its destination while retaining all following networks.
    binary, _, _ = set_operand(native, "Main", 1, 1, 3, "DT12")
    changed = root / (model + "Edited.fpx")
    changed.write_bytes(binary)
    edited = Gr7File(changed.read_bytes(), ws.fpx_provider).native()
    check(decode(edited.networks[0][0])[-1]["operands"][-1] == "DT12", "operand")
    check(export_spec(edited)["matching_except_timestamps"], "edited spec round trip")
    check(original.read_bytes() == source.binary, "source changed")
    words = {f"DT{i}": 0 for i in range(14)}
    words.update(DT0=0x84, DT4=0x12, DT8=0x84)
    # Both scans use a separate snapshot. No output or input is connected to hardware.
    for program, expected in ((native, 0), (edited, 0x84)):
        scan = trace_project(program, dict(R0=True), dt_values=words.copy())
        check(scan["final_dt"]["DT12"] == expected and not scan["final_bits"]["R1"], "scan")
    watch = describe(nets[-1], "Main", 21, source.sha256)
    peer = Monitor(parse_target("--simulate --watch --read-dt 0:5 --contacts R1".split()))
    peer.peer.words.update({0: 0xFFFF, 1: 0xFFFF, 4: 0x12})
    sample = ladder(peer, watch)["samples"][0]
    check(sample["cells"][0]["sample_condition"] and not sample["cells"][0]["value"], "compare")
    fresh = root / (model + "Saved.fpx")
    task = files.prepare(str(changed), uploaded=str(original), expected_readback=str(fresh))
    fresh.write_bytes(binary)
    review = files.verify(task["staged_id"], plan_id=task["plan_id"])
    check(
        review["planned_readback"] and review["exact_file_match"] and review["program_match"] is None,
        "archive",
    )
    restore = files.prepare(backup_id=task["backup_id"], uploaded=str(fresh))
    check(Path(restore["staged_path"]).read_bytes() == source.binary, "restore")
    return dict(
        model=model,
        networks=len(nets),
        steps=preview["steps"],
        verified=True,
        edited=True,
        byte_restore=True,
        outputs_checked=True,
    )


def catalog_networks():
    """Independent operand list, with disjoint REAL sources and shift destinations."""
    result = []
    for numbers, args in [
        ((5, 6), "DT0 H101 DT16"),
        ((7, 8), "DT0 DT4 DT16"),
        ((60, 61, 345), "DT0 DT4"),
        ((62, 63, 96, 97, 346), "DT0 DT4 DT8"),
        ((69, 347), "DT0 DT4 DT8 DT16"),
        ((89, 105, 106), "DT16"),
        ((90, 92), "DT0 K5 DT16"),
        (
            (
                91,
                314,
                315,
                316,
                317,
                318,
                319,
                320,
                321,
                322,
                324,
                325,
                327,
                329,
                330,
                331,
                333,
                334,
                335,
                336,
                337,
                338,
            ),
            "DT0 DT16",
        ),
        ((93, 94), "DT0 K4 DT16"),
        ((100, 101, 102, 103), "DT16 K3"),
        ((108, 109), "DT16 DT19 K7"),
        ((110, 111, 112, 113), "DT16 DT19"),
        ((309,), "float_bits:403567E0 DT16"),
        ((323,), "DT0 DT4 DT16"),
    ]:
        for n in numbers:
            result.append(dict(stages=["X0"], outputs=[dict(function=f"F{n}", operands=args.split())]))
    return result


def catalog_file(root, model, ws, files):
    nets = catalog_networks()
    spec = dict(model=model, programs=[dict(name="Main", networks=nets)])
    preview, _ = plan(spec)
    result = ws.create_gr7("Catalog" + model, preview["plan_sha256"], spec)
    original = Path(result["path"])
    source = ws.read(original, gr7=True)
    native = source.native()
    check(export_spec(native)["matching_except_timestamps"], "catalog spec")
    check(len(native.networks[0]) == len(nets) == 55, "catalog count")
    for n, expected in zip(native.networks[0], nets, strict=True):
        ops = decode(n)
        check(
            matches(n, ops)
            and ops[-1]["operands"] == expected["outputs"][0]["operands"]
            and ops[-1]["mnemonic"] == expected["outputs"][0]["function"],
            "catalog operands",
        )
    binary, _, _ = set_operand(native, "Main", 1, 1, 3, "DT20")
    edited = Gr7File(binary, ws.fpx_provider).native()
    check(export_spec(edited)["matching_except_timestamps"], "edited catalog spec")
    check(decode(edited.networks[0][0])[-1]["operands"][-1] == "DT20", "catalog edit")
    values = {f"DT{i}": 0 for i in range(21)}
    values.update(DT0=2, DT1=0x3E80, DT5=0x3F40, DT9=0x3F80)
    for program, expect in ((native, 0), (edited, 2)):
        scan = trace_project(program, dict(X0=True), dt_values=values.copy(), limit=50)
        check(scan["final_dt"]["DT20"] == expect and scan["total"] == 2 * len(nets), "catalog scan")
    check(original.read_bytes() == source.binary, "original changed")
    return dict(
        model=model,
        networks=len(nets),
        steps=preview["steps"],
        verified=True,
        edited=True,
        scan_events=scan["total"],
    )


def check_converted_bodies():
    """Reference extracted from both offline imports. No application source shipped."""
    from fpwin_mcp.ld_gr_redraw import _draw

    digest = hashlib.sha256()
    specs = catalog_networks()
    for spec in specs:
        op = spec["outputs"][0]
        if op["function"] == "F309":
            op["operands"][0] = "REAL#3.5"
        _, body = _draw(**spec, newline="\r\n")
        digest.update(body.encode("utf8"))
    check(
        digest.hexdigest() == "2d0de93062a5c14c6d6e0f869e250d8a1308560c17ddb90121138ea281109366",
        "LD_GR differs from Pro7 7.7.5 FP0R16 / FP-XH import",
    )
    return len(specs)


def run(vendor=False, catalog=False):
    with TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        key = None
        if not vendor:
            key = root / "synthetic.fpxparam"
            key.write_bytes(os.urandom(32))
        archive = root / "backups"
        archive.mkdir()
        files = Transfers(Workspace([root], read_only=True), archive, archive_only=True)
        ws = Workspace([root], output=root / "copies", fpx_profile=key)
        return dict(
            version=__version__,
            hardware_access=False,
            ide_started=False,
            backend="panasonic" if vendor else "synthetic",
            converted_bodies=check_converted_bodies() if catalog else None,
            models=[(catalog_file if catalog else exercise)(root, m, ws, files) for m in MODELS],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--vendor-files",
        action="store_true",
        help="Use an installed compatible Panasonic file component for the temporary files.",
    )
    parser.add_argument(
        "--catalog", action="store_true", help="Exercise the 55 additional restricted F instructions."
    )
    args = parser.parse_args()
    print(json.dumps(run(args.vendor_files, args.catalog), indent=2))
