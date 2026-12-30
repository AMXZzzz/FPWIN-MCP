"""Point samples with explicit types and GR7 drawing coordinates. No PLC write or scan inference."""

import math
import re
import struct

from pydantic import StrictInt

from .analysis import hash_json
from .fpx_instructions import decode, flow, matches
from .fpx_parallel import CONTACTS
from .project import check

BIT = re.compile(r"[RXY][0-9]{0,3}[0-9A-F]")
WORD = re.compile(r"(DT|SD)(0|[1-9][0-9]{0,4})")
TYPES = {"INT": "h", "UINT": "H", "DINT": "i", "UDINT": "I", "REAL": "f"}
COILS = {"OT", "SET", "RST", "ALT"}
STACK = {"ANS", "ORS", "PSHS", "RDS", "POPS"}


def describe(net, name, number, sha):
    cells = []
    logic = []
    ops = decode(net)
    for op in ops:
        mnemonic = op["mnemonic"]
        if mnemonic in STACK:
            logic.append(mnemonic)
            continue
        if mnemonic not in CONTACTS | COILS or not op.get("row") or op.get("structural_only"):
            continue
        point = op["operands"][0]
        if BIT.fullmatch(point):
            logic.append(len(cells))
            cells.append([op["row"], op["column"], mnemonic, point])
    if not cells or len(cells) > 128:
        return None
    payload = dict(project_sha256=sha, name=name, number=number, cells=cells)
    if len(logic) == len(ops) and len(ops) <= 256 and matches(net, ops):
        payload["logic"] = logic
    return payload | dict(mapping_sha256=hash_json(payload))


def _graph(cells, logic):
    if logic is None:
        return None
    check(isinstance(logic, list) and len(logic) <= 256, "网络条件过长")
    ops = []
    index = 0
    for i, entry in enumerate(logic):
        if type(entry) is int:
            check(index == entry and index < len(cells), "网络元件序号错误")
            _, column, name, _ = cells[index]
            index += 1
        else:
            check(isinstance(entry, str) and entry in STACK, "只接受已知分支指令")
            name, column = entry, 0
        ops.append(dict(mnemonic=name, offset=i, column=column))
    check(index == len(cells), "网络条件缺少元件")
    return flow(ops)


def _conditions(display, logic, graph):
    # Compute only combinational relationships inside this rung, never an actual write.
    results = {}
    for node in graph["nodes"]:
        offset = node["offset"]
        entry = logic[offset]
        inputs = [results[key] for key in node["inputs"]]
        if type(entry) is int:
            inputs.append(display[entry]["contact_closed"])
        if node["join"] == "START":
            value = inputs[0]
        elif node["join"] == "OR":
            value = True if True in inputs else None if None in inputs else False
        else:
            value = False if False in inputs else None if None in inputs else True
        results[offset] = value
        if type(entry) is int:
            display[entry]["sample_condition"] = value
    for sink in graph["outputs"]:
        display[logic[sink["offset"]]]["sample_condition"] = results.get(sink["condition"])


def ladder(monitor, watch, samples=1, interval_ms=500):
    payload = dict(watch)
    checksum = payload.pop("mapping_sha256", None)
    check(
        payload.keys() - {"logic"} == {"project_sha256", "name", "number", "cells"}
        and hash_json(payload) == checksum,
        "网络监视表不完整或已改变",
    )
    cells = payload["cells"]
    check(isinstance(cells, list) and 1 <= len(cells) <= 128, "无可监视元件或超过 128 个")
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
    graph = _graph(cells, payload.get("logic"))
    selected = [a for a, allowed in points.items() if allowed]
    check(selected, "网络没有已授权的可读触点")
    check(
        type(samples) is int and 1 <= samples <= 16 and len(cells) * samples <= 512,
        "网络采样超过 16 次或 512 个元件读数",
    )
    trace = monitor.trend(selected, samples, interval_ms)
    for sample in trace["samples"]:
        display = []
        for row, col, op, addr in cells:
            val = sample["values"].get(addr)
            contact = None
            if val is not None and op in CONTACTS and not op.endswith(("↑", "↓")):
                contact = not val if op.endswith("/") else val
            display.append(
                dict(row=row, column=col, mnemonic=op, point=addr, value=val, contact_closed=contact)
            )
        if graph:
            _conditions(display, payload["logic"], graph)
        sample["cells"] = display
    return trace | dict(
        mapping_sha256=checksum,
        project_sha256=payload["project_sha256"],
        name=payload["name"],
        number=payload["number"],
        program_match_verified=False,
        condition_overlay=graph is not None,
        not_sampled=[p for p in points if not points[p]],
        note="按文件坐标标注采样值。sample_condition 仅表示按这些点值推算的局部条件，未知为 null。未核对在线程序或扫描时序，不代表线圈实际写入。",
    )


def variables(monitor, fields, samples=1, interval_ms=500):
    check(isinstance(fields, dict) and 1 <= len(fields) <= 64, "需要 1..64 个变量")
    mapping = {}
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
        if kind == "BOOL":
            check(BIT.fullmatch(addr), "BOOL 仅支持 X/Y/R")
            keys = [addr]
        else:
            word = WORD.fullmatch(addr)
            check(word and kind in TYPES, "DT/SD 支持 INT、UINT、DINT、UDINT、REAL")
            keys = [
                word[1] + str(int(word[2]) + i) for i in range(struct.calcsize("<" + TYPES[kind]) // 2)
            ]
        mapping[label] = (kind, keys)
    points = list(dict.fromkeys(p for _, names in mapping.values() for p in names))
    trace = monitor.trend(points, samples, interval_ms)
    for sample in trace["samples"]:
        values = sample["values"]
        data = {}
        for name, (kind, keys) in mapping.items():
            if kind == "BOOL":
                data[name] = values[keys[0]]
            else:
                raw = b"".join(values[k].to_bytes(2, "little") for k in keys)
                val = struct.unpack("<" + TYPES[kind], raw)[0]
                data[name] = val if kind != "REAL" or math.isfinite(val) else None
        sample["variables"] = data
    return trace | dict(
        fields=fields, note="低字在前。保留原始点值，非有限 REAL 显示 null。多帧读数不保证同时。"
    )


def register(app, monitor, read):
    @app.tool(annotations=read)
    def monitor_mewtocol_variables(
        fields: dict[str, list[str]], samples: StrictInt = 1, interval_ms: StrictInt = 500
    ) -> dict[str, object]:
        """变量名映射到 [地址,类型]，支持 BOOL、INT、UINT、DINT、UDINT、REAL。只读取启动时授权范围。"""
        return variables(monitor, fields, samples, interval_ms)

    if monitor.target.contacts:

        @app.tool(annotations=read)
        def monitor_mewtocol_ladder(
            watch: dict, samples: StrictInt = 1, interval_ms: StrictInt = 500
        ) -> dict[str, object]:
            """传入 get_gr7_network 的 watch 字段，按梯形图坐标标记指定触点和线圈的实际点值。未授权点留空。"""
            return ladder(monitor, watch, samples, interval_ms)
