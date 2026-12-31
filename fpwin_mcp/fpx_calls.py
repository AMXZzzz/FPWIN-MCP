"""Canonical GR7 subroutine markers, labels and bounded direct-DT loops."""

import re
import struct
from collections import defaultdict

from .fpx import CELL
from .fpx_instructions import STEP_OPS, _record, decode, flow, matches
from .fpx_parallel import WIRE, _tree, compile_parallel
from .fpx_runtime import TIMED
from .project import check

DEVICES = {"LBL": 10, "SUB": 11, "CALL": 24, "ED": 27, "RET": 30}
BRANCHES = set(DEVICES) | {"LOOP"}
MARKERS = {"LBL", "SUB", "ED", "RET"}
KEYS = {"call", "sub", "end_main", "return", "label", "loop"}
MARKER_KEYS = {"SUB": "sub", "ED": "end_main", "RET": "return", "LBL": "label"}


def _identifier(n):
    check(type(n) is int and 0 <= n <= 255, "控制编号应为 0..255")
    return n


def compile_branch(item):
    if set(item) == {"loop", "counter", "stages"}:
        counter = item["counter"]
        check(
            isinstance(counter, str)
            and re.fullmatch(r"DT(?:0|[1-9][0-9]{0,4})", counter)
            and int(counter[2:]) <= 65535,
            "LOOP 需直接 DT 计数器",
        )
        group = [
            (_identifier(item["loop"]), 9, 0, 25, 0, 0, 0x1211, 4, 0),
            (int(counter[2:]), 9, 0, 21, 1, 0, 0x2211, 65535, 65535),
        ]
        return compile_parallel(item["stages"], [{}], process_output=group)
    if set(item) == {"call", "stages"}:
        group = [(_identifier(item["call"]), 10, 0, DEVICES["CALL"], 1, 0, 0x1111, 2, 0)]
        return compile_parallel(item["stages"], [{}], process_output=group)
    for mnemonic, key in MARKER_KEYS.items():
        if set(item) != {key}:
            continue
        if mnemonic in ("ED", "RET"):
            check(item[key] is True, "ED、RET 需要 true")
            number = 0
        else:
            number = _identifier(item[key])
        cell = (number, 10, 0, DEVICES[mnemonic], 1, 0, 0x1111, 1, 0)
        return struct.pack(">H", *_record([cell])), CELL.pack(*WIRE) * 9 + CELL.pack(*cell)
    raise ValueError("控制网络字段不完整或多余")


def definition(net):
    if net.image[:2] != b"\x02\x00" or not net.count:
        return None
    ops = decode(net)
    last = ops[-1]
    m = last["mnemonic"]
    if m not in BRANCHES or not matches(net, ops):
        return None
    try:
        if m in MARKERS and len(ops) == 1:
            row = {MARKER_KEYS[m]: int(last["operands"][0]) if last["operands"] else True}
        elif m in ("CALL", "LOOP"):
            row = _tree(ops, process_sink=True)
        else:
            return None
        return row if compile_branch(row) == (net.words, net.image[12:]) else None
    except ValueError:
        return None


def validate_project(native):
    return _inspect(
        [
            (i, block, nets)
            for i, (block, nets) in enumerate(zip(native.programs, native.networks, strict=True), 1)
        ]
    )[1]


def _inspect(blocks, *, standalone=False, repeat_timing=False):
    program = []
    for pb, block, nets in blocks:
        for n, net in enumerate(nets, 1):
            if not net.count:
                continue
            ops = decode(net)
            if not block["enabled"]:
                check(not any(op["mnemonic"] in BRANCHES for op in ops), "控制结构仅可在启用块中创建")
                continue
            check(
                net.image[:2] == b"\x02\x00" and matches(net, ops, step_ladder=True),
                f"PB{pb} 第 {n} 网控制边界未核实",
            )
            graph = flow(ops, step_ladder=True)
            program.append(
                (
                    pb,
                    block["name"],
                    n,
                    ops,
                    None,
                    {s["offset"]: s["condition"] for s in graph["outputs"]},
                )
            )
    return program, link(program, standalone=standalone, repeat_timing=repeat_timing)


def regions(blocks, *, repeat_timing=False):
    """Report subroutine locations in original PB coordinates. No code is run."""
    program, _ = _inspect(
        [(pb, dict(name=name, enabled=True), nets) for pb, name, nets in blocks],
        standalone=True,
        repeat_timing=repeat_timing,
    )
    entries = []
    for pb, _, number, ops, _, _ in program:
        for op in ops:
            m = op["mnemonic"]
            if m == "SUB":
                entries.append(
                    dict(
                        pb=pb,
                        subroutine=int(op["operands"][0]),
                        start=number,
                        end=None,
                        calls=[],
                        loops=[],
                    )
                )
            elif entries and entries[-1]["end"] is None:
                if m == "RET":
                    entries[-1]["end"] = number
                elif m in ("CALL", "LOOP"):
                    entries[-1]["calls" if m == "CALL" else "loops"].append(int(op["operands"][0]))
    return entries


def select_region(blocks, subroutine, *, repeat_timing=False):
    check(len(blocks) == 1, "单独调用 SUB 请用 programs 指定一个启用的 PB")
    target = _identifier(subroutine)
    entries = {r["subroutine"]: r for r in regions(blocks, repeat_timing=repeat_timing)}
    check(target in entries, "请指定同一 PB 内完整的 SUB")
    # link() validates the call graph before this traversal. Keep the selected
    # entry first even when its callees precede it in the original block.
    order = []

    def include(label):
        if label not in order:
            order.append(label)
            for callee in entries[label]["calls"]:
                include(callee)

    include(target)
    return [n for label in order for n in range(entries[label]["start"], entries[label]["end"] + 1)]


def link(program, *, isolated=False, standalone=False, repeat_timing=False, step_calls=False):
    """Annotate a fresh decoded program, never the underlying PB or published layouts."""
    if not any(op["mnemonic"] in BRANCHES for _, _, _, ops, _, _ in program for op in ops):
        return {}
    calls, loops = [], []
    labels, bodies = {}, {}
    targets = defaultdict(set)
    inside = False
    ended = isolated or (standalone and program[0][3][0]["mnemonic"] == "SUB")
    master = 0
    protected = [0]
    sub = None
    for pc, (pb, _, num, ops, _, outputs) in enumerate(program):
        forbidden = False
        for op in ops:
            m, args = op["mnemonic"], op["operands"]
            if m in ("SSTP", "STPE"):
                inside = m == "SSTP"
            if m in ("MC", "MCE"):
                master += 1 if m == "MC" else -1
            # Only explicit, isolated scans can revisit edge or timer sites.
            # Native project validation keeps the single-visit restriction.
            edge = m in ("DF", "DF/") or m.endswith(("↑", "↓"))
            if m in STEP_OPS | {"MC", "MCE", "ALT"} or ((edge or m in TIMED) and not repeat_timing):
                forbidden = True
                check(
                    sub is None
                    or (
                        (standalone or (isolated and bodies[sub] == 0))
                        and m not in STEP_OPS | {"MC", "MCE"}
                    ),
                    "子程序内的计时、边沿、步进或 MC 时序未核实",
                )
            if m in MARKERS:
                check(
                    len(ops) == 1 and not inside and not master and op["column"] == 10,
                    f"PB{pb} 第 {num} 网 {m} 须独占网络并在控制区外",
                )
            if m == "ED":
                check(not ended, "ED 重复")
                ended = True
            elif m == "SUB":
                sub_id = args[0]
                check(
                    ended and sub is None and sub_id not in bodies,
                    "SUB 需在 ED 之后、不能嵌套定义或重复",
                )
                sub = sub_id
                bodies[sub] = pc
            elif m == "RET":
                check(sub is not None, "RET 缺少 SUB")
                if isolated and bodies[sub] == 0:
                    op["isolated_return"] = True
                sub = None
            else:
                check(not ended or sub is not None, "ED 之后只能写完整的 SUB 至 RET")
                if m in ("CALL", "LOOP"):
                    check(
                        outputs[op["offset"]] is not None
                        and (not inside or (step_calls and m == "CALL"))
                        and not master,
                        f"PB{pb} 第 {num} 网 {m} 需要控制区外的使能条件",
                    )
                if m == "CALL":
                    calls.append(op)
                    targets[sub].add(args[0])
                elif m == "LBL":
                    check(args[0] not in labels, "LBL 编号重复")
                    labels[args[0]] = (pb, sub, pc)
                elif m == "LOOP":
                    check(
                        op is ops[-1] and len(args) == 2 and re.fullmatch(r"DT[0-9]+", args[1]),
                        "LOOP 仅跟踪末项且使用直接 DT",
                    )
                    loops.append((pb, sub, pc, op))
        if sub is not None:
            check(program[bodies[sub]][0] == pb, "SUB 和 RET 必须在同一 PB")
        elif ops[0]["mnemonic"] == "RET":
            check(pc and program[pc - 1][0] == pb, "RET 不能跨 PB")
        protected.append(protected[-1] + int(forbidden))
    check(sub is None, "子程序未以 RET 闭合")
    if isolated:
        check(
            bodies and program[0][3][0]["mnemonic"] == "SUB" and program[-1][3][-1]["mnemonic"] == "RET",
            "隔离子程序不完整",
        )
    for op in calls:
        target = op["operands"][0]
        check(target in bodies, f"CALL {target} 找不到 SUB")
        op["target_pc"] = bodies[target]
    for pb, region, pc, op in loops:
        key = op["operands"][0]
        check(key in labels and labels[key][:2] == (pb, region), "LOOP 缺少同一区域的 LBL")
        dest = labels[key][2]
        a, b = sorted((pc, dest))
        check(protected[b + 1] == protected[a], "LOOP 不跨计时、边沿、步进和 MC 区域")
        op["target_pc"] = dest

    depth = {}

    def visit(node, stack):
        check(node not in stack and len(stack) < 5, "子程序递归或调用深度超过 5 层")
        if node not in depth:
            depth[node] = 1 + max((visit(other, stack + (node,)) for other in targets[node]), default=0)
        check(len(stack) + depth[node] <= 5, "子程序调用深度超过 5 层")
        return depth[node]

    for key in bodies:
        visit(key, ())
    return dict(
        subroutines=len(bodies),
        calls=len(calls),
        labels=len(labels),
        loops=len(loops),
        max_call_depth=max(depth.values(), default=0),
    )
