"""Point samples with explicit types and GR7 drawing coordinates. No PLC write or scan inference."""

import math
import re
import struct

from pydantic import StrictBool, StrictInt

from .analysis import hash_json
from .fpx_calls import BRANCHES
from .fpx_instructions import FUNCTIONS, decode, flow, matches
from .fpx_motion import MOTION
from .fpx_motion import layout as motion_layout
from .fpx_parallel import CONTACTS
from .fpx_runtime import TIMED
from .fpx_trace import COMPARE, DATA, IN_PLACE, _layout, _value
from .fpx_words import INDEX, INDEXED, WR, dt, relay_bits, signed, span
from .mewtocol import AUX, _point
from .project import check

BIT = re.compile(r"[RXYL][0-9]{0,3}[0-9A-F]")
TIMED_CONTACT = re.compile(r"[TC][0-9]{1,4}")
WORD = re.compile(r"(DT|SD)(0|[1-9][0-9]{0,4})")
TYPES = {"INT": "h", "UINT": "H", "DINT": "i", "UDINT": "I", "REAL": "f"}
COILS = {"OT", "SET", "RST", "ALT"}
STACK = {"ANS", "ORS", "PSHS", "RDS", "POPS"}


CONTROL = BRANCHES | {"SSTP", "NSTL", "SCLR", "STPE", "MC", "MCE"}
EXTRA = {f"F{n}" for n in FUNCTIONS} | MOTION | TIMED | CONTROL | {"DF", "DF/", "NOT"}
BASE = {"row", "column", "mnemonic"}


def _sources(arg, bits):
    if dt(arg) or INDEX.fullmatch(arg) or INDEXED.fullmatch(arg):
        return span(arg, bits)
    if WR.fullmatch(arg):
        return [p for word in span(arg, bits) for p in relay_bits(word)]
    check(arg.startswith(("K", "H")), "比较只支持 DT、I、WR、K 和 H")
    _value(arg, {}, bits)
    return []


def _cmp_inputs(entry):
    bits = entry["bits"]
    args = entry["operands"]
    check(
        type(bits) is int
        and bits in (16, 32)
        and entry["logic"] in ("ST", "AN", "OR")
        and isinstance(entry["operator"], str)
        and entry["operator"] in COMPARE
        and isinstance(args, list)
        and len(args) == 2,
        "无效比较条件",
    )
    groups = []
    for arg in args:
        check(isinstance(arg, str) and len(arg) <= 12, "比较操作数无效")
        if points := _sources(arg, bits):
            groups.append(points)
    return groups


def _word_groups(entry):
    """Transport permissions apply to complete DT inputs and destinations, never partial pairs."""
    name = entry["mnemonic"]
    args = entry["operands"]
    if name in MOTION:
        check(
            isinstance(args, list)
            and len(args) <= 4
            and all(isinstance(a, str) and len(a) <= 16 for a in args),
            "定位参数格式错误",
        )
        spec = motion_layout(name, args)
        return {
            role: [a for a in spec.get(key, ()) if dt(a)]
            for role, key in (("source", "sources"), ("destination", "destinations"))
        }
    if name == "LOOP":
        check(
            isinstance(args, list)
            and len(args) == 2
            and all(isinstance(a, str) for a in args)
            and re.fullmatch(r"\d{1,3}", args[0])
            and dt(args[1]),
            "循环指令的计数器地址无效",
        )
        return dict(source=[args[1]], destination=[args[1]])
    check(
        name in DATA
        and isinstance(args, list)
        and len(args) == FUNCTIONS[int(name[1:])][1]
        and all(
            isinstance(a, str)
            and len(a) <= 20
            and (
                dt(a)
                or (name == "F95" and re.fullmatch(r"M[ -~]{12}", a))
                or INDEX.fullmatch(a)
                or INDEXED.fullmatch(a)
                or re.fullmatch(r"K-?[0-9]{1,10}|H[0-9A-F]{1,8}|float_bits:[0-9A-F]{1,8}", a)
            )
            for a in args
        ),
        "功能指令只监视直接 DT 和常量",
    )
    bits, sources, targets = _layout(entry)
    check(
        all(dt(a) or INDEX.fullmatch(a) or INDEXED.fullmatch(a) for a in targets),
        "功能指令只监视 DT、I 目标",
    )
    reads = []
    for source in sources:
        if dt(source) or INDEX.fullmatch(source) or INDEXED.fullmatch(source):
            reads.extend(span(source, bits))
        else:
            _value(source, {}, bits)
    if name in IN_PLACE:
        reads.extend(targets)
    return dict(source=list(dict.fromkeys(reads)), destination=targets)


OPERANDS = DATA | MOTION | {"LOOP"}


def control_sites(net, pb, number):
    """An address-free marker is an offline event site, never a sampled PLC condition."""
    ops = decode(net)
    if not any(op.get("mnemonic") in CONTROL for op in ops) or not matches(net, ops, step_ladder=True):
        return []
    return [
        dict(
            mnemonic=op["mnemonic"],
            operands=op["operands"],
            row=op["row"],
            column=op["column"],
            debug=dict(pb=pb, network=number, offset=op["offset"]),
            live_state_verified=False,
        )
        for op in ops
        if op.get("mnemonic") in CONTROL and op.get("row")
    ]


def network_tables(native, sha, requested):
    """Resolve PB aliases once and bind every table to the same open file."""
    check(isinstance(requested, list) and 1 <= len(requested) <= 16, "请指定 1..16 个网络")
    seen = set()
    maps = []
    index = []
    for item in requested:
        check(
            isinstance(item, dict)
            and item.keys() == {"name", "number"}
            and isinstance(item["name"], str)
            and type(item["number"]) is int,
            "每个网络需要 name 和整数 number",
        )
        number = item["number"]
        pb = native.index(item["name"]) + 1
        key = (pb, number)
        check(key not in seen, "不能重复同一个网络")
        seen.add(key)
        alias = f"#{pb}"
        net = native.select(alias, number)
        program = native.programs[pb - 1]
        table = describe(net, alias, number, sha)
        if table is not None:
            maps.append(table)
        index.append(
            dict(
                table=len(maps) if table else None,
                pb=pb,
                name=program["name"],
                number=number,
                enabled=program["enabled"],
                control_sites=control_sites(net, pb, number),
            )
        )
    return dict(
        watch=dict(networks=maps) if maps else None,
        network_index=index,
        unmapped=len(requested) - len(maps),
    )


def describe(net, name, number, sha):
    cells = []
    logic = []
    ops = decode(net)
    for op in ops:
        mnemonic = op["mnemonic"]
        if mnemonic in STACK:
            logic.append(mnemonic)
            continue
        if not op.get("row"):
            continue
        item = {key: op[key] for key in BASE}
        if mnemonic == "CMP":
            item.update({k: op[k] for k in ("bits", "logic", "operator", "operands")})
            try:
                _cmp_inputs(item)
            except ValueError:
                continue
            logic.append(item)
        elif mnemonic in EXTRA:
            if mnemonic in TIMED and TIMED_CONTACT.fullmatch(op["operands"][0]):
                item.update(done=op["operands"][0])
            if mnemonic in OPERANDS:
                try:
                    _word_groups(item | dict(operands=op["operands"]))
                except ValueError:
                    pass
                else:
                    item.update(operands=op["operands"])
            logic.append(item)
        elif mnemonic in CONTACTS | COILS:
            point = op["operands"][0]
            if BIT.fullmatch(point):
                logic.append(len(cells))
                cells.append([op["row"], op["column"], mnemonic, point])
            elif mnemonic in CONTACTS and TIMED_CONTACT.fullmatch(point):
                logic.append(item | dict(timer=point))
    if len(cells) > 128:
        return None
    payload = dict(project_sha256=sha, name=name, number=number, cells=cells)
    if len(logic) == len(ops) and len(ops) <= 256 and matches(net, ops, step_ladder=True):
        payload["logic"] = logic
    if not cells and not any(
        isinstance(e, dict)
        and (
            "timer" in e
            or "done" in e
            or (e["mnemonic"] == "CMP" and _cmp_inputs(e))
            or (e["mnemonic"] in OPERANDS and "operands" in e and any(_word_groups(e).values()))
        )
        for e in payload.get("logic", [])
    ):
        return None
    return payload | dict(mapping_sha256=hash_json(payload))


def _graph(cells, logic, include_operands=False):
    if logic is None:
        return None, []
    check(isinstance(logic, list) and 0 < len(logic) <= 256, "网络条件过长")
    ops = []
    groups = []
    index = 0
    for i, entry in enumerate(logic):
        if type(entry) is int:
            check(index == entry and index < len(cells), "网络元件序号错误")
            _, column, name, _ = cells[index]
            index += 1
        elif isinstance(entry, dict):
            check(
                BASE <= entry.keys()
                and type(entry["row"]) is int
                and entry["row"] > 0
                and type(entry["column"]) is int
                and 1 <= entry["column"] <= 10
                and isinstance(entry["mnemonic"], str),
                "扩展元件坐标无效",
            )
            name = entry["mnemonic"]
            if name == "CMP":
                check(entry.keys() == BASE | {"bits", "logic", "operator", "operands"}, "比较字段无效")
                groups.extend(_cmp_inputs(entry))
            elif name in OPERANDS and entry.keys() == BASE | {"operands"}:
                addresses = _word_groups(entry)
                if include_operands:
                    groups.extend(addresses.values())
            elif name in TIMED and "done" in entry:
                check(
                    entry.keys() == BASE | {"done"}
                    and isinstance(entry["done"], str)
                    and re.fullmatch(r"T[0-9]{1,4}", entry["done"]),
                    "无效的定时器完成点",
                )
                groups.append([entry["done"]])
                if include_operands:
                    groups.extend([[prefix + str(int(entry["done"][1:]))] for prefix in ("SV", "EV")])
            elif name in CONTACTS:
                check(
                    entry.keys() == BASE | {"timer"}
                    and isinstance(entry["timer"], str)
                    and TIMED_CONTACT.fullmatch(entry["timer"]),
                    "定时触点无效",
                )
                groups.append([entry["timer"]])
            else:
                check(entry.keys() == BASE and name in EXTRA, "未验证的条件元件")
            ops.append(entry | dict(offset=i))
            continue
        else:
            check(isinstance(entry, str) and entry in STACK, "只接受已知分支指令")
            name, column = entry, 0
        ops.append(dict(mnemonic=name, offset=i, column=column))
    check(index == len(cells), "网络条件缺少元件")
    return flow(ops, step_ladder=True), groups


def _conditions(
    display, logic, graph, readings, include_operands=False, previous=None, *, interval=False
):
    # A timer's input can be evaluated, but it does not imply its done contact.
    results = {}
    extra = {i: e.copy() for i, e in enumerate(logic) if isinstance(e, dict)}
    for node in graph["nodes"]:
        offset = node["offset"]
        entry = logic[offset]
        inputs = [results[key] for key in node["inputs"]]
        if type(entry) is int:
            cell = display[entry]
            if interval and "sample_transition" in cell:
                inputs.append(_interval_edge(cell["sample_transition"], cell["mnemonic"]))
            else:
                inputs.append(cell["contact_closed"])
        elif isinstance(entry, dict) and entry["mnemonic"] == "CMP":
            bits = entry["bits"]
            values = []
            for arg in entry["operands"]:
                if INDEXED.fullmatch(arg):
                    val = signed(readings[arg], 16) if arg in readings else None
                elif all(k in readings for k in _sources(arg, bits)):
                    val = _value(arg, readings, bits, readings)
                else:
                    val = None
                values.append(val)
            cmp = None if None in values else COMPARE[entry["operator"]](*values)
            extra[offset].update(inputs=values, comparison=cmp)
            inputs.append(cmp)
        elif isinstance(entry, dict) and "timer" in entry:
            sampled = readings.get(entry["timer"])
            contact = None
            if entry["mnemonic"].endswith(("↑", "↓")) and previous is not None:
                key = ("timer", offset)
                if interval:
                    contact = _interval_edge(_transition(previous.get(key), sampled), entry["mnemonic"])
                    previous[key] = sampled
                else:
                    extra[offset]["sample_transition"] = _transition(previous.get(key), sampled)
            elif sampled is not None and not entry["mnemonic"].endswith(("↑", "↓")):
                contact = not sampled if entry["mnemonic"].endswith("/") else sampled
            extra[offset].update(value=sampled, contact_closed=contact)
            inputs.append(contact)
        if node["join"] == "START":
            value = inputs[0]
        elif node["join"] == "TIMER_DONE":
            value = readings.get(entry.get("done"))
        elif node["join"] == "OR":
            value = True if True in inputs else None if None in inputs else False
        elif node["join"] == "AND":
            value = False if False in inputs else None if None in inputs else True
        elif node["join"] == "NOT":
            value = None if inputs[0] is None else not inputs[0]
        else:
            value = None
            if node["join"] == "EDGE" and previous is not None:
                key = ("interval", offset) if interval else offset
                old = previous.get(key)
                current = inputs[0]
                extra[offset]["sample_transition"] = _transition(old, current)
                if interval:
                    value = _interval_edge(extra[offset]["sample_transition"], entry["mnemonic"])
                previous[key] = current
        results[offset] = value
        if type(entry) is int:
            display[entry]["sample_condition"] = value
        elif offset in extra:
            extra[offset]["sample_condition"] = value
    for sink in graph["outputs"]:
        offset = sink["offset"]
        entry = logic[offset]
        target = display[entry] if type(entry) is int else extra[offset]
        target["sample_condition"] = results.get(sink["condition"])
        if isinstance(entry, dict) and "done" in entry:
            target["sample_done"] = readings.get(entry["done"])
            if include_operands:
                n = str(int(entry["done"][1:]))
                target["timer_words"] = dict(
                    set_value=readings.get("SV" + n), elapsed_value=readings.get("EV" + n)
                )
        if (
            include_operands
            and isinstance(entry, dict)
            and entry["mnemonic"] in OPERANDS
            and "operands" in entry
        ):
            target["sample_operands"] = {
                role: {a: signed(readings[a], 16) for a in group}
                if all(a in readings for a in group)
                else None
                for role, group in _word_groups(entry).items()
            }
    return list(extra.values())


def _interval_edge(transition, mnemonic):
    if transition is None:
        return None
    return transition == ("falling" if mnemonic.endswith(("↓", "/")) else "rising")


def _transition(old, new):
    if old is None or new is None:
        return None
    return "stable" if old == new else "rising" if new else "falling"


def _watch_plan(monitor, watch, samples, include_operands):
    check(type(include_operands) is bool, "include_operands 需要布尔值")
    check(isinstance(watch, dict), "需要原始网络监视表")
    payload = dict(watch)
    checksum = payload.pop("mapping_sha256", None)
    check(
        payload.keys() - {"logic"} == {"project_sha256", "name", "number", "cells"}
        and hash_json(payload) == checksum,
        "网络监视表不完整或已改变",
    )
    cells = payload["cells"]
    check(isinstance(cells, list) and len(cells) <= 128, "监视表无效或超过 128 个位元件")
    points = {}
    for cell in cells:
        check(isinstance(cell, list) and len(cell) == 4, "无效元件")
        row, col, op, addr = cell
        check(
            type(row) is int
            and row > 0
            and type(col) is int
            and 1 <= col <= 10
            and isinstance(op, str)
            and op in CONTACTS | COILS
            and isinstance(addr, str)
            and BIT.fullmatch(addr),
            "元件格式错误",
        )
        if addr not in points:
            try:
                monitor._groups([addr])
            except ValueError:
                points[addr] = False
            else:
                points[addr] = True
    graph, groups = _graph(cells, payload.get("logic"), include_operands)
    check(sum(len(group) for group in groups) <= 2048, "元件采样展开后超过 2048 个地址")
    indexed = set()
    for group in groups:
        if not group:
            continue
        indirect = {key: match[1] for key in group if (match := INDEXED.fullmatch(key))}
        if indirect and not include_operands:
            for key in group:
                points.setdefault(key, False)
            continue
        requested = list(dict.fromkeys(indirect.get(key, key) for key in group))
        try:
            monitor._groups(requested)
        except ValueError:
            for addr in group:
                points.setdefault(addr, False)
        else:
            indexed.update(indirect)
            points.update(dict.fromkeys(requested, True))
    for name in indexed:
        points.pop(name, None)
    indirect_names = sorted(indexed)
    selected = [a for a, allowed in points.items() if allowed]
    check(selected, "网络没有已授权的可读点位")
    count = len(cells) + sum(isinstance(e, dict) for e in (payload.get("logic") or []))
    check(
        type(samples) is int and 1 <= samples <= 16 and count * samples <= 512,
        "网络采样超过 16 次或 512 个元件读数",
    )

    def overlay(sample, previous):
        display = []
        for row, col, op, addr in cells:
            val = sample["values"].get(addr)
            contact = None
            if val is not None and op in CONTACTS and not op.endswith(("↑", "↓")):
                contact = not val if op.endswith("/") else val
            display.append(
                dict(row=row, column=col, mnemonic=op, point=addr, value=val, contact_closed=contact)
            )
            if op.endswith(("↑", "↓")):
                display[-1]["sample_transition"] = _transition(previous.get((row, col)), val)
                previous[row, col] = val
        if graph:
            linked = {
                key: r["value"]
                for key, r in sample.get("indexed_reads", {}).items()
                if r["status"] == "sampled"
            }
            readings = sample["values"] | linked
            sample["elements"] = _conditions(
                display, payload["logic"], graph, readings, include_operands, previous
            )
            if any("sample_transition" in x for x in display + sample["elements"]):
                # Re-evaluate without overwriting the conservative actual scan view.
                cells_copy = [cell.copy() for cell in display]
                inferred = _conditions(
                    cells_copy, payload["logic"], graph, readings, False, previous, interval=True
                )
                for original, computed in zip(
                    display + sample["elements"], cells_copy + inferred, strict=True
                ):
                    original["interval_condition"] = computed.get("sample_condition")
        sample["cells"] = display

    meta = dict(
        mapping_sha256=checksum,
        project_sha256=payload["project_sha256"],
        name=payload["name"],
        number=payload["number"],
        condition_overlay=graph is not None,
        not_sampled=[p for p in points if not points[p]],
    )
    return selected, indirect_names, overlay, count, meta


def ladder(
    monitor, watch, samples=1, interval_ms=500, include_operands=False, *, stop_at=None, post_samples=0
):
    multi = isinstance(watch, dict) and "networks" in watch
    tables = watch["networks"] if multi else [watch]
    if multi:
        check(
            set(watch) == {"networks"} and isinstance(tables, list) and 1 <= len(tables) <= 16,
            "一次采样需同一工程的 1..16 个网络",
        )
    plans = [_watch_plan(monitor, item, samples, include_operands) for item in tables]
    metas = [plan[-1] for plan in plans]
    check(
        all(
            isinstance(meta["project_sha256"], str)
            and isinstance(meta["name"], str)
            and type(meta["number"]) is int
            and meta["number"] > 0
            for meta in metas
        )
        and len({m["project_sha256"] for m in metas}) == 1
        and len({(m["name"].casefold(), m["number"]) for m in metas}) == len(metas),
        "监视表必须来自同一工程且网络不能重复",
    )
    check(sum(plan[3] for plan in plans) * samples <= 512, "所有网络共计不得超过 512 个元件读数")
    selected = list(dict.fromkeys(a for plan in plans for a in plan[0]))
    indirect_names = sorted({a for plan in plans for a in plan[1]})
    if stop_at is None:
        check(type(post_samples) is int and post_samples == 0, "仅触发采样可指定后续样本数")
        trace = monitor.trend(selected, samples, interval_ms, indexed=indirect_names)
    else:
        check(
            isinstance(stop_at, dict)
            and set(stop_at) == ({"row", "column", "field", "equals"} | ({"table"} if multi else set()))
            and type(stop_at.get("table", 1)) is int
            and 1 <= stop_at.get("table", 1) <= len(plans)
            and type(stop_at["row"]) is int
            and type(stop_at["column"]) is int
            and stop_at["field"]
            in ("sample_condition", "interval_condition", "contact_closed", "value", "sample_done")
            and type(stop_at["equals"]) is bool,
            "触发条件需为行、列、布尔字段及目标布尔值",
        )

        trigger_history = {}

        def locate(values, dynamic):
            sample = {"values": values, "indexed_reads": dynamic}
            plans[stop_at.get("table", 1) - 1][2](sample, trigger_history)
            matches = [
                item
                for item in sample["cells"] + sample.get("elements", [])
                if (item["row"], item["column"]) == (stop_at["row"], stop_at["column"])
            ]
            check(len(matches) == 1 and stop_at["field"] in matches[0], "触发位置或字段不存在")
            return matches[0][stop_at["field"]] is stop_at["equals"]

        locate({}, {})
        trigger_history.clear()
        trace = monitor.trend(
            selected,
            samples,
            interval_ms,
            condition=locate,
            post_samples=post_samples,
            indexed=indirect_names,
        )
        trace["trigger"]["stop_at"] = stop_at
    previous = [{} for _ in plans]
    for row_sample in trace["samples"]:
        if multi:
            row_sample["networks"] = []
        for i, (_, _, overlay, _, _) in enumerate(plans):
            if multi:
                temp = dict(
                    values=row_sample["values"], indexed_reads=row_sample.get("indexed_reads", {})
                )
                overlay(temp, previous[i])
                row_sample["networks"].append(
                    dict(table=i + 1, cells=temp["cells"], elements=temp.get("elements", []))
                )
            else:
                overlay(row_sample, previous[i])
    meta = (
        dict(networks=metas, project_sha256=metas[0]["project_sha256"], distinct_points=len(selected))
        if multi
        else metas[0]
    )
    return (
        trace
        | meta
        | dict(
            program_match_verified=False,
            note="sample_condition 表示局部条件或输出使能，未知为 null。sample_operands 为分组采样的有符号 DT 字。sample_transition 和 interval_condition 仅按相邻采样差异推算边沿及其下游条件。多帧有时间差，未核对在线程序、扫描内边沿、步进状态或实际写入。",
        )
    )


CONTACT_WORD = re.compile(r"W([XYRL])(0|[1-9][0-9]{0,2})")
WORD_BIT = re.compile(r"((?:DT|SD)(?:0|[1-9][0-9]{0,4}))\.([0-9]|1[0-5])")


def _expected_values(expected, mapping):
    check(
        isinstance(expected, dict) and expected and expected.keys() <= mapping.keys(),
        "expected 只能包含已请求的变量，至少一项",
    )
    normalized = {}
    for name, value in expected.items():
        kind = mapping[name][0]
        if kind == "BOOL":
            check(type(value) is bool, "BOOL 期望值须为布尔值")
        else:
            check(
                type(value) is int or (kind == "REAL" and type(value) is float),
                f"{name} 的期望值类型错误",
            )
            fmt = "<" + TYPES[kind]
            try:
                value = struct.unpack(fmt, struct.pack(fmt, value))[0]
            except (OverflowError, struct.error) as exc:
                raise ValueError(f"{name} 期望值超出 {kind} 范围") from exc
            check(kind != "REAL" or math.isfinite(value), "REAL 期望值须有限")
        normalized[name] = value
    return normalized


def variables(monitor, fields, samples=1, interval_ms=500, expected=None):
    check(isinstance(fields, dict) and 1 <= len(fields) <= 64, "需要 1..64 个变量")
    mapping = {}
    contacts = {}
    for label, pair in fields.items():
        check(
            isinstance(label, str)
            and 1 <= len(label) <= 64
            and isinstance(pair, list)
            and len(pair) == 2
            and all(isinstance(x, str) for x in pair),
            "用变量名映射到 [地址,类型]",
        )
        addr, kind = pair
        bit = None
        packed = CONTACT_WORD.fullmatch(addr)
        if packed:
            check(kind in ("INT", "UINT"), "触点字仅支持 INT 或 UINT")
            prefix = packed[1] + (packed[2] if packed[2] != "0" else "")
            keys = [prefix + digit for digit in "0123456789ABCDEF"]
        elif part := WORD_BIT.fullmatch(addr):
            check(kind == "BOOL", "字内位请用 BOOL")
            keys, bit = [part[1]], int(part[2])
        elif kind == "BOOL":
            check(BIT.fullmatch(addr) or TIMED_CONTACT.fullmatch(addr), "BOOL 仅支持 X/Y/R/L/T/C")
            keys = [addr]
        elif AUX.fullmatch(addr):
            check(kind in ("INT", "UINT"), "辅助字仅支持 INT 或 UINT")
            keys = [addr]
        else:
            word = WORD.fullmatch(addr)
            check(word and kind in TYPES, "DT/SD 支持 INT、UINT、DINT、UDINT、REAL")
            keys = [
                word[1] + str(int(word[2]) + i) for i in range(struct.calcsize("<" + TYPES[kind]) // 2)
            ]
        if packed or (kind == "BOOL" and bit is None):
            keys = [contacts.setdefault(_point(key), key) for key in keys]
        mapping[label] = (kind, keys, bit, bool(packed))
    if expected is not None:
        expected = _expected_values(expected, mapping)
    points = list(dict.fromkeys(p for _, names, _, _ in mapping.values() for p in names))
    trace = monitor.trend(points, samples, interval_ms)
    for sample in trace["samples"]:
        values = sample["values"]
        data = {}
        for name, (kind, keys, bit, packed) in mapping.items():
            if packed:
                word = sum(int(values[key]) << i for i, key in enumerate(keys))
                data[name] = word - 65536 if kind == "INT" and word >= 32768 else word
            elif bit is not None:
                data[name] = bool(values[keys[0]] & (1 << bit))
            elif kind == "BOOL":
                data[name] = values[keys[0]]
            else:
                raw = b"".join(values[k].to_bytes(2, "little") for k in keys)
                val = struct.unpack("<" + TYPES[kind], raw)[0]
                data[name] = val if kind != "REAL" or math.isfinite(val) else None
        sample["variables"] = data
        if expected is not None:
            sample["differences"] = {
                key: dict(expected=value, actual=data[key])
                for key, value in expected.items()
                if value != data[key]
            }
            sample["verified"] = not sample["differences"]
    if expected is not None:
        trace.update(
            expected=expected,
            verified=bool(trace["samples"]) and all(row["verified"] for row in trace["samples"]),
        )
    return trace | dict(
        fields=fields,
        note="低字在前。字内位按十进制 0..15，触点字由 16 个授权触点分帧合成。REAL 按单精度比较，非有限值显示 null。多帧读数不保证同时。",
    )


def register(app, monitor, read):
    @app.tool(annotations=read)
    def monitor_mewtocol_variables(
        fields: dict[str, list[str]],
        samples: StrictInt = 1,
        interval_ms: StrictInt = 500,
        expected: dict | None = None,
    ) -> dict[str, object]:
        """变量名映射到 [地址,类型]。DT/SD 支持 INT、UINT、DINT、UDINT、REAL 或用 DT100.15 读 BOOL。WX/WY/WR/WL 按 16 个授权触点合成 INT/UINT。SV/EV/I 读单字，X/Y/R/L/T/C 读 BOOL。expected 按变量名逐样本比对。"""
        return variables(monitor, fields, samples, interval_ms, expected)

    if monitor.target.contacts or monitor.target.read_dt or monitor.target.read_aux:

        @app.tool(annotations=read)
        def monitor_mewtocol_ladder(
            watch: dict,
            samples: StrictInt = 1,
            interval_ms: StrictInt = 500,
            include_operands: StrictBool = False,
            stop_at: dict | None = None,
            post_samples: StrictInt = 0,
        ) -> dict[str, object]:
            """采样 watch，或用 {"networks":[watch1,watch2]} 合并同一工程最多 16 张表的点位。include_operands 可读授权操作数和 SV/EV，变址 DT 需同时授权索引字和实际地址。可用 stop_at={row:1,column:10,field:"sample_condition",equals:true} 触发并保留 post_samples 个后续样本，多表时另传 table（从 1 开始）。仅停止采样，不暂停 PLC。"""
            return ladder(
                monitor,
                watch,
                samples,
                interval_ms,
                include_operands,
                stop_at=stop_at,
                post_samples=post_samples,
            )
