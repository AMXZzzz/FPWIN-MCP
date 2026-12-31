"""Bounded in-memory ladder scans with explicit inputs and edge history. No transport."""

import operator
import re
from collections import Counter

from . import fpx_catalog as catalog
from . import fpx_logic, fpx_serial, fpx_text
from . import fpx_motion as motion
from . import fpx_words as mem
from .fpx import device_address
from .fpx_calls import BRANCHES, link, regions, select_region
from .fpx_data import BCD, BLOCK, WIDE, arithmetic, block_layout
from .fpx_instructions import STEP_OPS, decode, flow, matches
from .fpx_process import ProcessState, output_condition
from .fpx_runtime import (
    PERIOD_MS,
    REAL,
    SYSTEM,
    TIMED,
    advance,
    clock,
    floating,
    scan_cursor,
    system_image,
    timer_specs,
    zero_policy,
)
from .fpx_words import dt as _dt
from .fpx_words import signed as _signed
from .fpx_words import span as _span
from .manual import page
from .project import check

CONTACTS = {op + suffix for op in ("ST", "AN", "OR") for suffix in ("", "/", "↑", "↓")}
EDGES = {"DF", "DF/"}
STACK = {"ANS", "ORS", "PSHS", "RDS", "POPS"}
COILS = {"OT", "SET", "RST", "ALT"}
DOUBLE = {"F1", "F23", "F28", "F31", "F33", "F36", "F39"} | REAL
DOUBLE |= {"F3", "F21", "F26", "F38", "F86", "F88"}
DOUBLE |= {f"F{i}" for i in WIDE}
DATA = {"F0", "F11", "F20", "F22", "F25", "F27", "F30", "F35"} | DOUBLE | fpx_text.MODELED
DATA |= {"F2", "F17", "F32", "F34", "F37", "F65", "F66", "F67", "F68", "F84", "F85", "F87"}
DATA |= BCD | BLOCK | catalog.SPECIAL
DOUBLE.discard("F325")
IN_PLACE = {
    "F40",
    "F41",
    "F45",
    "F46",
    "F55",
    "F56",
    "F57",
    "F58",
    "F17",
    "F20",
    "F21",
    "F25",
    "F26",
    "F35",
    "F36",
    "F37",
    "F38",
    "F84",
    "F85",
    "F86",
    "F87",
    "F88",
}
DESTINATION_BITS = {"F30": 32, "F31": 64, "F50": 32, "F51": 64}
DESTINATION_BITS.update(F325=32, F327=16, F329=16, F331=16)
SUPPORTED = (
    STACK
    | DATA
    | EDGES
    | CONTACTS
    | COILS
    | {"CMP", "MC", "MCE", "NOT"}
    | TIMED
    | STEP_OPS
    | BRANCHES
    | motion.MOTION
)
COMPARE = {
    "=": operator.eq,
    "<>": operator.ne,
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
}


def _value(operand, words, bits, state=None):
    if mem.direct(operand) or mem.INDEXED.fullmatch(operand):
        address = mem.resolve(operand, words)
        value = mem.read(address, bits, words, state or {})
        check(value is not None, f"缺少 {operand} 对应 {address} 的 {bits} 位读取值")
        return value
    if bits == 32 and re.fullmatch(r"float_bits:[0-9A-F]{1,8}", operand):
        from .fpx_runtime import _packed

        return _packed(float(catalog.decimal_value(int(operand[11:], 16))))[0]
    if bits in (16, 32) and re.fullmatch(r"K-[1-9][0-9]{0,9}", operand):
        check(int(operand[1:]) >= -(1 << (bits - 1)), f"负 K 值超出 {bits} 位范围")
        return int(operand[1:])
    check(re.fullmatch(r"K[0-9]{1,10}|H[0-9A-F]{1,8}", operand), f"不支持索引或其他存储区 {operand}")
    n = int(operand[1:], 16 if operand.startswith("H") else 10)
    check(n < 1 << bits, f"常量超出 {bits} 位")
    return _signed(n, bits)


def _layout(op, extended=False):
    """Use identical read widths and destinations in requirements, execution and watch."""
    m, args = op["mnemonic"], op["operands"]
    if m in fpx_text.MODELED:
        return fpx_text.layout(op)
    if m in BLOCK:
        return block_layout(m, args)
    if m == "F6" and args[1] == "H22":
        check(extended, "F6 H22 超出源字，需显式选择 offline_model=fp_xh 字内回绕假设")
        check(_dt(args[0]) and _dt(args[-1]), "F6 H22 只支持直接 DT")
        return 16, [args[0], args[-1]], [args[-1]]
    if m == "F30" and mem.INDEX.fullmatch(args[-1]):
        i = int(args[-1][1], 16)
        if i == 13:
            check(extended, "F30 ID 的高字超出可见变址寄存器，需显式使用 offline_model=fp_xh 低字模型")
            return 16, args[:-1], [args[-1]]
        return 16, args[:-1], [args[-1], f"I{i + 1:X}"]
    if m in catalog.SPECIAL:
        return catalog.layout(m, args)
    bits = 32 if m in DOUBLE else 16
    if any(arg.startswith("WY") for arg in args):
        check(
            m == "F0" and _dt(args[0]) and mem.WY.fullmatch(args[1]), "WY 仅模拟 F0 直接 DT 到 WY0..WY99"
        )
    if m in REAL:
        check(
            all(
                _dt(x)
                or (m == "F326" and re.fullmatch(r"K[0-9]{1,10}", x))
                or (m != "F326" and re.fullmatch(r"float_bits:[0-9A-F]{1,8}", x))
                for x in args[:-1]
            ),
            f"{m} 仅模拟直接 DT、F326 的整数 K 或浮点运算的 REAL 位常量",
        )
        check(_dt(args[-1]), "浮点输出只支持直接 DT")
    if m == "F11":
        src, first, last = args
        if mem.INDEXED.fullmatch(first):
            return bits, [src], mem.block_words(first, last)
        check(
            (_dt(first) and _dt(last))
            or (
                first.startswith("WR")
                and last.startswith("WR")
                and mem.direct(first)
                and mem.direct(last)
            ),
            "F11 需同类 DT 或 WR 目标区间",
        )
        lo, hi = int(first[2:]), int(last[2:])
        check(lo <= hi, "F11 起点不能大于终点")
        if hi - lo >= 256:
            return bits, [src], range(lo, hi + 1)
        return bits, [src], [f"{first[:2]}{i}" for i in range(lo, hi + 1)]
    return bits, args[:-1], _span(args[-1], DESTINATION_BITS.get(m, bits))


def _write_word(op, power, words, state):
    m, args = op["mnemonic"], op["operands"]
    if m in fpx_text.MODELED:
        return fpx_text.execute(op, power, words)
    if m in catalog.SPECIAL:
        return fpx_logic.execute(op, power, words)
    bits, sources, targets = op["layout"]
    if isinstance(targets, range):
        event = dict(
            device=args[1],
            bits=16,
            operands=args,
            power=power,
            write=power,
            dt_range=dict(start=args[1], end=args[2], count=len(targets)),
        )
        if power:
            event["fill_value"] = _value(sources[0], words, bits, state)
            words.fill(targets, event["fill_value"])
        return event
    targets = [mem.resolve(t, words) for t in targets]
    if m in ("F10", "F11") and "dt_limit" in op:
        mem.check_span(targets, op["dt_limit"])
        if power and m == "F10":
            sources = [mem.resolve(s, words) for s in sources]
            mem.check_span(sources, op["dt_limit"])
    dst = targets[0]
    width = DESTINATION_BITS.get(m, bits)
    event = dict(device=dst, bits=width, operands=args, power=power, write=power, destinations=targets)
    if m in BLOCK:
        before = [words.get(t) for t in targets]
        if power:
            values = [_value(s, words, 16, state) for s in sources]
            words.update(zip(targets, values, strict=True))
        else:
            check(None not in before, f"{m} 缺少目标保持值")
        return event | dict(before=before, after=[words[t] for t in targets])
    if m == "F11":
        before = [mem.read_word(addr, words, state) for addr in targets]
        if power:
            value = _value(sources[0], words, bits, state)
            for target in targets:
                mem.put_word(target, value, words, state)
        else:
            check(None not in before, f"缺少 {dst} 至 {targets[-1]} 保持值")
        return event | dict(before=before, after=[mem.read_word(addr, words, state) for addr in targets])

    index_product = m == "F30" and mem.INDEX.fullmatch(dst)

    def read_back():
        if not index_product:
            return mem.read(dst, width, words, state)
        if all(k in words for k in targets):
            return _signed(
                sum((words[k] & 65535) << (16 * i) for i, k in enumerate(targets)), len(targets) * 16
            )

    if index_product and len(targets) == 1:
        event.update(bits=16, assumed=True, model="last_index_low_word")
    before = read_back()
    if power:
        values = [_value(s, words, bits, state) for s in sources]
        if m in IN_PLACE:
            check(before is not None, f"缺少 {dst} 运算初值")
            values.insert(0, before)
        if m in REAL:
            result = floating(m, values, event)
        elif m in BCD:
            result = arithmetic(m, values, bits, width, event)
        elif m in ("F0", "F1"):
            result = values[0]
        elif m in ("F35", "F36"):
            result = values[0] + 1
        elif m in ("F37", "F38"):
            result = values[0] - 1
        elif m in ("F2", "F3", "F84"):
            result = ~values[0]
        elif m == "F17":
            n = values[0] & 65535
            result = _signed((n >> 8) | (n << 8), 16)
        elif m in ("F85", "F86"):
            result = -values[0]
        elif m in ("F87", "F88"):
            result = abs(values[0])
        elif m in ("F65", "F66", "F67", "F68"):
            a, b = values
            result = {"F65": a & b, "F66": a | b, "F67": a ^ b, "F68": ~(a ^ b)}[m]
        elif m in ("F20", "F21", "F22", "F23"):
            result = values[0] + values[1]
        elif m in ("F25", "F26", "F27", "F28"):
            result = values[0] - values[1]
        elif m in ("F30", "F31", "F34", "F39"):
            result = values[0] * values[1]
            if m == "F30":
                event["flags"] = {"R900B": result == 0}
                if index_product and len(targets) == 1:
                    event.update(product=result, unmapped_high_word=_signed(result >> 16, 16))
        elif m in ("F32", "F33"):
            dividend, divisor = values
            check(divisor != 0, f"{m} 除数为零，未模拟 PLC 错误标志")
            # Integer division towards zero, including negative operands.
            result = abs(dividend) // abs(divisor)
            if (dividend < 0) != (divisor < 0):
                result = -result
            event["remainder"] = dividend - result * divisor
        else:
            raise ValueError(f"不支持的运算 {m}")
        bound = 1 << (width - 1)
        check(-bound <= result < bound, f"{m} 超过有符号 {width} 位范围，未模拟状态标志")
        for i, address in enumerate(targets):
            mem.put_word(address, _signed(result >> (16 * i), 16), words, state)
    else:
        check(before is not None, f"缺少 {dst} 保持值")
    after = read_back()
    if width == 64:
        # JSON clients may round integer products outside their exact numeric range.
        event.update(before_decimal=None if before is None else str(before), after_decimal=str(after))
    return event | dict(before=before, after=after)


def _pulse(event, memory, value, rising):
    key = f"{event['pb']}/{event['network']}/{event['offset']}"
    old = memory[key]
    memory[key] = value
    event.update(edge_key=key, previous_input=old, current_input=value)
    return value != old and value == rising


def _join(left, left_ms, right, right_ms, conjunction):
    """Time at which this scan's Boolean result is established by its inputs."""
    if left == right:
        combine = max if left == conjunction else min
        return left, combine(left_ms, right_ms)
    # One input decides the result: false for AND, true for OR.
    return (right, right_ms) if left == conjunction else (left, left_ms)


def _relay_times(event, bit_times, gate_time, state):
    """Reflect word writes in the same virtual relay image as OT/SET/RST."""
    if not event["write"] or not event["device"].startswith(mem.WORD_RELAYS):
        return
    before = event["before"]
    for index, word in enumerate(event["destinations"]):
        if isinstance(before, list):
            old = before[index]  # F11
        else:
            old = None if before is None else before >> (16 * index)
        for i, bit in enumerate(mem.relay_bits(word)):
            if old is None or bool(old & (1 << i)) != state[bit]:
                bit_times[bit] = gate_time


def _execute(
    program, state, words, memory, cycle, timers, delta, processes, budget, relays, axes, serial
):
    masters = [True]
    # All times below are offsets from this scan's start, not accumulated
    # durations. A contact sees only prior writes in actual execution order.
    bit_times, process_times = {}, {}
    visited_timers = set()
    armed = {k for k, v in timers.items() if v.get("zero_timer_mode") == "next_scan" and v["active"]}
    master_times = [0]
    call_time = 0
    processes.begin()
    pc, resume, stack = 0, None, []
    while pc < len(program):
        pb, name, number, ops, nodes, outputs = program[pc]
        pc += 1
        executing = processes.enter(ops[0])
        clearing = not executing and processes.current in processes.reset
        if not executing and not clearing:
            continue
        start, values, delays = resume if resume is not None else (0, {}, {})
        resume = None
        region_time = max(process_times.get(processes.current, 0), master_times[-1], call_time)
        for i in range(start, len(ops)):
            op = ops[i]
            m = op["mnemonic"]
            at = op["offset"]
            budget[0] -= len(op["words"])
            check(budget[0] >= 0, "循环或调用展开后累计超过 131072 步")
            suppressed = clearing or not masters[-1]
            if suppressed and m not in TIMED | {"OT", "MC", "MCE"}:
                continue
            if m in STACK:
                if m in ("ANS", "ORS"):
                    a, b = nodes[at]["inputs"]
                    values[at], delays[at] = _join(
                        values[a], delays.get(a, 0), values[b], delays.get(b, 0), m == "ANS"
                    )
                continue
            # A newly entered step and its rung may both depend on the same
            # timer. Their offsets are relative to the same origin, so use max.
            gate_time = max(region_time, delays.get(outputs.get(at), 0))
            event = dict(
                cycle=cycle,
                pb=pb,
                pb_name=name,
                network=number,
                offset=at,
                step=op["step"],
                mnemonic=m,
                row=op["row"],
                column=op["column"],
            )
            if processes.current is not None:
                event.update(process=processes.current)
            if stack:
                event["call_depth"] = len(stack)
            if m in BRANCHES:
                args = op["operands"]
                powered = m not in ("CALL", "LOOP") or values[outputs[at]]
                event.update(operands=args, power=powered, write=False)
                if m == "ED":
                    yield event
                    return
                if m == "RET":
                    if op.get("isolated_return"):
                        yield event | dict(isolated_return=True)
                        return
                    check(stack, "RET 没有对应的调用现场")
                    pc, resume, call_time = stack.pop()
                    yield event
                    break
                if m == "LOOP":
                    key = args[1]
                    check(words is not None and key in words, f"缺少循环计数器 {key}")
                    count = words[key]
                    check(not powered or count >= 0, "循环计数为负，未模拟 PLC 错误标志")
                    write = powered and count > 0
                    if write:
                        words[key] = count - 1
                    event.update(
                        device=key, before=count, after=words[key], write=write, jump=write and count > 1
                    )
                elif m == "CALL":
                    event.update(jump=powered)
                    if powered:
                        check(len(stack) < 5, "子程序调用深度超过 5 层")
                        stack.append((pc - 1, (i + 1, values, delays), call_time))
                        call_time = gate_time
                if event.get("jump"):
                    pc = op["target_pc"]
                    event.update(target_pb=program[pc][0], target_network=program[pc][2])
                    yield event
                    break
                yield event
                continue
            if m in STEP_OPS:
                power = True if m in ("STPE", "SSTP") else values[outputs[at]]
                if m == "SSTP":
                    values[at] = True
                    event.update(initial_pulse=processes.first)
                elif m != "STPE" and power:
                    if m == "NSTL":
                        target = int(op["operands"][0])
                        if target not in processes.active:
                            process_times[target] = gate_time
                    processes.apply(op)
                yield event | dict(operands=op["operands"], power=power, write=False)
                continue
            if suppressed and m in TIMED | {"OT"}:
                if m == "OT":
                    bit = op["operands"][0]
                    check(not bit.startswith("X"), "X 不能作为输出")
                    event.update(device=bit, before=state.get(bit), after=False, power=False, write=True)
                    state[bit] = False
                else:
                    event.update(advance(op, False, state, words, timers, delta, armed))
                if event["before"]:
                    bit_times[event["device"]] = region_time
                yield event | dict(reset_by="process" if clearing else "MC")
                continue
            if m in ("MC", "MCE"):
                if m == "MC":
                    masters.append(masters[-1] and values[outputs[at]])
                    master_times.append(gate_time)
                else:
                    masters.pop()
                    master_times.pop()
                event.update(
                    operands=op["operands"], power=masters[-1], write=False, depth=len(masters) - 1
                )
                yield event
                continue
            if m in TIMED:
                check(outputs[at] is not None, "定时器缺少使能条件")
                source = outputs[at]
                wait = gate_time if values[source] else 0
                device = op["operands"][0]
                before = timers[device]["elapsed_ms"]
                # A loop can visit the same timer repeatedly within a scan.
                # The first visit consumes the available interval. Later visits
                # see updated power (including resets), with no extra time.
                repeated = device in visited_timers
                visited_timers.add(device)
                event.update(
                    advance(
                        op, values[source], state, words, timers, 0 if repeated else delta - wait, armed
                    )
                )
                if repeated:
                    event.update(assumed=True, repeated_visit=True)
                if wait:
                    event["input_delay_ms"] = wait
                if event["after"] and not event["before"]:
                    bit_times[device] = wait + max(0, event["target_ms"] - before)
                elif event["before"] and not event["after"]:
                    bit_times[device] = gate_time
                if at in nodes:
                    values[at] = event["after"]
                    event["output_power"] = values[at]
                    delays[at] = bit_times.get(device, 0)
                yield event
                continue
            if m in motion.MOTION:
                check(outputs[at] is not None, "定位指令缺少使能条件")
                budget[1] -= len(op["layout"].get("destinations", ()))
                check(budget[1] >= 0, "累计传送超过 131072 字")
                event.update(axes.apply(op, values[outputs[at]], words))
                yield event
                continue
            if m == "F159":
                check(outputs[at] is not None, "F159 缺少使能条件")
                event.update(serial.apply(op, values[outputs[at]], words, relays, cycle, budget))
                for flag in event.get("flags", {}):
                    bit_times[flag] = gate_time
                yield event
                continue
            if m in DATA or m == "CMP":
                check(words is not None, f"第 {number} 网 {m} 需要显式 dt_values")
                if m in DATA:
                    check(outputs[at] is not None, "数据指令缺少使能条件")
                    if values[outputs[at]] or not isinstance(op["layout"][2], range):
                        budget[1] -= len(op["layout"][2])
                    check(budget[1] >= 0, "循环或调用展开后累计超过 131072 个 DT 字")
                    event.update(_write_word(op, masters[-1] and values[outputs[at]], words, state))
                    if event["power"]:
                        # Do not reuse flags through instructions with unmodelled side effects.
                        for flag in catalog.FLAGS:
                            relays.pop(flag, None)
                        for flag, value in event.get("flags", {}).items():
                            relays[flag] = value
                            bit_times[flag] = gate_time
                    if timers and (bit_times or gate_time):
                        _relay_times(event, bit_times, gate_time, state)
                    yield event
                    continue
                left, right = [_value(s, words, op["bits"], state) for s in op["operands"]]
                value = COMPARE[op["operator"]](left, right)
                event.update(
                    operator=op["operator"],
                    bits=op["bits"],
                    operands=op["operands"],
                    inputs=[left, right],
                    comparison=value,
                )
            elif m in EDGES or m == "NOT":
                source = nodes[at]["inputs"][0]
                cond = values[source]
                values[at] = not cond if m == "NOT" else _pulse(event, memory, cond, m == "DF")
                delays[at] = delays.get(source, 0)
                event.update(power=values[at], write=False)
                yield event
                continue
            else:
                check(m in CONTACTS or m in COILS, f"第 {number} 网 {m} 无单周期语义，不提供推测结果")
                bit = op["operands"][0]
                if mem.INDEXED_R.fullmatch(bit):
                    event["indexed_address"] = bit
                    bit = mem.resolve_relay(bit, words)
                if bit in catalog.FLAGS:
                    # An unpowered comparison produces no flag. Only skip a plain
                    # contact when the left operand alone decides the join.
                    if bit not in relays and m in ("AN", "AN/", "OR", "OR/") and nodes[at]["inputs"]:
                        left = nodes[at]["inputs"][0]
                        if values[left] == (nodes[at]["join"] == "OR"):
                            values[at] = values[left]
                            delays[at] = delays.get(left, 0)
                            yield event | dict(
                                device=bit,
                                system_relay=True,
                                short_circuit=True,
                                power=values[at],
                                write=False,
                            )
                            continue
                    check(bit in relays and m in CONTACTS, f"{bit} 缺少本扫描内可确认的运算标志")
                if (bit in relays or bit == "R9015") and m in CONTACTS:
                    check(bit != "R9015" or processes.current is not None, "R9015 仅能在步进区域读取")
                    value = relays.get(bit, processes.first) ^ m.endswith("/")
                    if m.endswith(("↑", "↓")):
                        value = _pulse(event, memory, value, m.endswith("↑"))
                    event.update(device=bit, system_relay=True)
                else:
                    value = _bit_input(m, bit, timers, event, state, number, memory)
            if m in CONTACTS or m == "CMP":
                node = nodes[at]
                previous = node["inputs"]
                delay = bit_times.get(bit, 0) if m != "CMP" else 0
                if previous:
                    left = previous[0]
                    value, delay = _join(
                        values[left], delays.get(left, 0), value, delay, node["join"] == "AND"
                    )
                values[at], delays[at] = value, delay
                event.update(power=value, write=False)
            else:
                check(outputs[at] is not None and bit[0] != "X", f"第 {number} 网线圈无可验证的输入")
                power = masters[-1] and values[outputs[at]]
                write = power or m == "OT"
                if m == "ALT":
                    check(bit in state, f"第 {number} 网缺少交替线圈 {bit} 原值")
                    write = _pulse(event, memory, power, True)
                    if write:
                        state[bit] = not state[bit]
                elif write:
                    state[bit] = power if m == "OT" else m == "SET"
                else:
                    check(bit in state, f"第 {number} 网缺少保持位 {bit} 原值")
                if write and event.get("before") != state[bit]:
                    bit_times[bit] = gate_time
                event.update(power=power, write=write, after=state[bit])
            yield event


def _bit_input(m, bit, timers, event, state, number, memory):
    dev, value_id = device_address(bit)
    check(
        (dev in (0, 1, 2, 3) or (dev == 4 and m in CONTACTS)) and (dev != 2 or value_id < 512 * 16),
        f"仅跟踪普通位元件和已定义的定时器 {bit}",
    )
    event.update(device=bit, before=state.get(bit))
    if dev == 4 and bit not in timers:
        event["external_timer"] = True
    if m in CONTACTS:
        check(bit in state, f"第 {number} 网缺少 {bit} 初始值")
        value = state[bit] ^ m.endswith("/")
        if m.endswith(("↑", "↓")):
            value = _pulse(event, memory, value, m.endswith("↑"))
        return value


def external_timers(program):
    contacts, definitions = set(), set()
    for _, _, _, ops, _, _ in program:
        for op in ops:
            if op["mnemonic"] in TIMED:
                definitions.add(op["operands"][0])
            elif op["mnemonic"] in CONTACTS and op["operands"][0].startswith("T"):
                contacts.add(op["operands"][0])
    return contacts - definitions


def _compile(blocks, cycles, subroutine=None, native=None, offline_model="strict", network_range=None):
    profile = getattr(native, "profile", None)
    extended = fpx_serial.enabled(profile, offline_model)
    program, edge_keys = [], set()
    write_words = 0
    selected = (
        select_region(blocks, subroutine, repeat_timing=extended) if subroutine is not None else None
    )
    if network_range is not None:
        check(
            len(blocks) == 1
            and subroutine is None
            and isinstance(network_range, list)
            and len(network_range) == 2
            and all(type(i) is int for i in network_range)
            and 1 <= network_range[0] <= network_range[1] <= len(blocks[0][2]),
            "network_range 需要在单个 PB 内给出 [起始网,结束网]，不可并用 subroutine",
        )
        selected = range(network_range[0], network_range[1] + 1)
    steps = sum(
        nets[i - 1].count for _, _, nets in blocks for i in (selected or range(1, len(nets) + 1))
    )
    check(network_range is None or steps, "选定网络没有程序字")
    check(steps <= 65535 and steps * cycles <= 131072, "每次扫描最多 65535 步，累计最多 131072 步")
    for pb, name, nets in blocks:
        active = []
        seen = set()
        for number in selected or range(1, len(nets) + 1):
            net = nets[number - 1]
            if not net.count:
                continue
            ops = decode(net)
            check(
                net.image[:2] == b"\x02\x00" and matches(net, ops, step_ladder=True),
                f"PB{pb} 第 {number} 网不能逐字重建，停止跟踪",
            )
            for op in ops:
                m = op["mnemonic"]
                if network_range is not None:
                    check(
                        m not in STEP_OPS | BRANCHES | {"MC", "MCE"},
                        "隔离网络范围不可包含步进、调用、跳转或 MC",
                    )
                if m == "F159":
                    check(
                        extended and not op.get("structural_only"),
                        f"PB{pb} 第 {number} 网 F159 需要 offline_model=fp_xh",
                    )
                    fpx_serial.check_mtrn(op, native)
                else:
                    check(
                        m in SUPPORTED and (not op.get("structural_only") or m in STEP_OPS),
                        f"PB{pb} 第 {number} 网 {m} 暂无跟踪语义",
                    )
                if m in COILS | CONTACTS and op["operands"][0] in fpx_serial.RELAYS:
                    check(extended and m in CONTACTS, "串口状态仅支持 fp_xh 模型的只读触点")
                if m in EDGES or m == "ALT" or m.endswith(("↑", "↓")):
                    edge_keys.add(f"{pb}/{number}/{op['offset']}")
                if m in motion.MOTION:
                    op["layout"] = motion.layout(m, op["operands"], profile)
                    op["site"] = f"{pb}/{number}/{op['offset']}"
                if m in DATA:
                    op["layout"] = _layout(op, extended)
                    if m in fpx_text.MODELED or (
                        m in ("F10", "F11") and any(mem.INDEXED.fullmatch(a) for a in op["operands"])
                    ):
                        op["dt_limit"] = mem.dt_limit(profile)
                    if not isinstance(op["layout"][2], range):
                        write_words += len(op["layout"][2])
                    check(write_words * cycles <= 131072, "累计跟踪的 DT 写入范围超过 131072 字")
            graph = flow(ops, step_ladder=True)
            nodes = {r["offset"]: r for r in graph["nodes"]}
            outputs = {r["offset"]: r["condition"] for r in graph["outputs"]}
            for op in ops:
                m = op["mnemonic"]
                if m == "MC":
                    label = op["operands"][0]
                    check(
                        len(outputs) == 1
                        and op is ops[-1]
                        and outputs[op["offset"]] is not None
                        and label not in seen,
                        "MC 需要独立的触点条件和未重复的编号",
                    )
                    active.append(label)
                    seen.add(label)
                elif m == "MCE":
                    check(
                        len(ops) == 1 and active and active.pop() == op["operands"][0],
                        "MCE 与 MC 不匹配",
                    )
                elif m == "OT":
                    dev, num = device_address(op["operands"][0])
                    check(dev in (1, 2, 3) and (dev != 2 or num < 8192), "非法 OT 目标")
            program.append((pb, name, number, ops, nodes, outputs))
        check(not active, f"PB{pb} 存在未闭合的 MC")
    link(program, isolated=subroutine is not None, repeat_timing=extended, step_calls=extended)
    return program, edge_keys


def _watch_points(points):
    check(isinstance(points, list) and 1 <= len(points) <= 64, "watch 需要 1..64 个点位")
    check(
        all(isinstance(p, str) for p in points) and len(set(points)) == len(points),
        "点位应为不重复的地址",
    )
    for p in points:
        if (
            mem.direct(p)
            or p in SYSTEM
            or p in catalog.FLAGS
            or p in fpx_serial.RELAYS
            or motion.address(p)
        ):
            continue
        dev, n = device_address(p)
        check(
            p == p.upper() and dev <= 4 and (dev != 2 or n < 512 * 16),
            f"仅观察普通 X/Y/R/L 位、定时器 T 或 DT 字，无法观察 {p}",
        )


def _written(event):
    """Same physical words, aliases and flag writes for watch counters and data breakpoints."""
    yield from event.get("flags", {})
    if event["write"]:
        if "dt_range" in event:
            interval = event["dt_range"]
            start = int(interval["start"][2:])
            yield from (f"DT{i}" for i in range(start, start + interval["count"]))
            return
        for address in event["destinations"] if "destinations" in event else (event["device"],):
            yield address
            yield from mem.aliases(address)


def _check_debug(debug):
    check(isinstance(debug, dict) and debug, "debug 需要一个事件断点")
    if len(debug) == 1 and next(iter(debug)) in ("event_index", "step_over", "step_out", "next_network"):
        value = next(iter(debug.values()))
        check(type(value) is int and 0 <= value <= 131072, "事件号须为 0..131072 的整数")
        return
    check(
        debug.keys() <= {"pb", "network", "offset", "occurrence", "written_to", "mnemonic", "power"}
        and ({"pb", "network"} <= debug.keys() or "mnemonic" in debug or "written_to" in debug)
        and ("network" not in debug or "pb" in debug)
        and ("offset" not in debug or "network" in debug),
        "断点需要 pb 和 network、mnemonic 或 written_to，可指定 occurrence 和 power",
    )
    for key in ("pb", "network", "offset", "occurrence"):
        if key in debug:
            check(
                type(debug[key]) is int and (0 if key == "offset" else 1) <= debug[key] <= 131072,
                "断点位置或命中次数无效",
            )
    if "written_to" in debug:
        _watch_points([debug["written_to"]])
    if "mnemonic" in debug:
        check(
            isinstance(debug["mnemonic"], str)
            and re.fullmatch(r"[A-Z][A-Z0-9/↑↓]{0,23}", debug["mnemonic"]),
            "mnemonic 需为大写指令名",
        )
    check("power" not in debug or type(debug["power"]) is bool, "power 需为布尔值")


def _debug_hit(debug, event):
    if not all(
        event.get(k) == debug[k] for k in ("pb", "network", "offset", "mnemonic", "power") if k in debug
    ):
        return False
    return "written_to" not in debug or debug["written_to"] in _written(event)


def _scan(
    blocks,
    bit_values,
    offset,
    limit,
    dt_values,
    scans,
    edge_memory,
    points=None,
    elapsed_ms=None,
    timer_state=None,
    stop_when=None,
    process_state=None,
    scan_state=None,
    subroutine=None,
    native=None,
    zero_timer_mode="strict",
    position_state=None,
    position_inputs=None,
    debug=None,
    offline_model="strict",
    network_range=None,
    serial_state=None,
    serial_inputs=None,
    dt_ranges=None,
    observer=None,
):
    page((), offset, limit)
    if debug is not None:
        check(stop_when is None, "debug 不接受扫描停止条件")
        _check_debug(debug)
    if points is not None:
        _watch_points(points)
    if stop_when is not None:
        check(isinstance(stop_when, dict), "stop_when 需要点位和目标值")
        _watch_points(list(stop_when))
        for key, value in stop_when.items():
            check(
                (type(value) is int and -32768 <= value <= 32767)
                if mem.direct(key) or motion.address(key)
                else type(value) is bool,
                "断点值需要布尔位或 16 位有符号 DT",
            )
    frames = [{}] if scans is None else scans
    check(isinstance(frames, list) and 1 <= len(frames) <= 256, "scans 需要 1..256 个输入快照")
    for frame in frames:
        check(isinstance(frame, dict) and len(frame) <= 1600, "单次只允许提供 X 位的变化")
        for key, value in frame.items():
            check(
                isinstance(key, str)
                and key.startswith("X")
                and key == key.upper()
                and type(value) is bool,
                "每次扫描仅能更新 X 位，值为布尔型",
            )
            device_address(key)
    program, required = _compile(blocks, len(frames), subroutine, native, offline_model, network_range)
    axes = motion.Axes(
        program,
        native,
        position_state,
        position_inputs,
        len(frames),
        set(points or ()) | set(stop_when or ()),
    )
    check(axes.mode == "requests" or elapsed_ms is not None, "匀速或梯形定位模型需逐次指定 elapsed_ms")
    processes = ProcessState(program, process_state, across_blocks=offline_model == "fp_xh")
    cursor = scan_cursor(scan_state)
    observed = set(points or ()) | set(stop_when or ())
    observed.update(
        op["operands"][0] for _, _, _, ops, _, _ in program for op in ops if op["mnemonic"] in CONTACTS
    )
    check(
        elapsed_ms is not None or not observed.intersection(PERIOD_MS), "时钟继电器需逐次提供 elapsed_ms"
    )
    state, words, memory = initial_state(
        required, bit_values, dt_values, edge_memory, external_timers(program), dt_ranges
    )
    serial = fpx_serial.Serial(native, offline_model, serial_state, serial_inputs, len(frames), observed)
    if debug and debug.get("written_to") in fpx_serial.RELAYS:
        check(offline_model == "fp_xh", "串口状态断点需要 offline_model=fp_xh")
    timers, durations = clock(program, frames, elapsed_ms, timer_state, state, zero_timer_mode)
    result = _run(
        blocks,
        program,
        frames,
        state,
        words,
        memory,
        timers,
        durations,
        points,
        offset,
        limit,
        stop_when,
        processes,
        cursor,
        observed.intersection(SYSTEM | catalog.FLAGS | fpx_serial.RELAYS),
        axes,
        zero_timer_mode,
        debug,
        serial,
        observer,
    )
    if offline_model != "strict" or zero_timer_mode != "strict" or network_range is not None:
        result["assumptions"] = _assumptions(offline_model, zero_timer_mode, network_range)
    if processes.unresolved:
        result["unresolved_steps"] = processes.unresolved
    return result


def initial_state(required, bit_values, dt_values, edge_memory, external=(), dt_ranges=None):
    memory = {} if edge_memory is None else edge_memory
    check(
        isinstance(memory, dict) and all(type(v) is bool for v in memory.values()),
        "edge_memory 需要布尔值",
    )
    if set(memory) != required:
        missing = sorted(required - memory.keys())[:20]
        raise ValueError(
            f"edge_memory 必须对应每个边沿指令，缺少 {missing}，多余 {len(memory.keys() - required)} 个"
        )
    memory = memory.copy()
    check(isinstance(bit_values, dict) and len(bit_values) <= 4096, "请给出不超过 4096 个显式位值")
    missing = sorted(set(external) - bit_values.keys())
    check(not missing, f"所选程序未定义定时器 {missing}，请通过 bit_values 显式提供外部触点值")
    state = {}
    for name, value in bit_values.items():
        check(
            isinstance(name, str)
            and type(value) is bool
            and name == name.upper()
            and (name.startswith(("R", "X", "Y", "L")) or name in external),
            "仅使用大写 R/X/Y/L 或外部定时器触点和布尔值",
        )
        device_address(name)
        check(
            name not in SYSTEM | catalog.FLAGS | fpx_serial.RELAYS and name != "R9015",
            "系统继电器不能设初值",
        )
        state[name] = value
    words = None
    if dt_ranges is not None and dt_values is None:
        dt_values = {}
    if dt_values is not None:
        words = mem.DTImage(dt_ranges)
        check(isinstance(dt_values, dict) and len(dt_values) <= 4096, "请给出不超过 4096 个 DT 初值")
        for name, value in dt_values.items():
            check(
                mem.direct(name) and type(value) is int and -32768 <= value <= 32767,
                "DT、I、WR、WY 初值应为有符号 16 位整数",
            )
            if name.startswith(mem.WORD_RELAYS):
                check(not set(mem.relay_bits(name)) & state.keys(), f"{name} 与 {name[1]} 位重复设初值")
            mem.put_word(name, value, words, state)
    return state, words, memory


def _observe(p, state, words, relays, axes):
    if motion.address(p):
        return axes.read(p)
    value = mem.read_word(p, words or {}, state) if mem.direct(p) else relays.get(p, state.get(p))
    check(value is not None, f"观察点 {p} 无可用值，请给出初值")
    return value


def _run(
    blocks,
    program,
    frames,
    state,
    words,
    memory,
    timers,
    durations,
    points,
    offset,
    limit,
    stop_when,
    processes,
    cursor,
    observed,
    axes,
    zero_timer_mode,
    debug,
    serial,
    observer=None,
):
    event_index = matches_seen = 0
    stepping = next((k for k in ("step_over", "step_out", "next_network") if debug and k in debug), None)
    origin = None
    events = []
    total = 0
    previous = None
    hit = False
    budget = [131072, 131072]
    for cycle, frame in enumerate(frames, 1):
        state.update(frame)
        if observer is not None:
            observer.begin(cycle, state, words)
        relays = system_image(cursor, durations[cycle - 1])
        writes = {} if points is None else dict.fromkeys(points, 0)
        try:
            serial.begin(cycle, relays, words, budget)
            axes.begin(cycle, durations[cycle - 1])
            for event in _execute(
                program,
                state,
                words,
                memory,
                cycle,
                timers,
                durations[cycle - 1],
                processes,
                budget,
                relays,
                axes,
                serial,
            ):
                if debug is not None:
                    if stepping:
                        depth = event.get("call_depth", 0)
                        location = (cycle, event["pb"], event["network"])
                        if event_index == debug[stepping]:
                            origin = depth, location
                        elif origin is not None:
                            if stepping == "next_network":
                                hit = location != origin[1]
                            else:
                                hit = depth < origin[0] or (
                                    stepping == "step_over" and depth == origin[0]
                                )
                    elif "event_index" in debug:
                        hit = event_index == debug["event_index"]
                    elif _debug_hit(debug, event):
                        matches_seen += 1
                        hit = matches_seen == debug.get("occurrence", 1)
                    if hit:
                        return dict(
                            breakpoint_hit=True,
                            event=event,
                            event_index=event_index,
                            next_event_index=event_index + 1,
                            events_seen=event_index + 1,
                            values={p: _observe(p, state, words, relays, axes) for p in points or []},
                            hardware_access=False,
                            live_verified=False,
                        )
                    event_index += 1
                    continue
                if points is not None:
                    for address in _written(event):
                        if address in writes:
                            writes[address] += 1
                            if observer is not None:
                                observer.write(
                                    event, address, _observe(address, state, words, relays, axes)
                                )
                    if observer is not None:
                        observer.read(event)
                    continue
                if offset <= total < offset + limit:
                    events.append(event)
                total += 1
            axes.end()
            if debug is not None:
                continue
            if points is not None:
                values = {p: _observe(p, state, words, relays, axes) for p in points}
                if offset <= total < offset + limit:
                    changed = [p for p in points if previous is not None and values[p] != previous[p]]
                    events.append(dict(cycle=cycle, values=values, changed=changed, writes=writes))
                    if processes.defined:
                        events[-1]["process_state"] = processes.snapshot()
                previous = values
                total += 1
            if stop_when is not None:
                if {k: _observe(k, state, words, relays, axes) for k in stop_when} == stop_when:
                    hit = True
                    break
        except ValueError as exc:
            raise ValueError(f"第 {cycle} 次扫描停止。{exc}") from exc
    if debug is not None:
        return dict(
            breakpoint_hit=False,
            event=None,
            next_event_index=None,
            events_seen=event_index,
            hardware_access=False,
            live_verified=False,
        )
    snapshot = words.snapshot() if words is not None else dict(dt_values={})
    return dict(
        items=events,
        total=total,
        next_offset=offset + limit if offset + limit < total else None,
        final_bits=state,
        final_dt=snapshot["dt_values"],
        **({"dt_ranges": snapshot["dt_ranges"]} if "dt_ranges" in snapshot else {}),
        edge_memory=memory,
        timer_state=timers,
        zero_timer_mode=zero_timer_mode,
        external_timers=sorted(external_timers(program)),
        **axes.result(),
        **serial.result(),
        scan_state=cursor,
        system_relays={k: relays[k] for k in sorted(observed) if k in relays},
        **({"process_state": processes.snapshot()} if processes.defined else {}),
        duration_ms=sum(durations[:cycle]),
        breakpoint_hit=hit,
        live_verified=False,
        hardware_access=False,
        cycles=cycle,
        program_order=[dict(pb=pb, name=name) for pb, name, _ in blocks],
    )


def trace(
    nets,
    bit_values,
    offset,
    limit,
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
    native=None,
    *,
    offline_model="strict",
    network_range=None,
    dt_ranges=None,
    serial_state=None,
    serial_inputs=None,
):
    result = _scan(
        [(1, "", nets)],
        bit_values,
        offset,
        limit,
        dt_values,
        scans,
        edge_memory,
        elapsed_ms=elapsed_ms,
        timer_state=timer_state,
        process_state=process_state,
        scan_state=scan_state,
        zero_timer_mode=zero_timer_mode,
        position_state=position_state,
        position_inputs=position_inputs,
        native=native,
        offline_model=offline_model,
        network_range=network_range,
        dt_ranges=dt_ranges,
        serial_state=serial_state,
        serial_inputs=serial_inputs,
    )
    return result | dict(
        mode="offline_pb_scan", offline_model=offline_model, network_range=network_range
    )


def _active(native, programs=None):
    selected = None
    if programs is None:
        native.require_known_flags()
    else:
        check(
            isinstance(programs, list)
            and 1 <= len(programs) <= 1024
            and all(isinstance(p, str) for p in programs),
            "programs 需要 PB 名称或 #序号列表",
        )
        selected = {native.index(p) + 1 for p in programs}
        check(len(selected) == len(programs), "所选 PB 重复")
        check(
            all(native.programs[p - 1]["enabled"] is True for p in selected),
            "仅能单独模拟已确认启用的 PB",
        )
    blocks = [
        (pb, p["name"], nets)
        for pb, (p, nets) in enumerate(zip(native.programs, native.networks, strict=True), 1)
        if p["enabled"] and (selected is None or pb in selected)
    ]
    check(blocks, "没有启用的 PB")
    return blocks


def position_sites(native, offset=0, limit=100, *, programs=None, include_conditions=False):
    """Static references, including instructions never reached by the selected stimuli."""
    page([], offset, limit)
    selected = (
        _active(native, programs)
        if programs is not None
        else [
            (i, p["name"], nets)
            for i, (p, nets) in enumerate(zip(native.programs, native.networks, strict=True), 1)
        ]
    )
    image = motion.settings(native)
    counts = Counter()
    rows = []
    total = unverified = 0
    for pb, name, nets in selected:
        process = None
        for number, net in enumerate(nets, 1):
            if not net.count:
                continue
            ops = decode(net)
            exact = net.image[:2] == b"\x02\x00" and matches(net, ops, step_ladder=True)
            if not exact:
                unverified += 1
                process = None
            graph = None
            for op in ops:
                m = op["mnemonic"]
                if exact and m in ("SSTP", "STPE"):
                    process = int(op["operands"][0]) if m == "SSTP" else None
                if m not in motion.MOTION:
                    continue
                counts[m] += 1
                total += 1
                if not offset < total <= offset + limit:
                    continue
                row = dict(
                    pb=pb,
                    pb_name=name,
                    enabled=native.programs[pb - 1]["enabled"],
                    network=number,
                    process=process,
                    key=f"{pb}/{number}/{op['offset']}",
                    **{
                        k: op.get(k) for k in ("step", "offset", "row", "column", "mnemonic", "operands")
                    },
                )
                try:
                    check(exact and not op.get("structural_only"), "指令或网络尚未逐字核实")
                    spec = motion.layout(m, op["operands"], native.profile)
                    row.update(motion.details(m, spec, image))
                    if include_conditions:
                        if graph is None:
                            graph = flow(ops, step_ladder=True)
                        row["local_condition"] = output_condition(ops, graph, op["offset"])
                except ValueError as exc:
                    row["reason"] = str(exc)
                rows.append(row)
    return dict(
        mode="position_sites",
        items=rows,
        by_mnemonic=dict(counts),
        total=total,
        next_offset=offset + limit if offset + limit < total else None,
        unverified_networks=unverified,
        hardware_access=False,
        live_verified=False,
        note="按文件顺序列出识别到的定位指令。未筛选时保留停用及状态未知的块。startup_value 仅为文件设定，空值需运行时提供。局部条件未考虑跨网执行和硬件响应。",
    )


def _assumptions(model, zero, network_range=None):
    values = {}
    if model == "fp_xh":
        values.update(
            serial="只处理显式接收帧和发送完成事件，按扫描边界更新，未模拟物理帧或远端应答",
            dgt_h22="从 16 位源字按第 2、3、0 数位循环读取",
            mul_id="ID 只保存乘积低字，事件单列未映射高字",
            subroutine_timing="按文件顺序跨 PB 扫描步进区，活动步调用 SUB 后返回。DF 和边沿触点每次访问更新历史，定时器每扫仅首次访问计入时间",
        )
    if zero != "strict":
        values["tmx_k0"] = zero
    if network_range is not None:
        values["network_range"] = "仅执行指定普通网络，未求值范围外的控制条件"
    return values


def _model_label(op):
    m, args = op["mnemonic"], op["operands"]
    if m == "F30" and mem.INDEX.fullmatch(args[-1]):
        return "F30 ID" if args[-1] == "ID" else "F30 index pair"
    if m == "F6" and args[1] == "H22":
        return "F6 H22"
    if m == "F11" and _dt(args[1]) and _dt(args[2]) and int(args[2][2:]) - int(args[1][2:]) >= 256:
        return "F11 range"


def blockers(
    native,
    offset=0,
    limit=100,
    *,
    programs=None,
    include_conditions=False,
    zero_timer_mode="strict",
    offline_model="strict",
):
    """List every static instruction/operand gap, even in a PB that failed preflight."""
    page([], offset, limit)
    zero_policy(zero_timer_mode)
    extended = fpx_serial.enabled(native.profile, offline_model)
    modeled = Counter()
    if programs is None:
        selected = [
            (i, p["name"], nets)
            for i, (p, nets) in enumerate(zip(native.programs, native.networks, strict=True), 1)
            if p["enabled"]
        ]
    else:
        selected = _active(native, programs)
    counts, kinds, per_block = Counter(), Counter(), Counter()
    rows = []
    for pb, pb_name, nets in selected:
        step_region = None
        for number, net in enumerate(nets, 1):
            if not net.count:
                continue
            ops = decode(net)
            exact = net.image[:2] == b"\x02\x00" and matches(net, ops, step_ladder=True)
            graph = None
            if not exact:
                step_region = None
            for op in ops:
                m = op["mnemonic"] or "raw"
                if exact and m in ("SSTP", "STPE"):
                    step_region = int(op["operands"][0]) if m == "SSTP" else None
                issue = "operand"
                try:
                    if not exact:
                        issue = "unverified_network"
                        raise ValueError("网络未能逐字复原，请先检查完整网络")
                    if extended and m == "F159" and not op.get("structural_only"):
                        fpx_serial.check_mtrn(op, native)
                        modeled[m] += 1
                        continue
                    if m not in SUPPORTED or op.get("structural_only") and m not in STEP_OPS:
                        issue = "instruction"
                        if m == "F159":
                            raise ValueError(
                                "已识别 MTRN 通讯，使用 offline_model=fp_xh 可离线模拟，外部帧由调用方提供"
                            )
                        raise ValueError("尚无离线执行语义")
                    if m in DATA or m == "CMP":
                        if m in fpx_text.MODELED:
                            fpx_text.check_layout(op, native.profile)
                        bits, sources, _ = (
                            _layout(op, extended) if m in DATA else (op["bits"], op["operands"], [])
                        )
                        for source in sources:
                            if mem.direct(source) or mem.INDEXED.fullmatch(source):
                                _span(source, bits)
                            else:
                                _value(source, {}, bits)
                        if label := _model_label(op):
                            modeled[label] += 1
                    elif m in CONTACTS | COILS:
                        bit = op["operands"][0]
                        if mem.INDEXED_R.fullmatch(bit):
                            continue
                        if bit in fpx_serial.RELAYS and m in CONTACTS:
                            check(extended, f"{bit} 串口状态需要 offline_model=fp_xh")
                            modeled["COM relay"] += 1
                            continue
                        dev, num = device_address(bit)
                        check(
                            (m in CONTACTS and (bit in SYSTEM | catalog.FLAGS or bit == "R9015"))
                            or ((dev != 2 or num < 8192) and (m in CONTACTS or dev in (1, 2, 3))),
                            f"不支持的位地址 {bit}",
                        )
                    elif m == "LOOP":
                        check(_dt(op["operands"][1]), "LOOP 需要直接 DT")
                    elif m in motion.MOTION:
                        motion.layout(m, op["operands"], native.profile)
                        modeled[m] += 1
                    elif m in TIMED:
                        timer_specs([(pb, "", number, [op], {}, {})], zero_timer_mode)
                        if op["operands"][1] == "K0":
                            modeled["TMX K0"] += 1
                except ValueError as error:
                    if offset <= sum(kinds.values()) < offset + limit:
                        item = dict(
                            pb=pb,
                            pb_name=pb_name,
                            network=number,
                            offset=op["offset"],
                            key=f"{pb}/{number}/{op['offset']}",
                            step=op["step"],
                            row=op.get("row"),
                            column=op.get("column"),
                            mnemonic=m,
                            operands=op["operands"],
                            category=issue,
                            reason=str(error),
                        )
                        if include_conditions:
                            if exact and graph is None:
                                graph = flow(ops, step_ladder=True)
                            item.update(
                                process=step_region,
                                local_condition=(
                                    output_condition(ops, graph, op["offset"]) if graph else None
                                ),
                            )
                        rows.append(item)
                    counts[m] += 1
                    kinds[issue] += 1
                    per_block[pb] += 1
                    if not exact:
                        break
    total = sum(kinds.values())
    return dict(
        mode="blockers",
        assumptions=_assumptions(offline_model, zero_timer_mode),
        offline_model=offline_model,
        zero_timer_mode=zero_timer_mode,
        modeled=dict(modeled),
        items=rows,
        total=total,
        next_offset=offset + limit if offset + limit < total else None,
        by_mnemonic=dict(counts),
        by_category=dict(kinds),
        by_program=[dict(pb=pb, name=name, count=per_block[pb]) for pb, name, _ in selected],
        hardware_access=False,
        live_verified=False,
        checked_blocks=[p for p, _, _ in selected],
        note="仅列已启用块的指令和操作数缺口，未复原网络只列一次。local_condition 仅为本网左侧条件，空值表示未提取。跨网结构、计时器绑定和初值需求另查 coverage 与 requirements。",
    )


def coverage(native, offset=0, limit=100, *, zero_timer_mode="strict", offline_model="strict"):
    """Probe each PB independently, without running it or guessing initial values."""
    page([], offset, limit)
    zero_policy(zero_timer_mode)
    extended = fpx_serial.enabled(native.profile, offline_model)
    rows = []
    for pb, info in enumerate(native.programs, 1):
        row = dict(
            pb=pb,
            name=info["name"],
            enabled=info["enabled"],
            steps=info["steps"],
            networks_with_steps=info["networks_with_steps"],
            ready=False,
        )
        if info["enabled"] is None:
            row.update(reason="启用状态未确认", enable_flags=info["enable_flags"])
        elif not info["enabled"]:
            row.update(reason="已停用")
        elif not info["steps"]:
            row.update(reason="无可执行步")
        else:
            try:
                report = requirements(
                    native,
                    0,
                    1,
                    programs=[f"#{pb}"],
                    zero_timer_mode=zero_timer_mode,
                    offline_model=offline_model,
                )
                row.update(
                    ready=True,
                    inputs_by_kind=report["inputs_by_kind"],
                    requires_elapsed_ms=report["requires_elapsed_ms"],
                    modeled=report["modeled"],
                    external_timers=report["external_timers"],
                )
            except ValueError as exc:
                row.update(reason=str(exc))
            try:
                row["subroutines"] = regions(
                    [(pb, info["name"], native.networks[pb - 1])], repeat_timing=extended
                )
            except ValueError as exc:
                row["subroutine_issue"] = str(exc)
        rows.append(row)
    return page(rows, offset, limit) | dict(
        mode="coverage",
        offline_model=offline_model,
        zero_timer_mode=zero_timer_mode,
        hardware_access=False,
        live_verified=False,
        ready_blocks=sum(r["ready"] for r in rows),
        note="按 PB 独立预检。ready 表示可以提供初值尝试模拟，不表示整机可运行。",
    )


def requirements(
    native,
    offset=0,
    limit=100,
    *,
    programs=None,
    subroutine=None,
    zero_timer_mode="strict",
    offline_model="strict",
    network_range=None,
):
    """List inputs and writers without inventing edge history or evaluating any rung."""
    blocks = _active(native, programs)
    program, _ = _compile(blocks, 1, subroutine, native, offline_model, network_range)
    processes = ProcessState(program, across_blocks=offline_model == "fp_xh")
    timers = timer_specs(program, zero_timer_mode)
    modeled = Counter("TMX K0" for spec in timers.values() if "zero_timer_mode" in spec)
    channels = set()
    defaults = (
        motion.settings(native)
        if any("site" in op for _, _, _, ops, _, _ in program for op in ops)
        else {}
    )
    ports = {p: fpx_serial.port_config(native, p) for p in fpx_serial.ports_of(program)}
    records = {}
    unconditional = set()

    def point(address, kind, needs_initial, where, writer=False):
        record = records.setdefault(
            address, dict(address=address, kind=kind, initial=False, reads=0, writes=0, first=where)
        )
        if needs_initial and address not in unconditional:
            record["initial"] = True
        if writer:
            record.setdefault("first_writer", where)
            record["last_writer"] = where
        record["writes" if writer else "reads"] += 1

    def word_point(name, where, writer=False):
        if index := mem.INDEXED.fullmatch(name):
            point(index[1], "dt_values", True, where)
            point(name, "indexed_dt", False, where, writer)
            records[name]["dynamic"] = True
        elif name.startswith(mem.WORD_RELAYS):
            for bit in mem.relay_bits(name):
                point(bit, "bit_values", True, where, writer)
        else:
            point(name, "dt_values", True, where, writer)

    inside = in_subroutine = False
    forward_jump = any(
        op["mnemonic"] == "LOOP" and op["target_pc"] > pc
        for pc, (_, _, _, ops, _, _) in enumerate(program)
        for op in ops
    )
    for pb, name, number, ops, _, _ in program:
        for op in ops:
            m = op["mnemonic"]
            if m in ("SSTP", "STPE"):
                inside = m == "SSTP"
            if m in ("SUB", "RET"):
                in_subroutine = m == "SUB"
                if in_subroutine:
                    # A CALL may precede a main-program assignment that's physically before SUB.
                    unconditional.clear()
            if m in STACK:
                continue
            at = op["offset"]
            where = dict(pb=pb, pb_name=name, network=number, offset=at, mnemonic=m)
            if m in EDGES or m == "ALT" or m.endswith(("↑", "↓")):
                point(f"{pb}/{number}/{at}", "edge_memory", True, where)
            if m == "F159":
                modeled[m] += 1
                table, length, port = op["operands"]
                p = port[1:]
                if length != "K0":
                    word_point(length, where)
                    point(table, "dt_values", False, where, True)
                    records[table]["payload_start"] = f"DT{int(table[2:]) + 1}"
                    records[table]["byte_count"] = length
                point(ports[p]["rx_start"], "dt_values", False, where, True)
                for flag, names in fpx_serial.FLAGS[p].items():
                    if flag == "rx_done" or length != "K0":
                        for address in names:
                            point(address, "serial_state", False, where, True)
            elif m == "LOOP":
                target = op["operands"][1]
                point(target, "dt_values", True, where)
                point(target, "dt_values", True, where, True)
            elif m in motion.MOTION:
                modeled[m] += 1
                layout = op["layout"]
                if m in ("F380", "F381") and not layout.get("calculation_only"):
                    channels.add(layout["channel"])
                for role in ("sources", "destinations"):
                    for addr in layout.get(role, ()):
                        writer = role == "destinations"
                        if motion.address(addr):
                            point(
                                addr,
                                "position_state.words",
                                not writer and addr not in defaults,
                                where,
                                writer,
                            )
                            if addr in defaults:
                                records[addr]["startup_value"] = defaults[addr]
                        else:
                            word_point(addr, where, writer)
            elif m in TIMED:
                timer, src = op["operands"]
                if _dt(src):
                    point(src, "dt_values", True, where)
                point(timer, "timer_state", False, where, True)
            elif m in CONTACTS or m in COILS:
                bit = op["operands"][0]
                if match := mem.INDEXED_R.fullmatch(bit):
                    point(match[1], "dt_values", True, where)
                    point(bit, "indexed_bit", False, where, m in COILS)
                    records[bit]["dynamic"] = True
                    continue
                if bit in fpx_serial.RELAYS and m in CONTACTS:
                    modeled["COM relay"] += 1
                    point(bit, "serial_state", False, where)
                    continue
                if (bit in SYSTEM | catalog.FLAGS or bit == "R9015") and m in CONTACTS:
                    check(bit != "R9015" or inside, "R9015 仅能在步进区域读取")
                    point(bit, "system_relay", False, where)
                    continue
                dev, num = device_address(bit)
                if dev == 4 and bit in timers and m in CONTACTS:
                    point(bit, "timer_state", False, where)
                    continue
                if dev == 4 and m in CONTACTS:
                    point(bit, "bit_values", True, where)
                    records[bit]["external_timer"] = True
                    continue
                check(
                    dev < 4 and (dev != 2 or num < 8192) and not (dev == 0 and m in COILS),
                    f"PB{pb} 第 {number} 网不能跟踪 {bit}",
                )
                optional = inside or in_subroutine or forward_jump
                point(bit, "bit_values", optional or m != "OT", where, m in COILS)
                if m == "OT" and not optional:
                    unconditional.add(bit)
            elif m in DATA or m == "CMP":
                bits, sources, targets = op["layout"] if m in DATA else (op["bits"], op["operands"], [])
                if m in catalog.TESTS:
                    for flag in ("R900A", "R900B", "R900C"):
                        point(flag, "system_relay", False, where, True)
                if label := _model_label(op):
                    modeled[label] += 1
                if m in ("F64", "F30"):
                    point("R900B", "system_relay", False, where, True)
                if m in ("F60", "F61", "F100", "F101", "F102", "F103"):
                    point("R9009", "system_relay", False, where, True)
                if m in IN_PLACE:
                    for addr in targets:
                        word_point(addr, where)
                for s in sources:
                    if not mem.direct(s) and not mem.INDEXED.fullmatch(s):
                        _value(s, {}, bits)
                        continue
                    for addr in _span(s, bits):
                        word_point(addr, where)
                if isinstance(targets, range):
                    lo, hi = op["operands"][1:]
                    address = lo + ".." + hi
                    point(address, "dt_ranges", False, where, True)
                    records[address].update(start=lo, end=hi, count=len(targets))
                else:
                    for addr in targets:
                        word_point(addr, where, True)
    rows = list(records.values())
    return page(rows, offset, limit) | dict(
        mode="requirements",
        assumptions=_assumptions(offline_model, zero_timer_mode, network_range),
        offline_model=offline_model,
        network_range=network_range,
        serial_ports=ports,
        zero_timer_mode=zero_timer_mode,
        modeled=dict(modeled),
        processes=sorted(processes.defined),
        unresolved_steps=processes.unresolved,
        isolated=programs is not None or subroutine is not None or network_range is not None,
        subroutine=subroutine,
        timers=timers,
        linear_coordinates=[f"PM{ch}.1.{i}" for ch in sorted(channels) for i in (2, 3)],
        external_timers=sorted(external_timers(program)),
        requires_elapsed_ms=bool(timers or records.keys() & PERIOD_MS.keys()),
        clock_periods_ms={k: period for k, period in PERIOD_MS.items() if k in records},
        indexed_addresses=[key for key, row in records.items() if row.get("dynamic")],
        live_verified=False,
        hardware_access=False,
        cycles=0,
        program_order=[dict(pb=pb, name=name) for pb, name, _ in blocks],
        inputs_by_kind={
            key: sum(r["initial"] and r["kind"] == key for r in rows)
            for key in ("bit_values", "dt_values", "edge_memory")
            + (("position_state.words",) if any(k in motion.XH_MOTION for k in modeled) else ())
        },
        multiple_writers=sum(r["writes"] > 1 for r in rows),
        note="initial 为静态初值需求。indexed_addresses 需按实际变址结果补充 DT 字和 R 位初值。WR、WY 展开为 R、Y 位。writes 统计写入位置，不表示实际执行次数。",
    )


def compare_k0(native, points, observed=None, **inputs):
    """Compare hypotheses against the same scans. No inference of PLC timing from polling."""
    frames = inputs.get("scans")
    n = 1 if frames is None else len(frames)
    check(
        isinstance(points, list) and 1 <= len(points) <= 16 and 1 <= n <= 64,
        "比较限 1..16 个点、1..64 次扫描",
    )
    if observed is not None:
        check(
            isinstance(observed, list)
            and len(observed) == n
            and all(
                isinstance(row, dict)
                and row
                and row.keys() <= set(points)
                and all(type(value) in (bool, int) for value in row.values())
                for row in observed
            ),
            "观测行必须和扫描一一对应，且只含 points 中的点位",
        )
    predictions, first_mismatch = {}, {}
    for model in ("immediate", "next_scan"):
        result = trace_project(native, points=points, zero_timer_mode=model, **inputs)
        timers = [key for key, t in result["timer_state"].items() if t.get("zero_timer_mode") == model]
        check(timers, "所选程序中没有 TMX K0")
        values = [item["values"] for item in result["items"]]
        check(len(values) == n, "扫描记录不完整")
        predictions[model] = values
        if observed is not None:
            for i, (want, got) in enumerate(zip(observed, values, strict=True), 1):
                for k, val in want.items():
                    check(type(val) is type(got[k]), "观测值类型与点位不符")
                    if val != got[k] and model not in first_mismatch:
                        first_mismatch[model] = dict(cycle=i, point=k, observed=val, predicted=got[k])
    rows = []
    for i, (early, late) in enumerate(zip(*predictions.values(), strict=True), 1):
        changed = [k for k in points if early[k] != late[k]]
        if changed:
            rows.append(dict(cycle=i, points=changed, immediate=early, next_scan=late))
    matches = None if observed is None else [k for k in predictions if k not in first_mismatch]
    return dict(
        mode="compare_k0",
        assumptions=_assumptions(
            inputs.get("offline_model", "strict"), "immediate / next_scan", inputs.get("network_range")
        ),
        offline_model=inputs.get("offline_model", "strict"),
        network_range=inputs.get("network_range"),
        timers=timers,
        cycles=n,
        differences=rows,
        first_mismatch=first_mismatch,
        matching_models=matches,
        hardware_access=False,
        live_verified=False,
        note="仅比较复位起点与给定扫描输入。观测来源、扫描同步与硬件行为未核实，不会更改默认策略。",
    )


def trace_project(
    native,
    bit_values,
    offset=0,
    limit=100,
    dt_values=None,
    scans=None,
    edge_memory=None,
    points=None,
    elapsed_ms=None,
    timer_state=None,
    stop_when=None,
    *,
    programs=None,
    subroutine=None,
    process_state=None,
    scan_state=None,
    zero_timer_mode="strict",
    position_state=None,
    position_inputs=None,
    offline_model="strict",
    network_range=None,
    serial_state=None,
    serial_inputs=None,
    dt_ranges=None,
    observer=None,
):
    """Scan active PBs in file order, preserving state shared by blocks and consecutive scans."""
    blocks = _active(native, programs)
    return _scan(
        blocks,
        bit_values,
        offset,
        limit,
        dt_values,
        scans,
        edge_memory,
        points,
        elapsed_ms,
        timer_state,
        stop_when,
        process_state,
        scan_state,
        subroutine,
        native,
        zero_timer_mode,
        position_state,
        position_inputs,
        offline_model=offline_model,
        network_range=network_range,
        serial_state=serial_state,
        serial_inputs=serial_inputs,
        dt_ranges=dt_ranges,
        observer=observer,
    ) | dict(
        offline_model=offline_model,
        network_range=network_range,
        mode="offline_project_scan" if points is None else "offline_project_watch",
        isolated=programs is not None or subroutine is not None or network_range is not None,
        subroutine=subroutine,
    )
