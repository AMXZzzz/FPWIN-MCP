"""FP-XH scan-boundary COM model. Pure memory operations, no device transport."""

import re
from struct import unpack_from

from . import fpx_words as mem
from .fpx_motion import PROFILES
from .project import check

# WUME-FPXHPGRG-01 §21.8 and WR913/914. Parentheses in the tables are aliases.
FLAGS = {
    "0": {"rx_done": ("R9132", "R903E"), "tx_ready": ("R9133", "R903F")},
    "1": {"rx_done": ("R913A", "R9038"), "tx_ready": ("R913B", "R9039")},
    "2": {"rx_done": ("R9142", "R9048"), "tx_ready": ("R9143", "R9049")},
    "3": {"rx_done": ("R914A",), "tx_ready": ("R914B",)},
}
PORT = {bit: p for p, groups in FLAGS.items() for names in groups.values() for bit in names}
RELAYS = set(PORT)
REGISTERS = {"0": 420, "1": 416, "2": 418, "3": 422}


def enabled(profile, model):
    check(model in ("strict", "fp_xh"), "offline_model 只能选 strict 或 fp_xh")
    if model == "fp_xh":
        check(profile in PROFILES, "fp_xh 离线模型只用于 FP-XH 工程")
        return True
    return False


def port_config(native, p):
    """Read system-register pairs from the existing project, never infer from user DT names."""
    check(native.profile in PROFILES and p in REGISTERS, "不支持该机型或串口")
    start, end = native.sections[1]
    pos = start + 32 + 2 * REGISTERS[p]
    check(pos + 4 <= end, "GR7 系统寄存器不完整")
    base, capacity = unpack_from(">HH", native.data, pos)
    return dict(rx_start=f"DT{base}", rx_words=capacity, flags=dict(FLAGS[p]))


def check_mtrn(op, native):
    table, n, port = op["operands"]
    check(
        mem.dt(table) and (mem.dt(n) or n == "K0") and port in ("K0", "K1", "K2", "K3"),
        "只模拟 F159 DT、DT/K0、K0..K3 形式",
    )
    p = port[1:]
    config = port_config(native, p)
    check_rx(config, p)
    return p


def check_rx(config, p):
    base = int(config["rx_start"][2:])
    capacity = config["rx_words"]
    check(2 <= capacity <= 2048 and base + capacity <= 32765, f"COM{p} 接收缓冲区配置无效")
    return base, capacity


def ports_of(program):
    ports = set()
    for _, _, _, ops, _, _ in program:
        for op in ops:
            if op["mnemonic"] == "F159":
                ports.add(op["operands"][2][1:])
            elif op["operands"] and op["operands"][0] in PORT:
                ports.add(PORT[op["operands"][0]])
    return sorted(ports)


class Serial:
    """Completed frames are injected by the caller. TX completion never implies an RX reply."""

    def __init__(self, native, model, state, inputs, cycles, observed=()):
        self.ports = {}
        self.config = {}
        self.events = []
        self.inputs = [{}] * cycles if inputs is None else inputs
        check(
            isinstance(self.inputs, list) and len(self.inputs) == cycles,
            "serial_inputs 需与 scans 等长",
        )
        if model == "strict":
            check(
                state is None and inputs is None and not RELAYS.intersection(observed),
                "串口状态和输入需要 offline_model=fp_xh",
            )
            return
        # Model injected general-purpose events even when the saved port uses
        # another protocol. Expose that assumption with each affected port.
        from . import gr7_settings

        self.protocols = {}
        if native.profile == gr7_settings.MODELS["FP_XH_T"]:
            data = gr7_settings.words(gr7_settings.payload(native))
            if data[0] == 32:
                self.protocols = {
                    name[-1]: row["protocol"] for name, row in gr7_settings.ports(data).items()
                }
        state = {} if state is None else state
        check(
            isinstance(state, dict) and state.keys() <= FLAGS.keys(), "serial_state 需按端口 0..3 提供"
        )
        # Watching a flag must not change controller state or the replay checksum.
        for frame in self.inputs:
            check(isinstance(frame, dict) and frame.keys() <= FLAGS.keys(), "serial_inputs 包含未知串口")
            for row in frame.values():
                check(
                    isinstance(row, dict)
                    and row
                    and row.keys() <= {"rx_hex", "tx_complete"}
                    and ("tx_complete" not in row or row["tx_complete"] is True),
                    "串口事件只接受 rx_hex 和 tx_complete=true",
                )
                if "rx_hex" in row:
                    data = row["rx_hex"]
                    check(
                        isinstance(data, str)
                        and len(data) <= 4096
                        and re.fullmatch(r"(?:[0-9a-fA-F]{2})+", data),
                        "rx_hex 需要 1..2048 字节连续十六进制数据",
                    )
        for p in FLAGS:
            self.config[p] = port_config(native, p)
            item = state.get(p, {})
            check(
                isinstance(item, dict)
                and item.keys() <= FLAGS[p].keys()
                and all(type(v) is bool for v in item.values()),
                f"COM{p} 状态需用 rx_done、tx_ready 布尔值",
            )
            self.ports[p] = dict(rx_done=False, tx_ready=True) | item
            # A ladder write to the count word does not acknowledge reception.
            # Only a new frame or an executed F159 changes rx_done.

    def _image(self, p):
        return {bit: self.ports[p][flag] for flag, names in FLAGS[p].items() for bit in names}

    def begin(self, cycle, relays, words, budget):
        incoming = []
        for p, row in self.inputs[cycle - 1].items():
            port = self.ports[p]
            if row.get("tx_complete"):
                check(not port["tx_ready"], f"COM{p} 没有待完成的发送")
                port["tx_ready"] = True
                self.events.append(dict(cycle=cycle, port=p, action="tx_complete"))
            if "rx_hex" in row:
                check(not port["rx_done"], f"COM{p} 接收完成后尚未通过 F159 重新允许接收")
                check(words is not None, "注入串口接收数据需要 dt_values")
                base, capacity = check_rx(self.config[p], p)
                payload = bytes.fromhex(row["rx_hex"])
                check(len(payload) <= (capacity - 1) * 2, f"COM{p} 接收数据超出缓冲区")
                last = base + (len(payload) + 1) // 2
                for other, first, end in incoming:
                    check(
                        last < first or base > end,
                        f"COM{p} 和 COM{other} 同扫接收覆盖相同 DT 字，不能假定先后顺序",
                    )
                incoming.append((p, base, last))
                budget[1] -= 1 + (len(payload) + 1) // 2
                check(budget[1] >= 0, "累计传送超过 131072 字")
                words[f"DT{base}"] = len(payload)
                for i in range(0, len(payload), 2):
                    addr = f"DT{base + 1 + i // 2}"
                    # Only the bytes received are overwritten; a partial final
                    # word needs its prior high byte to be known.
                    if i + 1 == len(payload):
                        check(addr in words, f"奇数字节接收需提供 {addr} 原高字节")
                        high = words[addr] & 0xFF00
                    else:
                        high = payload[i + 1] << 8
                    words[addr] = mem.signed(high | payload[i], 16)
                port["rx_done"] = True
                self.events.append(
                    dict(
                        cycle=cycle,
                        port=p,
                        action="receive",
                        payload_hex=payload.hex().upper(),
                        count=len(payload),
                    )
                )
        for p in self.ports:
            relays.update(self._image(p))

    def apply(self, op, power, words, relays, cycle, budget):
        table, number, key = op["operands"]
        p = key[1:]
        port = self.ports[p]
        event = dict(
            port=p, operands=op["operands"], power=power, write=power, destinations=[], simulated=True
        )
        if not power:
            return event
        check(words is not None, "F159 需要 dt_values")
        n = 0 if number == "K0" else words.get(number)
        check(n is not None, f"F159 缺少发送长度 {number}")
        check(n != -32768, "F159 H8000 切换端口用途未模拟")
        check(abs(n) <= 2048, "F159 单次发送上限为 2048 字节")
        config = self.config[p]
        counter = config["rx_start"]
        details = dict(cycle=cycle, port=p, action="clear_rx", count=0)
        budget[1] -= 1 + (abs(n) + 1) // 2 + int(bool(n))
        check(budget[1] >= 0, "累计传送超过 131072 字")
        if n:
            check(port["tx_ready"], f"COM{p} 发送中，需显式给出 tx_complete")
            start = int(table[2:])
            end = start + (abs(n) + 1) // 2
            check(end <= 32764, "F159 发送表超出 FP-XH DT 范围")
            check(not start <= int(counter[2:]) <= end, "F159 发送表与接收计数重叠")
            payload = bytearray()
            for i in range(start + 1, end + 1):
                address = f"DT{i}"
                check(address in words, f"F159 缺少发送数据 {address}")
                payload.extend((words[address] & 65535).to_bytes(2, "little"))
            words[table] = abs(n)
            port["tx_ready"] = False
            event["destinations"].append(table)
            details.update(
                action="send",
                count=abs(n),
                payload_hex=payload[: abs(n)].hex().upper(),
                terminator_requested=n > 0,
            )
        words[counter] = 0
        event["destinations"].append(counter)
        port["rx_done"] = False
        values = self._image(p)
        event["flags"] = {
            k: values[k] for flag, names in FLAGS[p].items() if flag == "rx_done" or n for k in names
        }
        relays.update(values)
        self.events.append(details)
        return event | details

    def result(self):
        if not self.ports:
            return {}
        used = {event["port"] for event in self.events}
        warnings = [
            dict(
                code="simulation_port_mode",
                port="COM" + p,
                configured=self.protocols.get(p),
                assumed="general_purpose",
                reason="按通用通信注入的事件与已保存协议不同或无法核对。模拟结果不证明该口能实际收发。",
            )
            for p in sorted(used)
            if self.protocols.get(p) != "general_purpose"
        ]
        return dict(
            serial_state=self.ports,
            serial_ports=self.config,
            serial_events=self.events,
            serial_warnings=warnings,
        )
