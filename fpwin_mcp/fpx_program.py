"""GR7 PB editing. Rebuild the step stream and the drawing index together."""

from __future__ import annotations

import struct
from copy import deepcopy

from . import fpx_calls
from .fpx import CELL, ZeroStartRecord, integer, read_networks, rung, zero_start_allowed
from .fpx_layout import compile_layout, describe_layout
from .fpx_parallel import EMPTY, compile_parallel, recover
from .fpx_process import PROCESS_KEYS, compile_process, process_definition
from .project import check, digest

SECTION_LIMIT = 2 * 1024 * 1024
MAX_NETWORKS = SECTION_LIMIT // (8 + 12 + 200)
CONTROL_KEYS = PROCESS_KEYS | fpx_calls.KEYS


def _compile(item):
    if isinstance(item, dict) and set(item) == {"layout"}:
        record = compile_layout(item["layout"])
        check(not isinstance(record, ZeroStartRecord), "起始步占位仅可在 layouts 中复原")
        words, grid, marker = record
        check(marker == 0x0200, "仅支持普通活动网络布局")
        net = _read_body(*_build([(words, grid, marker)], 0))[0]
        check(_definition(net) is not None, "布局必须能从受支持的串并联定义逐字重建")
        return words, grid, marker
    return (*_compile_ladder(item), 0x0200)


def _compile_ladder(item):
    check(isinstance(item, dict), "每个网络应为一个对象")
    if item.keys() & PROCESS_KEYS:
        return compile_process(item)
    if item.keys() & fpx_calls.KEYS:
        return fpx_calls.compile_branch(item)
    if not item:
        return b"", CELL.pack(*EMPTY) * 10
    if set(item) == {"contacts", "coil"}:
        check(
            isinstance(item["contacts"], list)
            and all(isinstance(c, str) for c in item["contacts"])
            and isinstance(item["coil"], str),
            "串联网络需要 contacts 列表及 coil 地址",
        )
        return rung(**item)
    check(set(item) == {"stages", "outputs"}, "使用 contacts 和 coil、stages 和 outputs 或空对象")
    check(
        isinstance(item["stages"], list) and isinstance(item["outputs"], list),
        "stages 和 outputs 应为列表",
    )
    return compile_parallel(**item)


def _record(net):
    if net.logical_start is not None:
        return ZeroStartRecord(net.words, net.image[12:], integer(net.image, 0))
    return net.words, net.image[12:], integer(net.image, 0)


def _build(records, grid_start):
    """Assemble one PB, using absolute pointers to drawings and PB-relative steps."""
    count = len(records)
    code = bytearray(struct.pack(">H14x", count))
    header = bytearray(struct.pack(">B31xH", 10, count))
    drawings = bytearray()
    step = 0
    for record in records:
        words, grid, marker = record
        zero = isinstance(record, ZeroStartRecord)
        if zero:
            check(not words and zero_start_allowed(marker, grid), "起始步占位仅限零步图形")
        size = len(words) // 2
        code.extend(struct.pack(">I12x", size) + words)
        header.extend(struct.pack(">Q", grid_start + 34 + count * 8 + len(drawings)))
        drawings.extend(struct.pack(">HIIH", marker, 0 if zero else step, size, len(grid) // 200) + grid)
        step += size
    return bytes(code), bytes(header + drawings)


def _read_body(code, drawing):
    """Section 3 and 40 records for one PB. Drawing pointers use a zero origin here."""

    def spans(pos, count, end):
        check(1 <= count <= MAX_NETWORKS and pos + count * 8 < end, "PB 网络数或网格地址表越界")
        points = [integer(drawing, pos + 8 * i, 8) for i in range(count)] + [end]
        check(
            points[0] == pos + count * 8
            and all(a < b for a, b in zip(points[:-1], points[1:], strict=True)),
            "PB 网格地址顺序或偏移错误",
        )
        return zip(points[:-1], points[1:], strict=True)

    buf = drawing + code
    return read_networks(buf, len(drawing), len(buf), 0, len(drawing), spans)


def _definition(net, *, processes=False):
    if net.logical_start is not None:
        return None
    if not net.count:
        return {} if net.series() is not None else None
    if net.count > 65535:
        return None
    return (
        net.series()
        or recover(net)
        or ((process_definition(net) or fpx_calls.definition(net)) if processes else None)
    )


def _compile_layouts(items):
    check(isinstance(items, list) and 1 <= len(items) <= MAX_NETWORKS, "需要一个非空布局列表")
    records = []
    drawing = 34 + 8 * len(items)
    code = 16 + 16 * len(items)
    has_steps = False
    for item in items:
        record = compile_layout(item)
        check(has_steps or not isinstance(record, ZeroStartRecord), "起始步占位之前须有实际程序步")
        words, grid, _ = record
        has_steps = has_steps or bool(words)
        drawing += len(grid) + 12
        code += len(words)
        check(max(code, drawing) <= SECTION_LIMIT, "单个 PB 数据段超出 2 MiB")
        records.append(record)
    return records


def _analyze(code, drawing, full):
    nets = _read_body(code, drawing)
    definitions = [_definition(net, processes=True) for net in nets]
    diagrams = [
        describe_layout(net) if full or d is None or d.keys() & CONTROL_KEYS else None
        for net, d in zip(nets, definitions, strict=True)
    ]
    exact = all(d is not None or s is not None for d, s in zip(definitions, diagrams, strict=True))
    if exact:
        restored = [
            compile_layout(s) if s is not None else _compile(d)
            for d, s in zip(definitions, diagrams, strict=True)
        ]
        check(_build(restored, 0) == (code, drawing), "PB 复原字节不一致")
    return nets, definitions, diagrams, exact


def inspect_body(
    *,
    networks=None,
    layouts=None,
    body=None,
    native=None,
    name="",
    include_bytes=False,
    offset=0,
    limit=20,
    view="networks",
    number=None,
    include_flow=False,
    bit_values=None,
    dt_values=None,
    scans=None,
    edge_memory=None,
    elapsed_ms=None,
    timer_state=None,
    process_state=None,
    scan_state=None,
    zero_timer_mode="strict",
    position_state=None,
    position_inputs=None,
    offline_model="strict",
    network_range=None,
    dt_ranges=None,
    serial_state=None,
    serial_inputs=None,
):
    """Pure PB compiler, decoder, or export from an already opened native file."""
    from .fpx_instructions import instruction_page
    from .manual import page

    check(view in ("networks", "layouts", "instructions", "steps", "cells", "trace"), "未知 PB 视图")
    check((view == "trace") == (bit_values is not None), "仅 trace 视图需要 bit_values")
    check(
        view == "trace"
        or zero_timer_mode == "strict"
        and offline_model == "strict"
        and all(
            v is None
            for v in (
                dt_values,
                scans,
                edge_memory,
                elapsed_ms,
                timer_state,
                process_state,
                scan_state,
                position_state,
                position_inputs,
                network_range,
                dt_ranges,
                serial_state,
                serial_inputs,
            )
        ),
        "扫描、计时、步进和定位参数仅适用于 trace 视图",
    )
    check(not include_flow or view == "instructions", "仅 instructions 视图支持条件关系")
    check(
        number is None
        if view in ("networks", "layouts", "trace")
        else type(number) is int and number >= 1,
        "networks、layouts 或 trace 请省略 number，其余视图需要从 1 开始的网络号",
    )
    check(
        sum((networks is not None, layouts is not None, body is not None, bool(name))) == 1,
        "请选择 networks、layouts、body 或 name 其中一项",
    )
    if body is not None:
        check(
            isinstance(body, dict)
            and set(body) == {"code_hex", "drawing_hex"}
            and all(isinstance(v, str) and len(v) <= 2 * SECTION_LIMIT for v in body.values()),
            "请提供完整的 PB 两段数据，每段最多 2 MiB",
        )
        code, drawing = bytes.fromhex(body["code_hex"]), bytes.fromhex(body["drawing_hex"])
        origin = "body"
    else:
        if name:
            check(native is not None, "需要原生 FPX 程序")
            original = native.networks[native.index(name)]
            check(1 <= len(original) <= MAX_NETWORKS, "网络数量超出独立 PB 的容量")
            check(sum(len(net.image) for net in original) <= SECTION_LIMIT, "PB 网格过大")
            check(sum(len(net.words) for net in original) <= SECTION_LIMIT, "PB 程序段过大")
            records = [_record(net) for net in original]
            origin = "project"
        elif layouts is not None:
            records = _compile_layouts(layouts)
            origin = "layouts"
        else:
            check(isinstance(networks, list) and 1 <= len(networks) <= 256, "需要 1..256 个网络")
            records = [_compile(item) for item in networks]
            origin = "networks"
        code, drawing = _build(records, 0)
        check(max(len(code), len(drawing)) <= SECTION_LIMIT, "单个 PB 数据段超出 2 MiB")
    # Page through large PBs without re-validating the same 2 MiB on every
    # request. Retain one result on this open file only. Both byte streams
    # must match and no mutable cached row may escape to the caller.
    key = (code, drawing)
    cached = getattr(native, "_last_pb_check", None) if origin == "project" else None
    if cached is not None and cached[0] == key:
        analysis = cached[1]
    else:
        analysis = _analyze(code, drawing, origin in ("project", "layouts") or view == "layouts")
    nets, definitions, diagrams, exact = analysis
    simple = all(d is not None for d in definitions)
    check(origin != "networks" or simple, "无法逐字复原此网络定义")
    check(origin != "layouts" or all(diagrams), "无法独立复原网格及指令")
    if origin == "project":
        check([net.sha for net in original] == [net.sha for net in nets], "PB 导出与原工程不符")
        native._last_pb_check = (key, analysis)
    if view == "trace":
        from .fpx_trace import trace

        result = trace(
            nets,
            bit_values,
            offset,
            limit,
            dt_values,
            scans,
            edge_memory,
            elapsed_ms,
            timer_state,
            process_state,
            scan_state,
            zero_timer_mode,
            position_state,
            position_inputs,
            native if origin == "project" else None,
            offline_model=offline_model,
            network_range=network_range,
            dt_ranges=dt_ranges,
            serial_state=serial_state,
            serial_inputs=serial_inputs,
        )
    elif view == "layouts":
        result = page([dict(number=i, layout=spec) for i, spec in enumerate(diagrams, 1)], offset, limit)
    elif view == "networks":
        result = page(
            [
                net.meta(i) | dict(definition=d, reversible=d is not None or spec is not None)
                for i, (net, d, spec) in enumerate(zip(nets, definitions, diagrams, strict=True), 1)
            ],
            offset,
            limit,
        )
    else:
        check(number <= len(nets), "PB 网络号越界")
        net = nets[number - 1]
        if view == "instructions":
            check(net.count <= 65535, "单网超过 65535 步，请用 steps 分页读取")
            result = instruction_page(net, offset, limit, include_flow=include_flow)
            result["instructions_reassembled"] = result.pop("reassembled")
        elif view == "steps":
            result = page(range(net.count), offset, limit)
            result["items"] = net.steps(result["items"])
        else:
            result = page(list(net.rows(include_wires=False)), offset, limit)
            for cell in result["items"]:
                cell["editable"] = False
        result["network"] = net.meta(number)
    if origin == "project" and view in ("networks", "layouts"):
        result["items"] = deepcopy(result["items"])
    result.update(
        view=view,
        source=origin,
        steps=sum(n.count for n in nets),
        zero_start_networks=sum(net.logical_start is not None for net in nets),
        reassembled=exact,
        simple_networks=sum(d is not None for d in definitions),
        layout_networks=sum(
            d is None and s is not None for d, s in zip(definitions, diagrams, strict=True)
        ),
        drawing_only=sum(not n.count and n.image[:2] != b"\x02\x00" for n in nets),
        structural_networks=sum(
            any(op.get("structural_only") for op in spec["instructions"])
            for spec in diagrams
            if spec is not None
        ),
        code_sha256=digest(code),
        drawing_sha256=digest(drawing),
        drawing_base=0,
        note="独立 PB 不含工程头、机型或注释。definition 为空值时可查看 layouts。仅能从受支持的串并联定义逐字重建的普通布局可用 {layout:...} 写入 .fpx。structural_only 只复原结构，不推断执行效果。",
    )
    if include_bytes:
        result["body"] = dict(code_hex=code.hex(), drawing_hex=drawing.hex())
    return result


def splice(native, name, number, remove_count, networks, **options):
    """Preserve the original Python entry point as well as the MCP interface."""
    from .fpx_network_edit import splice as edit

    return edit(native, name, number, remove_count, networks, **options)
