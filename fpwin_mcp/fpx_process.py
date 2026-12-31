"""GR7 step ladder navigation and same-size process renumbering.

The measured transition is NSTL. A path describes possible control flow,
never a PLC trace.
"""

from __future__ import annotations

import struct
from collections import Counter, defaultdict, deque

from .fpx import CELL, addr, device_address
from .fpx_instructions import STEP_OPS, assemble, decode, fixed_structure, flow, matches, writable_basic
from .fpx_parallel import EMPTY, WIRE, _tree, compile_parallel
from .manual import page
from .project import check

NEXT = "NSTL"
TAGS = {"SSTP": 0x0216, NEXT: 0x0229}
PROCESS_KEYS = {"process", "next_process", "clear_processes", "end_processes"}


def _number(value):
    check(type(value) is int and 0 <= value <= 999, "步进编号应为 0..999")
    return value


class ProcessState:
    """One offline scan image. Enter a target on reaching its SSTP in file order.

    Exit processing is separated from execution. OT and timer reset on the
    clearing pass, while held bits and edge history survive a skipped process.
    """

    def __init__(self, program, previous=None, *, across_blocks=False):
        self.defined = set()
        targets = set()
        inside = False
        owner = None
        has_steps = False
        master_depth = 0
        for pb, _, _, ops, _, _ in program:
            for op in ops:
                m = op["mnemonic"]
                if m in ("MC", "MCE"):
                    check(not inside, "步进区域内的 MC 时序未核实")
                    master_depth += 1 if m == "MC" else -1
                if m not in STEP_OPS:
                    continue
                check(not master_depth, "MC 区域内的步进时序未核实")
                has_steps = True
                if m == "SSTP":
                    n = int(op["operands"][0])
                    check(n not in self.defined, "步进起点编号重复")
                    check(across_blocks or not inside or owner == pb, "步进区域不能跨 PB")
                    self.defined.add(n)
                    inside = True
                    owner = pb
                elif m == "STPE":
                    check(inside and (across_blocks or owner == pb), "STPE 缺少同一 PB 的 SSTP")
                    inside = False
                elif m == NEXT:
                    targets.add(int(op["operands"][0]))
        check(not inside and (not has_steps or self.defined), "步进区域未闭合")
        self.unresolved = sorted(targets - self.defined)
        check(across_blocks or not self.unresolved, "步进转换目标未定义或不在所选 PB 内")
        self.active = set()
        self.pending = set()
        self.initial = set()
        if previous is not None:
            check(
                isinstance(previous, dict) and set(previous) == {"active", "pending", "initial"},
                "process_state 需传回 active、pending 和 initial",
            )
            for k in ("active", "pending", "initial"):
                v = previous[k]
                check(
                    isinstance(v, list)
                    and len(v) <= len(self.defined)
                    and all(type(n) is int and n in self.defined for n in v)
                    and len(v) == len(set(v)),
                    "步进状态含未知或重复的编号",
                )
                setattr(self, k, set(v))
            check(self.pending | self.initial <= self.active, "待清除和首次执行的段必须已激活")

    def begin(self):
        self.current = None
        self.reset = self.pending
        self.active -= self.reset
        self.initial -= self.reset
        self.pending = set()
        self.first = False

    def enter(self, op):
        if op["mnemonic"] == "SSTP":
            self.current = int(op["operands"][0])
            self.first = self.current in self.initial
            self.initial.discard(self.current)
        elif op["mnemonic"] == "STPE":
            self.current = None
            self.first = False
        return self.current is None or self.current in self.active

    def apply(self, op):
        if op["mnemonic"] == NEXT:
            target = int(op["operands"][0])
            check(target in self.defined, f"NSTL {target} 无已启用的 SSTP，停止本次扫描")
            if self.current is not None:
                check(target != self.current, "自跳转的时序尚未核实")
                self.pending.add(self.current)
            if target not in self.active:
                self.active.add(target)
                self.initial.add(target)
        else:
            low, high = (int(x[1:]) for x in op["operands"])
            self.pending.update(n for n in self.active if low <= n <= high)

    def snapshot(self):
        return dict(
            active=sorted(self.active), pending=sorted(self.pending), initial=sorted(self.initial)
        )


def compile_process(item):
    """Only the measured standalone rung forms are generated."""
    keys = set(item)
    if keys == {"stages", "next_process"}:
        cells = [(_number(item["next_process"]), 17, 0, 41, 1, 0, 0x1111, 3, 0)]
        return compile_parallel(item["stages"], [{}], process_output=cells)
    if keys == {"stages", "clear_processes"}:
        limits = item["clear_processes"]
        check(
            isinstance(limits, list) and len(limits) == 2 and _number(limits[0]) <= _number(limits[1]),
            "clear_processes 需要递增的起止编号",
        )
        cells = [
            (0, 9, 0, 24, 0, 0, 0x1311, 5, 0),
            (limits[0], 9, 0, 40, 0, 0x2000, 0x2311, 65535, 65535),
            (limits[1], 9, 0, 40, 1, 0x2000, 0x3311, 65535, 65535),
        ]
        return compile_parallel(item["stages"], [{}], process_output=cells)
    if keys == {"end_processes"} and item["end_processes"] is True:
        end = (0, 9, 0, 29, 1, 0, 0x1111, 1, 0)
        return struct.pack(">H", *fixed_structure([end])[2]), CELL.pack(*WIRE) * 9 + CELL.pack(*end)
    check(keys in ({"process"}, {"process", "coil"}), "步进网络字段不符合要求")
    head = (_number(item["process"]), 16, 0, 22, 1, 0, 0x1111, 3, 0)
    words = fixed_structure([head])[2]
    line = [head] + [EMPTY] * 9
    if "coil" in item:
        check(isinstance(item["coil"], str), "步进线圈需要地址")
        dev, v = device_address(item["coil"])
        check(dev == 2 and v < 8192 and addr(dev, v) == item["coil"], "步进首网仅核验了普通 R 线圈")
        block = writable_basic((v, 3, 0, dev), "OT")
        line = [head] + [WIRE] * 8 + [(v, 3, 0, 2, 1, 0, 0x1111, len(block), 3)]
        words.extend(block)
    return struct.pack(f">{len(words)}H", *words), b"".join(CELL.pack(*c) for c in line)


def process_definition(net):
    if net.image[:2] != b"\x02\x00" or not net.count:
        return None
    ops = decode(net)
    if not any(op["mnemonic"] in STEP_OPS for op in ops) or not matches(net, ops, step_ladder=True):
        return None
    last = ops[-1]
    mode = last["mnemonic"]
    try:
        if mode == "STPE":
            spec = dict(end_processes=True)
        elif ops[0]["mnemonic"] == "SSTP":
            spec = dict(process=int(ops[0]["operands"][0]))
            if mode == "OT":
                spec["coil"] = last["operands"][0]
        elif mode in (NEXT, "SCLR"):
            spec = _tree(ops, process_sink=True)
        else:
            return None
        if compile_process(spec) == (net.words, net.image[12:]):
            return spec
    except ValueError:
        pass
    return None


def _where(pb, number, op):
    return dict(pb=pb, network=number, offset=op["offset"], row=op["row"], column=op["column"])


def output_condition(ops, graph, offset):
    """Keep only ancestors of this output, in program order. Exclude sibling branches."""
    root = next((out["condition"] for out in graph["outputs"] if out["offset"] == offset), None)
    if root is None:
        return None
    needed = {root}
    for node in reversed(graph["nodes"]):
        if node["offset"] in needed:
            needed.update(node["inputs"])
    items = {op["offset"]: op for op in ops}
    return dict(
        root=root,
        nodes=[
            node
            | {
                k: items[node["offset"]][k]
                for k in ("mnemonic", "operands", "operator", "bits")
                if k in items[node["offset"]]
            }
            for node in graph["nodes"]
            if node["offset"] in needed
        ],
    )


def _index(native):
    starts = defaultdict(list)
    transitions, clears, retained, errors, opaque, ends = [], [], [], [], [], []
    for pb, (info, nets) in enumerate(zip(native.programs, native.networks, strict=True), 1):
        active = None
        for number, net in enumerate(nets, 1):
            where = dict(pb=pb, network=number)
            if not net.count:
                for i, (value, kind, mode, dev, *_) in enumerate(CELL.iter_unpack(net.image[12:])):
                    if kind in (16, 17) or (kind == 9 and mode == 0 and dev in (24, 29)):
                        retained.append(
                            dict(
                                **where,
                                row=i // 10 + 1,
                                column=i % 10 + 1,
                                kind=kind,
                                device=dev,
                                value=value,
                            )
                        )
                continue
            ops = decode(net)
            markers = {
                (i // 10 + 1, i % 10 + 1)
                for i, (_, kind, mode, dev, *_) in enumerate(CELL.iter_unpack(net.image[12:]))
                if kind in (16, 17) or (kind == 9 and mode == 0 and dev in (24, 29))
            }
            records = [op for op in ops if op["mnemonic"] in STEP_OPS]
            exact = (
                net.image[:2] == b"\x02\x00"
                and matches(net, ops, step_ladder=True)
                and markers == {(r["row"], r["column"]) for r in records}
            )
            if not exact:
                opaque.append(where)
            if not records:
                continue
            graph = flow(ops, step_ladder=True) if exact else None
            for op in records:
                m = op["mnemonic"]
                loc = _where(pb, number, op)
                ref = dict(**loc, mnemonic=m, enabled=info["enabled"], verified=exact)
                if m in ("SSTP", "STPE"):
                    if active is not None:
                        active["last_network"] = number - 1
                    if m == "STPE":
                        if active is None:
                            errors.append(dict(**loc, reason="orphan_end"))
                        ends.append(ref)
                        active = None
                        continue
                if m in TAGS:
                    identifier = int(op["operands"][0])
                    tag = TAGS[m]
                    ref["identifier"] = identifier
                    if labels := native.special_comments.get((tag, identifier)):
                        ref.update(comment_key=[tag, 65535, identifier], comments=list(labels[1]))
                if m == "SSTP":
                    active = ref | dict(last_network=None)
                    starts[identifier].append(active)
                    continue
                ref["source_process"] = active["identifier"] if active else None
                ref["key"] = f"{pb}/{number}/{op['offset']}"
                if m == NEXT:
                    transitions.append(ref)
                else:
                    ref["range"] = [int(s[1:]) for s in op["operands"]]
                    clears.append(ref)
                if graph:
                    ref["condition_offset"] = next(
                        row["condition"] for row in graph["outputs"] if row["offset"] == op["offset"]
                    )
        if active is not None:
            errors.append(dict(pb=pb, network=active["network"], reason="missing_end"))
    for number, refs in starts.items():
        if len(refs) > 1:
            errors.append(dict(identifier=number, reason="duplicate_start"))
    for ref in transitions:
        definitions = starts.get(ref["identifier"], [])
        if not definitions:
            errors.append(dict(key=ref["key"], identifier=ref["identifier"], reason="missing_start"))
        elif ref["enabled"] and not any(r["enabled"] for r in definitions):
            errors.append(
                dict(key=ref["key"], identifier=ref["identifier"], reason="target_not_enabled")
            )
    return dict(
        starts=starts,
        transitions=transitions,
        clears=clears,
        retained=retained,
        errors=errors,
        opaque=opaque,
        ends=ends,
    )


def _summary(index, native):
    reasons = []
    if not native.editable:
        reasons.append("unconfirmed_pb")
    if index["errors"]:
        reasons.append("invalid_groups")
    if index["opaque"]:
        reasons.append("unverified_networks")
    if index["retained"]:
        reasons.append("retained_step_graphics")
    if any(not ref["enabled"] for ref in _refs(index)):
        reasons.append("disabled_references")
    return dict(
        processes=len(index["starts"]),
        starts=sum(map(len, index["starts"].values())),
        transitions=len(index["transitions"]),
        entries=sum(r["source_process"] is None for r in index["transitions"]),
        clears=len(index["clears"]),
        ends=len(index["ends"]),
        retained_count=len(index["retained"]),
        problems=len(index["errors"]),
        opaque_networks=len(index["opaque"]),
        renumber_blockers=reasons,
        transition_mode="NSTL" if index["transitions"] else None,
        hardware_access=False,
    )


def _refs(index):
    for group in index["starts"].values():
        yield from group
    yield from index["transitions"]
    yield from index["clears"]
    yield from index["ends"]


def _paths(index):
    """Breadth first search from enabled normal-ladder entries, ignoring power."""
    outgoing = defaultdict(list)
    for ref in index["transitions"]:
        if ref["enabled"] and ref["verified"]:
            outgoing[ref["source_process"]].append(ref)
    previous = {}
    queue = deque([None])
    while queue:
        source = queue.popleft()
        for edge in outgoing[source]:
            target = edge["identifier"]
            definitions = index["starts"].get(target, [])
            if (
                target in previous
                or len(definitions) != 1
                or not definitions[0]["enabled"]
                or not definitions[0]["verified"]
            ):
                continue
            previous[target] = edge
            queue.append(target)
    return previous


def _applies(ref, identifier):
    return ref["range"][0] <= identifier <= ref["range"][1]


def _with_condition(native, ref):
    if not ref["verified"]:
        return ref
    ops = decode(native.networks[ref["pb"] - 1][ref["network"] - 1])
    return ref | dict(condition=output_condition(ops, flow(ops, step_ladder=True), ref["offset"]))


def processes(native, view="processes", identifier=None, offset=0, limit=100, *, read_only=False):
    """Separate unpowered graph reachability from actual runtime conditions."""
    page([], offset, limit)
    check(view in ("processes", "transitions", "process_issues"), "未知步进视图")
    check(
        identifier is None or (type(identifier) is int and 0 <= identifier <= 999), "process 请用 0..999"
    )
    index = _index(native)
    stats = _summary(index, native)
    if read_only:
        stats["renumber_blockers"].append("read_only_session")
    starts = index["starts"]
    paths = _paths(index)
    stats.update(
        reachable=len(paths),
        mode=view,
        live_verified=False,
        note="按 SSTP 至下一 SSTP 或 STPE 划分。reachable 仅表示从已启用入口按结构可达，不代表条件成立。零步绘图不计入有效转换。",
    )
    edges = index["transitions"]
    if view == "process_issues":
        check(identifier is None, "问题视图不接受 process")
        rows = [
            dict(category=kind, **r) for kind in ("errors", "opaque", "retained") for r in index[kind]
        ]
        return page(rows, offset, limit) | stats
    if view == "transitions":
        rows = [
            r
            for r in edges + index["clears"]
            if identifier is None
            or r["source_process"] == identifier
            or r.get("identifier") == identifier
            or ("range" in r and _applies(r, identifier))
        ]
        rows.sort(key=lambda r: (r["pb"], r["network"], r["offset"]))
        result = page(rows, offset, limit)
        result["items"] = [_with_condition(native, r) for r in result["items"]]
        return result | stats
    incoming = Counter(r["identifier"] for r in edges)
    outgoing = Counter(r["source_process"] for r in edges)
    rows = [
        ref
        | dict(
            incoming=incoming[n],
            outgoing=outgoing[n],
            reachable=n in paths,
            pb_name=native.programs[ref["pb"] - 1]["name"],
            can_renumber=not stats["renumber_blockers"]
            and not any((tag, n) in native.special_comments for tag in TAGS.values()),
        )
        for n, refs in starts.items()
        if identifier in (None, n)
        for ref in refs
    ]
    if identifier is not None:
        route = []
        cursor = identifier
        while cursor in paths:
            edge = paths[cursor]
            route.append(edge["key"])
            cursor = edge["source_process"]
        stats.update(
            shortest_path=route[::-1],
            clear_keys=[r["key"] for r in index["clears"] if _applies(r, identifier)],
        )
    return page(rows, offset, limit) | stats


def remap(native, mapping):
    """Simultaneous mapping. Preserve every SCLR interval and all unrelated bytes."""
    native.require_known_flags()
    check(isinstance(mapping, list) and 1 <= len(mapping) <= 1000, "步进映射需 1..1000 项")
    moves = {}
    for item in mapping:
        check(
            isinstance(item, dict)
            and set(item) == {"before", "after"}
            and all(type(n) is int and 0 <= n <= 999 for n in item.values()),
            "步进编号 before、after 应为 0..999",
        )
        before, after = item["before"], item["after"]
        check(
            before != after and before not in moves and after not in moves.values(),
            "步进编号重复或没有变化",
        )
        moves[before] = after
    index = _index(native)
    blockers = _summary(index, native)["renumber_blockers"]
    check(not blockers, f"步进组不完整或有只读引用 {blockers}")
    check(moves.keys() <= index["starts"].keys(), "找不到要改号的 SSTP")
    check(not ((set(moves.values()) & index["starts"].keys()) - moves.keys()), "目标步进编号已占用")
    for n in moves.keys() | set(moves.values()):
        check(
            not any((tag, n) in native.special_comments for tag in TAGS.values()),
            "步进编号绑定了特殊注释",
        )
    for src, dst in moves.items():
        check(
            all(_applies(r, src) == _applies(r, dst) for r in index["clears"]),
            "改号将改变 SCLR 清除范围",
        )
    return _rewrite(native, index, moves, {}, mapping)


def redirect(native, mapping):
    """Retarget a set of NSTL outputs simultaneously by stable PB/network/offset."""
    native.require_known_flags()
    check(isinstance(mapping, list) and 1 <= len(mapping) <= 256, "需一次指定 1..256 条 NSTL 转换")
    index = _index(native)
    blockers = _summary(index, native)["renumber_blockers"]
    check(not blockers, f"步进组不完整或有只读引用 {blockers}")
    refs = {r["key"]: r for r in index["transitions"]}
    links = {}
    for item in mapping:
        check(
            isinstance(item, dict) and set(item) == {"key", "before", "after"},
            "需提供 key、before、after",
        )
        key = item["key"]
        check(isinstance(key, str) and key in refs and key not in links, "NSTL 定位键不存在或重复")
        old = refs[key]
        src, dst = _number(item["before"]), _number(item["after"])
        check(old["identifier"] == src and src != dst, "转换目标已变化或无需修改")
        check(dst in index["starts"] and dst != old["source_process"], "NSTL 需要已存在的非自身目标")
        check(
            not any((TAGS[NEXT], n) in native.special_comments for n in (src, dst)),
            "NSTL 目标含特殊注释",
        )
        links[key] = dst
    return _rewrite(native, index, {}, links, mapping)


def _rewrite(native, index, moves, links, mapping):
    changes = []
    affected = set()
    references = []
    for r in _refs(index):
        value = links.get(r.get("key"), moves.get(r.get("identifier")))
        if value is None:
            continue
        pb, num = r["pb"], r["network"]
        net = native.networks[pb - 1][num - 1]
        at = 12 + CELL.size * ((r["row"] - 1) * 10 + r["column"] - 1)
        image = bytearray(net.image)
        struct.pack_into(">Q", image, at, value)
        ops = decode(net)
        op = next(row for row in ops if row["offset"] == r["offset"])
        op["operands"] = [str(value)]
        words = assemble(bytes(image), ops, step_ladder=True)
        off = 2 * r["offset"]
        changes.extend(
            [
                (net.grid + at, 8, bytes(image[at : at + 8])),
                (net.code + 16 + off, 6, words[off : off + 6]),
            ]
        )
        affected.add((pb, num))
        references.append(
            dict(pb=pb, network=num, offset=r["offset"], before=r["identifier"], after=value)
        )
    binary, fresh = native.rewrite(changes, {3, 40})
    after = _index(fresh)
    check(
        native.refs == fresh.refs and not _summary(after, fresh)["renumber_blockers"], "步进引用回读失败"
    )
    for old, new in zip(_refs(index), _refs(after), strict=True):
        expected = old.copy()
        for field in ("source_process", "identifier"):
            if field in old:
                expected[field] = moves.get(old[field], old[field])
        if old.get("key") in links:
            expected["identifier"] = links[old["key"]]
        check(expected == new, "步进引用或源流程发生非预期变化")
    if links:
        check(_paths(index).keys() <= _paths(after).keys(), "改向将使原本可达的步进段失去入口")
    return binary, fresh, dict(mapping=mapping, references=references, changed_networks=len(affected))
