"""GR7 section 1. Only typed changes to known fields, never a raw byte patch API."""

from __future__ import annotations

import struct

from pydantic import StrictInt

from .fpx_defaults import MODELS
from .manual import page
from .project import check, digest

HEADER = 32
COUNT = 496
PORTS = ("COM0", "COM1", "COM2", "COM3")
BUFFER = (420, 416, 418, 422)
RATES = (2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400)
MODES = {0: "MEWTOCOL-COM", 2: "general_purpose", 4: "Modbus RTU"}
PARITY = {0: "none", 1: "odd", 2: "none", 3: "even"}
FIELDS = {
    "header",
    "terminator",
    "rx_timeout_10us",
    "station",
    "protocol",
    "baud_rate",
    "data_bits",
    "parity",
    "stop_bits",
    "rx_start",
    "rx_words",
}
PRESETS = {
    "ky_2_28": dict(protocol="MEWTOCOL-COM", baud_rate=115200, data_bits=8, parity="none", stop_bits=1)
}
LABELS = {
    0: "program capacity (k steps)",
    5: "counter start",
    6: "timer/counter hold start",
    7: "internal relay hold start (word)",
    8: "data register hold start",
    410: "COM0/1 station",
    411: "COM2/3 station",
    412: "communication mode",
    413: "COM0/1 format",
    414: "COM2/3 format",
    415: "baud rate",
}
for _port, _reg in zip(PORTS, BUFFER, strict=True):
    LABELS[424 + PORTS.index(_port)] = _port + " receive timeout (10 us)"
    LABELS[_reg] = _port + " receive start (DT)"
    LABELS[_reg + 1] = _port + " receive capacity (words)"


def payload(native):
    a, b = native.sections[1]
    return native.data[a:b]


def words(data):
    # The on-disk prefix is not a bank of 16 additional system registers.
    check(
        len(data) == HEADER + COUNT * 2 and struct.unpack_from(">I", data)[0] == COUNT,
        "GR7 系统寄存器分区长度或数量未知",
    )
    return list(struct.unpack_from(f">{COUNT}H", data, HEADER))


def ports(values):
    result = {}
    for i, port in enumerate(PORTS):
        byte = 8 * (i % 2)
        mode = (values[412] >> (4 * i)) & 15
        speed = (values[415] >> (4 * i)) & 15
        fmt = (values[413 + i // 2] >> byte) & 255
        r = BUFFER[i]
        result[port] = dict(
            station=(values[410 + i // 2] >> byte) & 255,
            protocol=MODES.get(mode),
            baud_rate=RATES[speed] if speed < len(RATES) else None,
            data_bits=7 + (fmt & 1),
            parity=PARITY.get((fmt >> 1) & 3),
            stop_bits=1 + ((fmt >> 3) & 1),
            rx_start=values[r],
            rx_words=values[r + 1],
            buffer_active=mode == 2,
            header="STX" if fmt & 64 else "none",
            terminator=("CR", "CRLF", None, "ETX")[(fmt >> 4) & 3] if not fmt & 128 else None,
            rx_timeout_10us=values[424 + i],
            mode_code=mode,
            format_hex=f"{fmt:02X}",
            baud_code=speed,
        )
    return result


def typed(native):
    check(native.profile == MODELS["FP_XH_T"], "串口字段修改限已核对的 FP-XH T 布局")
    return ports(words(payload(native)))


def validate(partial):
    check(
        isinstance(partial, dict) and partial and partial.keys() <= FIELDS,
        "串口字段只接受 " + ", ".join(sorted(FIELDS)),
    )
    for key, x in partial.items():
        choices = {
            "header": ("none", "STX"),
            "terminator": ("CR", "CRLF", "ETX"),
            "rx_timeout_10us": range(10001),
            "station": range(1, 100),
            "baud_rate": RATES,
            "parity": tuple(PARITY.values()),
            "data_bits": (7, 8),
            "stop_bits": (1, 2),
            "protocol": tuple(MODES.values()),
            "rx_start": range(32765),
            "rx_words": range(2049),
        }[key]
        check(type(x) is type(choices[0]) and x in choices, f"{key} 超出可编辑范围或类型错误")


def issues(actual):
    used = []
    errors = []
    for port, config in actual.items():
        if not config["buffer_active"]:
            continue
        start = config["rx_start"]
        stop = start + config["rx_words"]
        if not 2 <= config["rx_words"] <= 2048 or stop > 32765:
            errors.append(dict(code="rx_range", port=port, start=start, stop=stop))
        for other, a, b in used:
            if start < b and a < stop:
                errors.append(
                    dict(
                        code="rx_overlap",
                        port=port,
                        other=other,
                        start=max(a, start),
                        end=min(b, stop) - 1,
                    )
                )
        used.append((port, start, stop))
    return errors


def delta(before, after):
    return [
        dict(
            register=i,
            before=a,
            after=b,
            before_hex=f"{a:04X}",
            after_hex=f"{b:04X}",
            changed_mask=f"{a ^ b:04X}",
        )
        for i, (a, b) in enumerate(zip(before, after, strict=True))
        if a != b
    ]


def configure(profile, data, serial_ports):
    check(profile == MODELS["FP_XH_T"], "仅支持 FP-XH T 已核对的 32k 布局")
    check(
        isinstance(serial_ports, dict) and serial_ports and serial_ports.keys() <= set(PORTS),
        "serial_ports 请按 COM0 至 COM3 提供",
    )
    before = words(data)
    values = before.copy()
    initial = ports(before)

    def put(register, start, mask, value):
        check(0 <= value <= mask and (mask << start) <= 0xFFFF, "串口参数超过字段宽度")
        values[register] = (values[register] & ~(mask << start)) | (value << start)

    for name, change in serial_ports.items():
        validate(change)
        i = PORTS.index(name)
        byte = 8 * (i % 2)
        current = initial[name]
        updated = current | change
        check(current["protocol"] is not None, f"{name} 未核对的通信模式，不能修改")
        check(
            updated["parity"] is not None and updated["baud_rate"] is not None,
            f"{name} 需先确认格式和速率",
        )
        if {"rx_start", "rx_words", "header", "terminator", "rx_timeout_10us"} & change.keys():
            check(updated["protocol"] == "general_purpose", "接收区只适用于通用通信")
        if {"header", "terminator"} & change.keys():
            check(current["terminator"] is not None, "现有结束符含未核对编码，保留原格式")
        if "rx_timeout_10us" in change:
            values[424 + i] = updated["rx_timeout_10us"]
        if "header" in change:
            put(413 + i // 2, byte + 6, 1, int(updated["header"] == "STX"))
        if "terminator" in change:
            put(413 + i // 2, byte + 4, 3, ("CR", "CRLF", None, "ETX").index(updated["terminator"]))
        if "station" in change:
            put(410 + i // 2, byte, 255, updated["station"])
        if "baud_rate" in change:
            put(415, 4 * i, 15, RATES.index(updated["baud_rate"]))
        if "protocol" in change:
            code = next(k for k, v in MODES.items() if v == updated["protocol"])
            put(412, 4 * i, 15, code)
            if code in (0, 4) and current["protocol"] != updated["protocol"]:
                # Computer link uses CR and no STX. Keep the general-purpose buffer pair.
                put(413 + i // 2, byte + 4, 15, 0)
        check(
            updated["protocol"] != "Modbus RTU" or updated["data_bits"] == 8, "Modbus RTU 数据位应为 8"
        )
        if "data_bits" in change:
            put(413 + i // 2, byte, 1, updated["data_bits"] - 7)
        if "parity" in change and updated["parity"] != current["parity"]:
            put(413 + i // 2, byte + 1, 3, next(k for k, v in PARITY.items() if v == updated["parity"]))
        if "stop_bits" in change:
            put(413 + i // 2, byte + 3, 1, updated["stop_bits"] - 1)
        for j, key in enumerate(("rx_start", "rx_words")):
            if key in change:
                values[BUFFER[i] + j] = change[key]
    final = ports(values)
    check(not issues(final), f"接收缓冲区越界或重叠 {issues(final)}")
    for port, cfg in final.items():
        if port in serial_ports:
            check(all(cfg[k] == v for k, v in serial_ports[port].items()), "串口字段回读不一致")
        else:
            check(cfg == initial[port], "未选端口发生变化")
    return data[:HEADER] + struct.pack(f">{COUNT}H", *values), dict(
        changes=delta(before, values),
        before={k: initial[k] for k in serial_ports},
        after={k: final[k] for k in serial_ports},
        requires_gr7_review=True,
        hardware_access=False,
    )


# FP-XH basic manual §6.1. The end sentinel means no words in that area are retained.
RETENTION = {"timer_counter_start": (6, 1024), "wr_start": (7, 512), "dt_start": (8, 32765)}


def retention_values(values):
    return {key: values[index] for key, (index, _) in RETENTION.items()}


def configure_retention(profile, data, retention):
    before = words(data)
    check(profile == MODELS["FP_XH_T"] and before[0] == 32, "保持区仅核对了 FP-XH T 32k 的布局")
    check(
        isinstance(retention, dict) and retention and retention.keys() <= RETENTION.keys(),
        "保持区请指定 timer_counter_start、wr_start 或 dt_start",
    )
    values = before.copy()
    affected = []
    for name, value in retention.items():
        index, end = RETENTION[name]
        check(
            type(value) is int and 0 <= value <= end and values[index] <= end,
            f"{name} 原值及新值必须在 0..{end} 内",
        )
        if value != before[index]:
            affected.append(
                dict(
                    field=name,
                    first=min(value, before[index]),
                    last=max(value, before[index]) - 1,
                    change="becomes_hold" if value < before[index] else "becomes_non_hold",
                )
            )
        values[index] = value
    return data[:HEADER] + struct.pack(f">{COUNT}H", *values), dict(
        changes=delta(before, values),
        affected=affected,
        before=retention_values(before),
        after=retention_values(values),
        requires_gr7_review=True,
        hardware_access=False,
        note="仅改断电保持起点。WR 以字为单位，T/C 共用编号。不改计数器分界或现场数据，需核对备份电池。",
    )


def _write(native, old, updated, report):
    check(updated != old, "系统配置没有变化")
    result, new = native.rewrite([(native.sections[1][0], len(old), updated)], {1})
    check(payload(new) == updated, "重新解析后系统寄存器不一致")
    return result, new, report


def set_serial(native, serial_ports):
    old = payload(native)
    return _write(native, old, *configure(native.profile, old, serial_ports))


def set_retention(native, retention):
    old = payload(native)
    return _write(native, old, *configure_retention(native.profile, old, retention))


def exported(native, default):
    data = payload(native)
    if data == default:
        return {}
    check(native.profile == MODELS["FP_XH_T"], "项目含默认配置外的元数据，不能无损导出")
    base = ports(words(default))
    serial = {}
    for port, row in typed(native).items():
        changed = {key: row[key] for key in sorted(FIELDS) if row[key] != base[port][key]}
        if changed:
            serial[port] = changed
    result = {}
    if serial:
        default, _ = configure(native.profile, default, serial)
        result["serial_ports"] = serial
    old = retention_values(words(default))
    changed = {key: n for key, n in retention_values(words(data)).items() if old[key] != n}
    if changed:
        default, _ = configure_retention(native.profile, default, changed)
        result["retention"] = changed
    check(default == data, "项目含默认配置外的元数据，不能无损导出")
    return result


def inspect(native, read_only, offset=0, limit=100):
    data = payload(native)
    numbers = words(data)
    xh = native.profile == MODELS["FP_XH_T"]
    rows = [
        dict(register=i, value=v, hex=f"{v:04X}", label=LABELS.get(i) if xh else None)
        for i, v in enumerate(numbers)
    ]
    actual = ports(numbers) if xh else {}
    return page(rows, offset, limit) | dict(
        profile=native.profile,
        section_sha256=digest(data),
        serial_ports=actual,
        retention=retention_values(numbers) if xh else {},
        counter_start=numbers[5] if xh else None,
        editable_retention={key: limit for key, (_, limit) in RETENTION.items()}
        if xh and numbers[0] == 32 and native.editable and not read_only
        else {},
        editable_fields=sorted(FIELDS) if xh and native.editable and not read_only else [],
        issues=issues(actual),
        hardware_access=False,
        live_verified=False,
        note="配置初值。无标签的字可能保留或未实现。未读 PLC，未核对网关、接线或运行中切换。",
    )


def _call_inputs(ops):
    """Find only the upstream operands of each CALL, including shared stack paths."""
    from .fpx_instructions import flow

    try:
        graph = flow(ops, step_ladder=True)
    except ValueError:
        return {}
    by_offset = {item["offset"]: item for item in ops}
    nodes = {n["offset"]: n for n in graph["nodes"]}
    found = {}
    for row in graph["outputs"]:
        if by_offset[row["offset"]]["mnemonic"] != "CALL":
            continue
        pending = [row["condition"]]
        seen = set()
        while pending and len(seen) < 32:
            i = pending.pop()
            if i in nodes and i not in seen:
                seen.add(i)
                pending.extend(nodes[i]["inputs"])
        if not pending:
            found[row["offset"]] = [
                dict(
                    offset=i,
                    mnemonic=by_offset[i]["mnemonic"],
                    operands=by_offset[i]["operands"],
                    join=nodes[i]["join"],
                    inputs=nodes[i]["inputs"],
                )
                for i in sorted(seen)
            ]
    return found


def check_link(native, port, expected, preset, offset, limit):
    from .fpx_instructions import decode
    from .fpx_serial import PORT

    actual = typed(native)
    check(isinstance(port, str) and port in actual, "请指定 COM0 至 COM3")
    check(preset is None or preset in PRESETS, "未登记的协议预设")
    target = PRESETS[preset].copy() if preset else {}
    if expected is not None:
        validate(expected)
        check(
            all(k not in target or target[k] == v for k, v in expected.items()),
            "自定义参数与协议预设冲突",
        )
        target.update(expected)
    differences = [
        dict(field=k, expected=v, actual=actual[port][k])
        for k, v in target.items()
        if actual[port][k] != v
    ]
    refs = []
    active = unknown = 0
    calls = {}
    referenced = set()
    for pb, (block, nets) in enumerate(zip(native.programs, native.networks, strict=True), 1):
        sub = None
        for number, net in enumerate(nets, 1):
            if not net.count:
                continue
            ops = decode(net)
            call_inputs = None
            for op in ops:
                args = op.get("operands") or []
                name = op["mnemonic"]
                if name == "SUB" and args:
                    sub = args[0]
                elif name in ("RET", "ED"):
                    sub = None
                elif name == "CALL" and args:
                    callers = calls.setdefault(args[0], dict(count=0, sites=[]))
                    callers["count"] += 1
                    if len(callers["sites"]) < 8:
                        if call_inputs is None:
                            call_inputs = _call_inputs(ops)
                        callers["sites"].append(
                            dict(
                                pb=pb,
                                network=number,
                                offset=op["offset"],
                                enabled=block["enabled"],
                                subroutine=sub,
                                condition=call_inputs.get(op["offset"]),
                            )
                        )
                if name == "F159" and len(args) == 3 and args[-1] == "K" + port[-1]:
                    if block["enabled"] is True:
                        active += 1
                elif not (args and PORT.get(args[0]) == port[-1]):
                    if op.get("source") == "raw":
                        unknown += 1
                    continue
                if sub is not None:
                    referenced.add(sub)
                refs.append(
                    dict(
                        pb=pb,
                        subroutine=sub,
                        program=block["name"],
                        enabled=block["enabled"],
                        network=number,
                        offset=op["offset"],
                        mnemonic=name,
                        operands=args,
                    )
                )
    warnings = issues(actual)
    if active and actual[port]["protocol"] != "general_purpose":
        warnings.append(
            dict(
                code="f159_mode",
                port=port,
                sites=active,
                reason="启用块含通用通信指令，核对分支是否实际执行及端口运行时切换",
            )
        )
    return page(refs, offset, limit) | dict(
        port=port,
        actual=actual[port],
        expected=target,
        differences=differences,
        parameters_match=not differences if target else None,
        suggested_fields={x["field"]: x["expected"] for x in differences},
        direct_callers={s: calls.get(s, dict(count=0, sites=[])) for s in sorted(referenced)},
        warnings=warnings,
        unrecognized_words=unknown,
        hardware_access=False,
        live_verified=False,
        note="仅比较列明的静态字段。引用含停用块。每个 SUB 列前 8 处直接 CALL 的上游条件，无法解析时为 null。请用时序仿真核对实际分支，不推断对端站号或通信成功。",
    )


def readback_delta(a, b):
    if a.profile != b.profile:
        return None
    try:
        return delta(words(payload(a)), words(payload(b)))
    except ValueError:
        return None


def register(tool, read, edit, ws):

    @tool(read)
    def get_gr7_system_registers(
        offset: StrictInt = 0, limit: StrictInt = 100, spec: dict | None = None
    ) -> dict[str, object]:
        """读取已打开 .fpx 的原始系统寄存器及 FP-XH T 的 COM0..3。offset=410,limit=18 可查通信组。也可指定新建 spec 在内存查看。"""
        if spec is not None:
            from .fpx_project import _prepare

            return inspect(_prepare(spec)[1], True, offset, limit)
        return inspect(ws.fpx(), ws.read_only, offset, limit) | dict(sha256=ws.opened.sha256)

    @tool(read)
    def check_gr7_communication(
        port: str,
        expected: dict | None = None,
        preset: str | None = None,
        offset: StrictInt = 0,
        limit: StrictInt = 100,
        spec: dict | None = None,
    ) -> dict[str, object]:
        """核对端口期望值、接收区及 F159/串口触点引用。preset=ky_2_28 核对 MEWTOCOL-COM、115200、8N1；站号须由 expected 指定。只做静态核对。"""
        from .fpx_project import _prepare

        native = _prepare(spec)[1] if spec is not None else ws.fpx()
        return check_link(native, port, expected, preset, offset, limit)

    @tool(edit)
    def set_gr7_retention(retention: dict, expected_sha256: str) -> dict[str, object]:
        """仅暂存 FP-XH T 32k 保持区起点。timer_counter_start 0..1024、wr_start 0..512、dt_start 0..32765。用 operation=retention 预检并核对 affected，之后预览和另存。"""
        return ws.stage_fpx(expected_sha256, "retention", retention=retention)

    @tool(edit)
    def set_gr7_serial_ports(serial_ports: dict, expected_sha256: str) -> dict[str, object]:
        """仅暂存当前 FP-XH T .fpx 的 COM0..COM3。例 {"COM1":{"protocol":"MEWTOCOL-COM","baud_rate":115200,"parity":"none","station":1}}。可用 inspect_gr7_batch 的 operation=serial 预检。之后 preview_changes、save_project 另存。"""
        return ws.stage_fpx(expected_sha256, "serial", serial_ports=serial_ports)
