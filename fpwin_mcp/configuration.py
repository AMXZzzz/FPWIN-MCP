"""Native Pro7 settings. System field IDs belong to the project, not the PLC address space."""

from __future__ import annotations

import ipaddress
import re
import struct
import zlib
from collections import Counter
from dataclasses import dataclass
from functools import cached_property

from .analysis import footprints, hash_json
from .pmx import Pmx, require_pmx
from .project import check, digest, pack_record, string, uint
from .slots import RowSpace

# Key on the stored layout as well as the model. A 7.7.4 compatibility copy can
# still contain the 730-byte record created by 7.7.5.
PROFILES = {
    (726, "FP-XH 32k C30T/P,C40T,C60T/P"): 0x836,
    (726, "FP-XH 32k C40ET,C60ET"): 0x834,
    (730, "FP-XH 32k C40ET,C60ET"): 0xC14,
    (730, "FP-XH 32k C30T/P,C40T,C60T/P"): 0xC14,
}
# On these Pro7 7.7.5 projects a type change preserved the DWORD at 362.
# Check the separate pair of capability words and the Ethernet section as well.
TYPE_FLAGS = {
    "FP-XH 32k C40ET,C60ET": (0, 2),
    "FP-XH 32k C30T/P,C40T,C60T/P": (0x800000, 0),
}
MIRRORS = {106: ("WR", 82, 597, 511), 107: ("DT", 118, 539, 32764)}
# Pro7 7.7.4.0 FP-XH project field IDs, not numbers printed in the register editor.
# COM4's protocol is fixed in the shared COM3/COM4 editor.
PORT_FIELDS = {
    "COM0": {"station": 521, "protocol": 522, "baud_rate": 532},
    "COM1": {"station": 330, "protocol": 331, "baud_rate": 338},
    "COM2": {"station": 350, "protocol": 351, "baud_rate": 359},
    "COM3": {"station": 603, "protocol": 604, "baud_rate": 611},
}
STATIONS = {fields["station"] for fields in PORT_FIELDS.values()}
PLC_BAUD = (230400, 115200, 57600, 38400, 19200, 9600, 4800, 2400)
PROTOCOLS = ("MEWTOCOL-COM", "general_purpose", "PLC_link", "Modbus RTU")
PORT_ENUMS = {}
for _port, _fields in PORT_FIELDS.items():
    _modes = (
        PROTOCOLS if _port in {"COM0", "COM1"} else ("MEWTOCOL-COM", "general_purpose", "Modbus RTU")
    )
    PORT_ENUMS[_fields["protocol"]] = {f"#{i}": v for i, v in enumerate(_modes)}
    PORT_ENUMS[_fields["baud_rate"]] = {f"#{i}": v for i, v in enumerate(PLC_BAUD)}
SERIAL_WRITES = STATIONS | PORT_ENUMS.keys()
SERIAL = {
    "COM0": {521, 522, 523, 524, 525, 528, 529, 530, 531, 532, 598, 599},
    "COM1": {*range(330, 341), 535},
    "COM2": {*range(350, 352), *range(353, 362), 538},
    "COM3": {*range(603, 614), 616},
}
# One ID per setting in a connection. Do not infer connection numbers from physical row order.
SYSTEM_SOCKET = (1000, 1064, 1032, 1096, 1144, 1112, 1160)
USER_SOCKET = (1400, 1560, 3776, 3992, 1528, 1464, 1496, 1592, 1688, 1624, 1720)
IP_FIELDS = {556, 558, 569, 570}
SENSITIVE = re.compile(r"password|passwd|secret|token|private.?key|credential|密码|口令|密钥", re.I)
HOST_BAUD = ("1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200")
HOST_RULES = {
    "SerialComPortNumber": (1, 256),
    "SerialBaudRate": HOST_BAUD,
    "SerialDataLength": ("7", "8"),
    "SerialParity": ("0", "1", "2"),
    "SerialStopBit": ("1", "2"),
    "SerialAutoBaudRate": ("0", "1"),
    "SerialAutoDataLength": ("0", "1"),
    "SerialAutoParity": ("0", "1"),
    "EthernetSourceIPAddress": "ipv4",
    "EthernetDestinationIPAddress": "ipv4",
    "EthernetSourceAutoIPAddress": ("0", "1"),
    "EthernetSourcePortNo": (0, 65535),
    "EthernetDestinationPortNo": (1, 65535),
    "EthernetSourceStationNo": (1, 64),
    "EthernetDestinationStationNo": (1, 64),
}
HOST_SECTIONS = {
    "COMMUNICATION_AND_NETWORK_PARAMETERS": "connection",
    "COMMUNICATION_PARAMETERS_SERIAL": "serial",
    "COMMUNICATION_PARAMETERS_ETHERNET": "ethernet",
    "COMMUNICATION_PARAMETERS_USB_VIA_GTPANEL": "usb",
    "NETWORK_PARAMETERS": "network",
}
BLOCK = "COMMUNICATION_AND_NETWORK_PARAMETERS"


def group_for(code, name):
    for port, fields in SERIAL.items():
        if code in fields:
            return port
    if code == 621:
        return "serial"
    if code in SYSTEM_SOCKET:
        return "ethernet.system1"
    for base in USER_SOCKET:
        if 0 <= code - base < 9:
            return f"ethernet.user{code - base + 1}"
    if code in {498, 499, 633, 635, 636, 637, 596} or 542 <= code <= 573:
        return "ethernet"
    if code in MIRRORS or 104 <= code <= 113 or code in (539, 597):
        return "memory"
    if "pc-link" in name.lower():
        return "pc-link"
    if re.search("脉冲|高速计数|中断输入|时间常数|pulse|counter|interrupt", name, re.I):
        return "io"
    return "other"


def system_rule(code):
    if code in STATIONS:
        return (1, 99)
    if code in IP_FIELDS or code == 1144 or 1688 <= code <= 1696:
        return "ipv4"
    if code == 557:
        return "netmask"
    if code in (1096, 1112) or 1592 <= code <= 1600 or 1624 <= code <= 1632:
        return (0, 65535)
    if code in PORT_ENUMS:
        # General-purpose communication and PLC link need additional buffer/link settings.
        return tuple(k for k, v in PORT_ENUMS[code].items() if v not in ("general_purpose", "PLC_link"))
    return None


def validate_value(rule, value):
    check(isinstance(value, str) and 0 < len(value) <= 64, "参数必须为非空字符串，最多 64 个字符")
    if rule in ("ipv4", "netmask"):
        try:
            ip = ipaddress.IPv4Address(value)
        except ValueError as e:
            raise ValueError("请输入完整的 IPv4 地址") from e
        if rule == "netmask":
            inv = 0xFFFFFFFF ^ int(ip)
            check(not (inv & (inv + 1)), "子网掩码必须连续")
    elif isinstance(rule, tuple) and isinstance(rule[0], int):
        lo, hi = rule
        check(
            re.fullmatch(r"0|[1-9][0-9]*", value) and lo <= int(value) <= hi,
            f"请输入 {lo}..{hi} 的十进制整数",
        )
    else:
        check(rule and value in rule, "值不在已支持选项中")


def rule_info(rule):
    if rule is None:
        return None
    if isinstance(rule, str):
        return {"format": rule}
    if isinstance(rule[0], int):
        return {"minimum": rule[0], "maximum": rule[1]}
    return {"choices": list(rule)}


@dataclass(frozen=True)
class Row:
    key: int
    name: str
    value: str
    code: int
    flags: int
    raw: bytes
    start: int
    end: int

    @classmethod
    def read(cls, key, record):
        raw = record.unpack(18)
        name, i = string(raw)
        value, j = string(raw, i + 4)
        check(
            uint(record.data, 4) == 0
            and record.data[12:14] == b"\0\2"
            and name
            and uint(raw, i) == 0xFFFFFFFF
            and len(raw) == j + 14
            and uint(raw, j + 4) == 0xFFFFFFFE
            and raw[-2:] == b"\0\0",
            "未知系统记录布局",
        )
        return cls(key, name, value, uint(raw, j), uint(raw, j + 8), raw, i + 4, j)

    def flags_for(self, value):
        # Pro7 set bit 3 on every observed baud-rate and protocol edit, even back to the default.
        return 8 if self.code in PORT_ENUMS and value != self.value else self.flags

    def patch(self, value):
        encoded = value.encode("utf-16le")
        return (
            self.raw[: self.start]
            + struct.pack("<I", len(encoded) // 2)
            + encoded
            + self.raw[self.end : -6]
            + struct.pack("<I", self.flags_for(value))
            + self.raw[-2:]
        )


def connection_fields(raw):
    text = raw.decode("utf-16le")
    stack = []
    found = {}
    pos = 0
    for line in text.splitlines(keepends=True):
        body = line.strip()
        if body.startswith("BEGIN_OBJECT "):
            obj = body.split(" ", 1)[1]
            check(
                obj in HOST_SECTIONS
                and (obj == BLOCK and pos == 0 or obj != BLOCK and stack == [BLOCK]),
                "未识别的连接参数分组",
            )
            stack.append(obj)
        elif body.startswith("END_OBJECT "):
            check(stack and stack.pop() == body.split(" ", 1)[1], "连接参数分组不匹配")
        elif body:
            name, sep, value = body.partition("=")
            check(
                stack and sep and name not in found and re.fullmatch(r"[A-Za-z0-9_]+", name),
                "连接参数重复或格式异常",
            )
            start = pos + line.index("=") + 1
            found[name] = (HOST_SECTIONS[stack[-1]], value, start, start + len(value))
        pos += len(line)
    check(not stack and found and "CommunicationType" in found, "连接参数不完整")
    return text, found


def rewrite(buffer, record, raw, label, *, row=False, storage=None, allow_tail=False):
    prefix = 18 if row else 16
    available = record.capacity - 18 - prefix
    if storage is not None:
        packed = zlib.compress(raw)
        if len(packed) > available:
            space, free = storage
            moved = space.move(buffer, uint(record.data), len(packed) + 36, free)
            if moved is not None:
                record = moved
                available = record.capacity - 36
            else:
                packed = pack_record(raw, available)
    else:
        packed = pack_record(raw, available)
    if row and allow_tail and len(packed) > available:
        from .catalog import Catalog

        db = Catalog(buffer)
        db.move_system(record, raw, packed)
        buffer[:] = db.finish()
        return
    check(
        len(packed) <= available,
        f"{label} 压缩后需 {len(packed)} 字节，记录仅容纳 {available} 字节，请在 Pro7 内修改",
    )
    pos = record.offset
    struct.pack_into("<I", buffer, pos + 6, prefix + len(packed))
    if not row:
        struct.pack_into("<i", buffer, pos + 26, -4 - len(packed))
    struct.pack_into("<I", buffer, pos + 18 + prefix - 4, len(raw))
    start = pos + 18 + prefix
    buffer[start : start + len(packed)] = packed


class Configuration:
    """Preserve record identities and file length when editing a project copy."""

    def __init__(self, p, root, sysrows):
        self.plc = p.plc
        self.fields = {}
        self.rows = {}
        self.problems = []
        self.blocks = {}
        self.memory_key = None
        self.connection_key = None
        self.host = {}
        self.mirrors = {}
        self.model_code = None
        self.profile = False
        self.record_sizes = {}
        self._serial_fit = {}
        self._binary = p.binary
        self._sysrows = sysrows
        self.type_record = None
        self.task_order = p.tasks
        parents = {k for k, (_, owner, kind) in p.objects.items() if owner == root and kind == 2}
        for k, (name, owner, kind) in p.objects.items():
            if owner not in parents and not (owner == 0 and kind == 31):
                continue
            if k not in p.contents:
                self.problems.append(f"PLC 子记录 #{k} 缺少内容")
                continue
            raw = p.content(k)
            self.blocks[str(k)] = dict(kind=kind, name=name, size=len(raw), sha256=digest(raw))
            try:
                if kind == 73:
                    check(self.connection_key is None, "存在多个连接参数块")
                    self.text, self.host = connection_fields(raw)
                    self.connection_key = k
                elif kind == 100:
                    check(self.memory_key is None, "存在多个 PLC 类型块")
                    check(
                        len(raw) >= 366
                        and raw[:22] == "EM_PLCTYPE:".encode("utf-16le")
                        and raw[46:54] == "SIZE".encode("utf-16le")
                        and uint(raw, 54) == 300,
                        "PLC 类型记录布局未知",
                    )
                    self.memory_key = k
                    self.model_code = uint(raw, 362)
                    self.profile = PROFILES.get((len(raw), p.plc)) == self.model_code
                    valid_end = raw[-10:-8] == b";\x00" and raw[-4:] == bytes(4)
                    if len(raw) == 730:
                        flags = struct.unpack_from("<II", raw, 34)
                        ethernet = any(obj[2] == 31 for obj in p.objects.values())
                        self.profile = (
                            self.profile
                            and valid_end
                            and flags == TYPE_FLAGS.get(p.plc)
                            and ethernet == bool(flags[1])
                        )
                    if self.profile and valid_end:
                        self.type_record = dict(
                            key=str(k),
                            time_word=uint(raw, len(raw) - 8),
                            other_bytes_sha256=digest(raw[:-8] + raw[-4:]),
                        )
                    self.mirrors = {
                        code: uint(raw, offset) for code, (_, offset, _, _) in MIRRORS.items()
                    }
            except ValueError as exc:
                self.problems.append(f"#{k} {exc}")
        for key, rec in sysrows.items():
            try:
                row = Row.read(key, rec)
                check(row.code not in self.rows, f"重复的配置字段 ID {row.code}")
                self.rows[row.code] = row
            except ValueError as exc:
                self.problems.append(f"系统记录 #{key} {exc}")
        for code, row in sorted(self.rows.items()):
            record = sysrows[row.key]
            self.record_sizes[f"system:{code}"] = (len(record.data) - 18, record.capacity - 36)
            rule = system_rule(code)
            if code in MIRRORS:
                area, offset, size_key, maximum = MIRRORS[code]
                if str(self.mirrors.get(code)) != row.value:
                    self.problems.append(f"{area} 保持起点与 PLC 类型块不一致")
                elif self.profile and size_key in self.rows and self.rows[size_key].value == "#1":
                    rule = (0, maximum)
            if not self.profile or row.flags not in (0, 8):
                rule = None
            if code in PORT_ENUMS and row.value not in PORT_ENUMS[code]:
                rule = None
            if code in SERIAL_WRITES and len(row.raw) > 256:
                rule = None
            self.add(
                "system",
                str(code),
                group_for(code, row.name),
                row.name,
                row.value,
                rule,
                row_id=row.key,
                flags=row.flags,
            )
        for name, (group, value, _, _) in self.host.items():
            record = p.contents[self.connection_key]
            self.record_sizes[f"connection:{name}"] = (len(record.data) - 16, record.capacity - 34)
            self.add(
                "connection", name, group, name, value, HOST_RULES.get(name) if self.profile else None
            )
        for name, programs in p.tasks.items():
            self.add("task", name, "programs", name, programs, None)
        self.pmx = self.pmx_issue = None
        candidates = [
            int(k)
            for k, block in self.blocks.items()
            if block["kind"] == 25 and "pmx" in block["name"].casefold()
        ]
        if candidates:
            try:
                check(self.profile and len(candidates) == 1, "不支持的 PMX 机型或存在多个 PMX 块")
                key = candidates[0]
                self.pmx = Pmx(key, p.content(key), p.contents[key])
            except ValueError as exc:
                self.pmx_issue = str(exc)
        # The block hash already covers every PMX byte. Preserve existing manifest digests.
        self.stamp = self.snapshot()
        self.sha256 = hash_json(self.stamp)

    def add(self, scope, ident, group, name, value, rule, **extra):
        key = f"{scope}:{ident}"
        sensitive = bool(SENSITIVE.search(name))
        self.fields[key] = dict(
            key=key,
            scope=scope,
            id=ident,
            name=name,
            group=group,
            value=value,
            sensitive=sensitive,
            rule=None if sensitive else rule_info(rule),
            **extra,
        )

    def snapshot(self):
        return dict(
            plc=self.plc,
            model_code=self.model_code,
            blocks=self.blocks,
            fields={
                key: hash_json([item["name"], item["value"], item.get("flags")])
                for key, item in self.fields.items()
            },
            problems=self.problems,
        )

    def summary(self):
        return dict(
            plc=self.plc,
            model_code=self.model_code,
            type_record_bytes=self.blocks.get(str(self.memory_key), {}).get("size"),
            known_layout=self.profile,
            pmx=self.pmx.info() if self.pmx else None,
            pmx_issue=self.pmx_issue,
            config_sha256=self.sha256,
            system_fields=len(self.rows),
            connection_fields=len(self.host),
            memory_start={MIRRORS[k][0]: v for k, v in self.mirrors.items()},
            blocks=self.blocks,
            problems=self.problems,
            tasks=self.task_order,
            direct_model_change=False,
        )

    def field(self, key):
        if key.startswith("pmx:"):
            return require_pmx(self).field(key[4:])
        return self.fields[key]

    def public(self, key, read_only=False):
        item = self.fields[key]
        budget = {}
        if self.profile and item["scope"] == "system" and not item["sensitive"]:
            enum = PORT_ENUMS.get(int(item["id"]))
            if enum:
                budget.update(decoded=enum.get(item["value"]), value_map=enum.copy())
        if key in self.record_sizes:
            used, capacity = self.record_sizes[key]
            budget.update(
                compressed_bytes=used,
                capacity_bytes=capacity,
                shared_record=item["scope"] == "connection",
            )
        can_write = bool(item["rule"]) or (
            item["scope"] == "task" and self.profile and len(item["value"]) > 1
        )
        return item | dict(
            value=None if item["sensitive"] else item["value"],
            editable=can_write and not self.problems and not read_only,
            **budget,
        )

    @cached_property
    def space(self):
        return RowSpace(self._binary, self._sysrows)

    def _fits(self, code, value):
        key = (code, value)
        if key not in self._serial_fit:
            _, capacity = self.record_sizes[f"system:{code}"]
            row = self.rows[code]
            raw = row.patch(value)
            needed = len(zlib.compress(raw))
            self._serial_fit[key] = (
                value == row.value
                or needed <= capacity
                or self.space.candidate(row.key, needed + 36, self.space.free) is not None
                or len(pack_record(raw, capacity)) <= capacity
                or self._fits_tail(row, raw)
            )
        return self._serial_fit[key]

    def _fits_tail(self, row, raw):
        if self.model_code != 0xC14:
            return False
        from .catalog import Catalog

        try:
            db = Catalog(self._binary)
            db.move_system(self._sysrows[row.key], raw, zlib.compress(raw))
            db.finish()
            return True
        except ValueError:
            return False

    def serial_ports(self, read_only=False):
        """Decode device-side values only for measured FP-XH layouts."""
        check(self.profile, "仅已核对的 FP-XH 配置支持串口解释，请用 get_system_registers 读取原始值")
        ports = {}
        for port, fields in PORT_FIELDS.items():
            detail = {}
            for name, code in fields.items():
                key = f"system:{code}"
                if key not in self.fields:
                    continue
                row = self.public(key, read_only)
                raw = row["value"]
                value = row.get("decoded")
                limits = {}
                if code in STATIONS:
                    if raw and re.fullmatch(r"[1-9][0-9]?", raw):
                        value = int(raw)
                    ranges = []
                    if row["editable"]:
                        for n in range(1, 100):
                            if not self._fits(code, str(n)):
                                continue
                            if ranges and ranges[-1][1] == n - 1:
                                ranges[-1][1] = n
                            else:
                                ranges.append([n, n])
                    limits = dict(minimum=1, maximum=99, writable_ranges=ranges)
                else:
                    limits["choices"] = [
                        row["value_map"][s]
                        for s in (row["rule"] or {}).get("choices", [])
                        if self._fits(code, s)
                    ]
                detail[name] = dict(
                    id=code,
                    raw=raw,
                    value=value,
                    editable=row["editable"],
                    capacity_bytes=row["capacity_bytes"],
                    **limits,
                )
            if detail:
                ports[port] = detail
        return dict(
            plc=self.plc,
            config_sha256=self.sha256,
            ports=ports,
            problems=self.problems,
            note="PLC 侧离线配置。COM3 对应 COM3/COM4 页面，COM4 通信模式固定。实际生效取决于 CPU 和通信插件。",
        )

    def serial_changes(self, port, *, station=None, baud_rate=None, protocol=None):
        fields = PORT_FIELDS.get(port)
        check(self.profile and fields, "仅支持已核对的 FP-XH COM0..COM3")
        result = {}
        for name, value in (("station", station), ("baud_rate", baud_rate), ("protocol", protocol)):
            if value is None:
                continue
            code = fields[name]
            if code in STATIONS:
                check(type(value) is int, "站号应为整数")
                raw = str(value)
            else:
                raw = next((k for k, v in PORT_ENUMS[code].items() if v == value), None)
                check(raw is not None, f"{port} 不支持该 {name}，请查 get_plc_serial_ports")
            self.validate(f"system:{code}", raw)
            result[str(code)] = raw
        check(result, "请指定 station、baud_rate、protocol 中至少一项")
        return result

    def validate(self, key, value):
        if key.startswith("pmx:"):
            check(not self.problems, "PLC 配置存在问题，PMX 只读")
            return require_pmx(self).validate(key[4:], value)
        check(key in self.fields, "未找到配置字段 " + key)
        item = self.public(key)
        check(item["editable"], "该配置字段只读或布局不受支持 " + key)
        if item["scope"] == "task":
            check(
                isinstance(value, list)
                and all(isinstance(x, str) for x in value)
                and Counter(value) == Counter(item["value"])
                and len(set(value)) == len(value),
                "任务必须包含全部现有程序且每项恰好一次",
            )
        else:
            r = item["rule"]
            if "format" in r:
                rule = r["format"]
            elif "choices" in r:
                rule = tuple(r["choices"])
            else:
                rule = (r["minimum"], r["maximum"])
            validate_value(rule, value)

    def write(self, p, buffer, updates):
        host_edits = []
        pmx_edits = {}
        mirror = None
        storage = None
        for key, value in sorted(updates.items()):
            self.validate(key, value)
            if key.startswith("pmx:"):
                pmx_edits[key[4:]] = value
                continue
            item = self.fields[key]
            ident = item["id"]
            if item["scope"] == "system":
                code = int(ident)
                row = self.rows[code]
                if code in SERIAL_WRITES and storage is None:
                    storage = (self.space, self.space.free.copy())
                rewrite(
                    buffer,
                    p.sysrows[row.key],
                    row.patch(value),
                    key,
                    row=True,
                    storage=storage if code in SERIAL_WRITES else None,
                    allow_tail=self.model_code == 0xC14,
                )
                if code in MIRRORS:
                    if mirror is None:
                        mirror = bytearray(p.content(self.memory_key))
                    struct.pack_into("<I", mirror, MIRRORS[code][1], int(value))
            elif item["scope"] == "connection":
                _, _, start, end = self.host[ident]
                host_edits.append((start, end, value))
            else:
                task, slots = p.task_slots[ident]
                check(len(slots) == len(value) and {s[2] for s in slots} == set(value), "任务记录不唯一")
                refs = {program: row for pos, row, program in slots}
                raw = bytearray(p.content(task))
                for (pos, _, _), program in zip(slots, value, strict=True):
                    struct.pack_into("<I", raw, pos, refs[program])
                rewrite(buffer, p.contents[task], raw, key)
        if pmx_edits:
            rewrite(buffer, p.contents[self.pmx.key], self.pmx.patch(pmx_edits), "PMX")
        if host_edits:
            text = self.text
            for start, end, value in sorted(host_edits, reverse=True):
                text = text[:start] + value + text[end:]
            rewrite(buffer, p.contents[self.connection_key], text.encode("utf-16le"), "Pro7 连接参数")
        if mirror is not None:
            rewrite(buffer, p.contents[self.memory_key], bytes(mirror), "PLC 保持区")

    def verify(self, other, updates):
        check(
            self.plc == other.plc
            and self.model_code == other.model_code
            and self._sysrows.keys() == other._sysrows.keys()
            and self.fields.keys() == other.fields.keys()
            and self.problems == other.problems,
            "PLC 配置结构回读不一致",
        )
        allowed = set()
        pmx_edits = {k[4:]: v for k, v in updates.items() if k.startswith("pmx:")}
        if pmx_edits:
            expected = require_pmx(self).patch(pmx_edits)
            actual = require_pmx(other)
            check(actual.key == self.pmx.key and actual.raw == expected, "PMX 配置或预留区回读不一致")
            allowed.add(str(self.pmx.key))
        mirrors = self.mirrors.copy()
        for key, item in self.fields.items():
            expected = item
            if key in updates:
                expected = item | dict(value=updates[key])
                if item["scope"] == "system":
                    expected["flags"] = self.rows[int(item["id"])].flags_for(updates[key])
                if item["scope"] == "connection":
                    allowed.add(str(self.connection_key))
                if item["scope"] == "system" and int(item["id"]) in MIRRORS:
                    allowed.add(str(self.memory_key))
                    mirrors[int(item["id"])] = int(updates[key])
            check(expected == other.fields[key], f"{key} 配置回读不一致")
        moved = {k for k in self._sysrows if self._sysrows[k].offset != other._sysrows[k].offset}
        if moved and self.model_code == 0xC14 and uint(other._binary, 8) > uint(self._binary, 8):
            from .catalog import Catalog

            before, after = Catalog(self._binary), Catalog(other._binary)
            expected_rows = {self.fields[k]["row_id"] for k in updates if k.startswith("system:")}
            check(
                moved <= expected_rows
                and before.high(4) == after.high(4)
                and before.rows[5].keys() == after.rows[5].keys()
                and len(self._binary) == len(other._binary),
                "系统记录扩容后索引无效",
            )
        elif moved:
            check(self.space.free and other.space.free, "系统记录迁移后索引无效")

            def slots(cfg):
                return sorted(
                    cfg.space.free + [(4, r.capacity, r.offset) for r in cfg._sysrows.values()]
                )

            check(slots(self) == slots(other), "系统记录迁移更改了存储边界")
        check(
            mirrors == other.mirrors
            and self.blocks.keys() == other.blocks.keys()
            and all(v == other.blocks[k] for k, v in self.blocks.items() if k not in allowed),
            "PLC 关联记录回读不一致",
        )


def require_config(p):
    check(p.format == "pro", "当前格式没有原生 PLC 配置，请打开 .pro")
    return p.config


def only_type_time_changed(before, after):
    """Supplement the strict comparison. Do not discard the type record's raw hash."""
    return bool(
        before
        and after
        and before["key"] == after["key"]
        and before["time_word"] != after["time_word"]
        and before["other_bytes_sha256"] == after["other_bytes_sha256"]
    )


def config_delta(a, b):
    keys = sorted(a.stamp["fields"].keys() | b.stamp["fields"].keys())
    changes = []
    for key in keys:
        x = a.fields.get(key)
        y = b.fields.get(key)
        if a.stamp["fields"].get(key) == b.stamp["fields"].get(key):
            continue
        visible = not ((x and x["sensitive"]) or (y and y["sensitive"]))
        changes.append(
            dict(
                key=key,
                group=(x or y)["group"],
                name=(x or y)["name"],
                state="added" if x is None else "removed" if y is None else "changed",
                before=x["value"] if x and visible else None,
                after=y["value"] if y and visible else None,
                before_flags=x.get("flags") if x else None,
                after_flags=y.get("flags") if y else None,
                before_decoded=a.public(key).get("decoded") if x and visible else None,
                after_decoded=b.public(key).get("decoded") if y and visible else None,
            )
        )
    if a.pmx and b.pmx:
        changes.extend(a.pmx.delta(b.pmx))
    return changes


def changed_keys(a, b):
    return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))


def retention_changes(p, other):
    """Report fixed declarations touched by a boundary movement, including both words of a DINT."""
    before = require_config(p)
    after = require_config(other)
    ranges = {}
    for code, (space, *_) in MIRRORS.items():
        x, y = before.mirrors.get(code), after.mirrors.get(code)
        if x is not None and y is not None and x != y:
            ranges[space] = (min(x, y), max(x, y), x > y)
    result = []
    if ranges:
        for row, space, start, end in footprints(p):
            if row["address"].startswith("%MX0."):
                space = "WR"
                start = int(row["address"].split(".")[1])
                end = start + 1
            elif space == "unknown":
                space = "DT"
                row = row | dict(incomplete_span=True)
            if space in ranges:
                lo, hi, gained = ranges[space]
                if lo < end and start < hi:
                    result.append(
                        row | dict(area=space, change="becomes_hold" if gained else "becomes_non_hold")
                    )
    return result
