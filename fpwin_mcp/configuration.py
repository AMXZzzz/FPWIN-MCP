"""Native Pro7 settings. System field IDs belong to the project, not the PLC address space."""

from __future__ import annotations

import ipaddress
import re
import struct
import zlib
from collections import Counter
from dataclasses import dataclass
from functools import cached_property

from . import fp0h, fp0r
from .analysis import footprints, hash_json, word_count
from .pmx import Pmx, require_pmx
from .project import CONTENT_PAGE, check, digest, pack_record, string, uint
from .slots import RowSpace

XH_TASKS = frozenset(("Programs", "Timer Interrupt", *(f"Interrupt {i}" for i in range(8))))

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
# Pro7 7.7.4/5 project field IDs, not numbers printed in the register editor.
# COM4's protocol is fixed in the shared COM3/COM4 editor.
PORT_FIELDS = {
    "COM0": dict(station=521, protocol=522, baud_rate=532, data_bits=524, parity=525, stop_bits=528),
    "COM1": fp0r.PORTS["COM1"],
    "COM2": dict(station=350, protocol=351, baud_rate=359, data_bits=354, parity=355, stop_bits=356),
    "COM3": dict(station=603, protocol=604, baud_rate=611, data_bits=606, parity=607, stop_bits=608),
}
FP0H_PORTS = {k: v for k, v in PORT_FIELDS.items() if k != "COM3"}
STATIONS = {fields["station"] for fields in PORT_FIELDS.values()}
PLC_BAUD = (230400, 115200, 57600, 38400, 19200, 9600, 4800, 2400)
PROTOCOLS = ("MEWTOCOL-COM", "general_purpose", "PLC_link", "Modbus RTU")


def _port_enums(ports, rates):
    result = {}
    for port, fields in ports.items():
        modes = PROTOCOLS
        if port == "TOOL":
            modes = PROTOCOLS[:2]
        elif port in ("COM2", "COM3"):
            modes = ("MEWTOCOL-COM", "general_purpose", "Modbus RTU")
        for name, choices in (
            ("protocol", modes),
            ("baud_rate", rates),
            ("data_bits", (8, 7)),
            ("parity", ("none", "odd", "even")),
            ("stop_bits", (1, 2)),
        ):
            result[fields[name]] = {f"#{i}": value for i, value in enumerate(choices)}
    return result


def _serial_rule(enum):
    # General-purpose communication and PLC link need additional buffer/link settings.
    return tuple(k for k, v in enum.items() if v not in ("general_purpose", "PLC_link"))


PORT_ENUMS = _port_enums(PORT_FIELDS, PLC_BAUD)
# FP0R uses the same COM1 ID but stores 115200 as #0 (FP-XH and FP0H use #1).
FP0R_ENUMS = _port_enums(fp0r.PORTS, PLC_BAUD[1:])
SERIAL_ENUM_IDS = PORT_ENUMS.keys() | FP0R_ENUMS.keys()
SERIAL_WRITES = STATIONS | {310} | SERIAL_ENUM_IDS
RECEIVE_BASE = {"COM0": 598, "COM1": 339, "COM2": 360, "COM3": 612}
# Limit offline edits to sizes represented in our fixtures.
RECEIVE_WORDS = 2048
SERIAL = {
    "COM0": {521, 522, 523, 524, 525, 528, 529, 530, 531, 532, 598, 599},
    "COM1": {*range(330, 341), 535},
    "COM2": {*range(350, 352), *range(353, 362), 538},
    "COM3": {*range(603, 614), 616},
}
# One ID per setting in a connection. Do not infer connection numbers from physical row order.
SYSTEM_SOCKET = (1000, 1064, 1032, 1096, 1144, 1112, 1160)
FTP_FIELDS = dict(
    enabled=574, idle_timeout=576, username=577, password=578, encryption=647, allow_unencrypted=648
)
USER_SOCKET = (1400, 1560, 3776, 3992, 1528, 1464, 1496, 1592, 1688, 1624, 1720)
USER_INDEX = range(9)
USER_FIELDS = {base + i: (base, i) for base in USER_SOCKET for i in USER_INDEX}
# ET user connection settings observed in Pro7 exports. Preserve # values as file
# codes. FP_ETHERNET_CONNECTION_SET (t-0000017939) supplies BUFTOP/BUFSIZE limits.
DT_LAST = MIRRORS[107][3]
USER_RULES = {
    1400: ("#0", "#1"),
    1560: ("#0", "#2", "#4"),
    1528: ("#0", "#1"),
    1464: ("#0", "#2"),
    1496: ("#0", "#1"),
    3776: (0, DT_LAST),
    3992: (0, 2048),
}
USER_COUNTS = ("5", "9")
INPUTS = range(8)
COUNTERS = {172 + i for i in INPUTS}
INPUT_SWITCHES = {base + i for base in (210, 240) for i in INPUTS}
ET_CLOCK = {*range(542, 551), 572, 573, 635, 636, 637}
# Literal values in seconds, kept at the precision stored in the IDE.
TCP_PRESETS = {562: ("6.5", "7.0"), 564: ("2.0", "2.5"), 566: ("0.3", "0.4"), 567: ("0.020", "0.030")}
ET_WRITES = fp0h.ADDRESS | ET_CLOCK | {596, *SYSTEM_SOCKET, *USER_FIELDS, *TCP_PRESETS}
IDLE_FIELDS = {1160, *(1720 + i for i in USER_INDEX)}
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
    if code in USER_FIELDS:
        return f"ethernet.user{USER_FIELDS[code][1] + 1}"
    if code in {498, 499, 633, 635, 636, 637, 596} or 542 <= code <= 573:
        return "ethernet"
    if code in MIRRORS or 104 <= code <= 113 or code in (539, 597):
        return "memory"
    if "pc-link" in name.lower():
        return "pc-link"
    if re.search("脉冲|高速计数|中断输入|时间常数|pulse|counter|interrupt", name, re.I):
        return "io"
    return "other"


# Raw Pro7 choices. Never infer a checkbox state from a translated caption.
SWITCH_FIELDS = {113, 126, 139, 542, 543, 545, 548, 554, 568, 633} | COUNTERS
TIME_FIELDS = {544, 547, 550}


def system_rule(code):
    if code in INPUT_SWITCHES:
        return ("#0", "#1")
    if code == 546:
        return tuple(f"#{i}" for i in range(7))
    if code == 573:
        return "utc_offset"
    if code == 635:
        return "sntp_timeout_seconds"
    if code == 636:
        return (0, 3)
    if code == 637:
        return "sntp_retry_seconds"
    if code in IDLE_FIELDS:
        return (0, 65535)
    if code == 596:
        return USER_COUNTS
    if code in USER_FIELDS and USER_FIELDS[code][0] in USER_RULES:
        return USER_RULES[USER_FIELDS[code][0]]
    if code in SWITCH_FIELDS:
        return ("#0", "#1")
    if code in TIME_FIELDS:
        return "hh:mm"
    if code == 572:
        return "sntp_server"
    if code == 549:
        return (1, 28)
    if code in STATIONS:
        return (1, 99)
    if code in IP_FIELDS or code == 1144 or 1688 <= code <= 1696:
        return "ipv4"
    if code == 557:
        return "netmask"
    if code in (1096, 1112) or 1592 <= code <= 1600 or 1624 <= code <= 1632:
        return (0, 65535)
    return None


def validate_value(rule, value):
    check(isinstance(value, str) and 0 < len(value) <= 64, "参数必须为非空字符串，最多 64 个字符")
    if rule == "sntp_server":
        if re.fullmatch(r"[0-9.]+", value):
            validate_value("ipv4", value)
        else:
            check(
                all(
                    re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", part)
                    for part in value.split(".")
                ),
                "请输入服务器 IPv4 地址或主机名",
            )
    elif rule == "hh:mm":
        check(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value), "时间请用 00:00..23:59")
    elif rule == "utc_offset":
        check(re.fullmatch(r"[+-][0-9]{2}:[0-5][0-9]", value), "时区请用 ±HH:MM")
        minutes = int(value[1:3]) * 60 + int(value[-2:])
        check(
            minutes <= (720 if value[0] == "-" else 840) and minutes % 15 == 0,
            "时区支持 -12:00 至 +14:00，按 15 分钟递增",
        )
    elif rule == "sntp_timeout_seconds":
        check(
            re.fullmatch(r"[1-9][0-9]?\.[0-9]", value) and 30 <= int(value.replace(".", "")) <= 300,
            "SNTP 超时请用 3.0 至 30.0 秒，保留一位小数",
        )
    elif rule == "sntp_retry_seconds":
        validate_value((0, 86400), value)
        check(int(value) % 10 == 0, "SNTP 重试间隔必须为 10 秒的倍数")
    elif rule in ("ipv4", "netmask"):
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
        units = {
            "utc_offset": dict(example="+08:00", minimum="-12:00", maximum="+14:00", step_minutes=15),
            "sntp_timeout_seconds": dict(example="6.0", minimum=3, maximum=30, step=0.1),
            "sntp_retry_seconds": dict(example="600", minimum=0, maximum=86400, step=10),
        }
        return {"format": rule, **units.get(rule, {})}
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
        # Pro7 sets bit 3 when a serial enum changes, including framing and baud rate.
        return 8 if self.code in SERIAL_ENUM_IDS and value != self.value else self.flags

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
    if not row and (
        record.parts or len(packed) + prefix > CONTENT_PAGE or (allow_tail and len(packed) > available)
    ):
        from .catalog import Catalog

        db = Catalog(buffer)
        payload = record.data[:8] + struct.pack("<iI", -4 - len(packed), len(raw)) + packed
        db.write(6, payload, record)
        buffer[:] = db.finish()
        return
    if row and allow_tail and len(packed) > available:
        from .catalog import Catalog

        db = Catalog(buffer)
        db.replace_declaration(record, raw)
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
    """Preserve record identities and reuse existing slots when editing a copy."""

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
        self.fp0r = False
        self.fp0h = False
        self.record_sizes = {}
        self._serial_fit = {}
        self._serial_tail_bytes = {}
        self._binary = p.binary
        self._sysrows = sysrows
        self._entries = p.entries
        self.type_record = None
        self.task_order = p.tasks
        parents = {k for k, (_, owner, kind) in p.objects.items() if owner == root and kind == 2}
        for k, (name, owner, kind) in p.objects.items():
            if owner not in parents and not (owner == 0 and kind == 31):
                continue
            if k not in p.contents:
                if p.plc == fp0h.ET and kind == 32 and owner == 36 and not name:
                    continue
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
                    if len(raw) == 726 and self.model_code == 0xC14 and uint(raw, 22) == 0xFFFFFFFE:
                        self.profile = (
                            valid_end
                            and struct.unpack_from("<II", raw, 34) == TYPE_FLAGS.get(p.plc)
                            and any(obj[2] == 31 for obj in p.objects.values()) == bool(uint(raw, 38))
                        )
                    if len(raw) == 730:
                        flags = struct.unpack_from("<II", raw, 34)
                        ethernet = any(obj[2] == 31 for obj in p.objects.values())
                        self.profile = (
                            self.profile
                            and valid_end
                            and flags == TYPE_FLAGS.get(p.plc)
                            and ethernet == bool(flags[1])
                        )
                    self.fp0r = fp0r.matches(raw, p.plc) and not any(
                        t in (25, 31) for _, _, t in p.objects.values()
                    )
                    self.fp0h = fp0h.matches(raw, p.plc, p.objects)
                    if self.known_layout and valid_end:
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
        if self.fp0r and self.rows.keys() != set(fp0r.codes(p.plc)):
            self.fp0r = False
            self.problems.append("FP0R 系统字段与目标机型不一致")
        if self.fp0h and self.rows.keys() != {r[0] for r in fp0h.system(p.plc)}:
            self.fp0h = False
            self.problems.append("FP0H 系统字段与目标机型不一致")
        self.port_fields = fp0r.PORTS if self.fp0r else FP0H_PORTS if self.fp0h else PORT_FIELDS
        self.port_enums = FP0R_ENUMS if self.fp0r else PORT_ENUMS
        self.receive_base = {}
        self.receive_dt_last = fp0r.DT_LIMITS.get(self.plc, DT_LAST)
        if self.fp0r:
            self.receive_base = fp0r.RECEIVE_BASE
        elif self.known_layout and 539 in self.rows and self.rows[539].value == "#1":
            self.receive_base = {
                p: n
                for p, n in RECEIVE_BASE.items()
                if p in self.port_fields and n in self.rows and n + 1 in self.rows
            }
        self.receive_fields = {n + d: n for n in self.receive_base.values() for d in (0, 1)}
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
            if (
                ((self.fp0r and code in (310, 330)) or (self.fp0h and code in (521, 330, 350)))
                and row.flags == 0
                and row.name in ("站号", "Station number")
            ):
                rule = (1, 99)
            if self.fp0h and self.plc == fp0h.ET and code in ET_WRITES and row.flags == 0:
                rule = system_rule(code)
            if code in INPUT_SWITCHES:
                rule = None
                if self.known_layout and not row.flags and row.value in ("#0", "#1"):
                    rule = system_rule(code)
            if code == 546 and row.value not in system_rule(code):
                rule = None
            # Restrict new writes to the presets round-tripped in Pro7. Preserve
            # other stored timeout values for inspection and whole-group import.
            if code in IDLE_FIELDS and rule:
                rule = ("30", "60", "120")
            if (
                code in TCP_PRESETS
                and row.flags == 0
                and row.value in TCP_PRESETS[code]
                and (self.profile or (self.fp0h and self.plc == fp0h.ET))
                and TCP_PRESETS.keys() <= self.rows.keys()
                and 556 in self.rows
            ):
                rule = TCP_PRESETS[code]
            if code in SWITCH_FIELDS and row.value not in ("#0", "#1"):
                rule = None
            if code == 596 and row.value not in USER_COUNTS:
                rule = None
            if code in USER_FIELDS and USER_FIELDS[code][0] in USER_RULES:
                base, index = USER_FIELDS[code]
                if not all(first + index in self.rows for first in USER_SOCKET) or 596 not in self.rows:
                    rule = None
                elif base in (3776, 3992):
                    if 539 not in self.rows or self.rows[539].value != "#1":
                        rule = None
                elif row.value not in USER_RULES[base]:
                    rule = None
            if code in SERIAL_ENUM_IDS:
                enum = self.port_enums.get(code, {})
                rule = None
                if self.known_layout and row.flags in (0, 8) and row.value in enum:
                    rule = _serial_rule(enum)
            if code in SERIAL_WRITES and len(row.raw) > 256:
                rule = None
            if code in self.receive_fields:
                base = self.receive_fields[code]
                pair = [self.rows[base], self.rows[base + 1]]
                if [v.name for v in pair] == ["接收缓冲区起始地址", "接收缓冲区容量"] and all(
                    v.flags == 0 and re.fullmatch(r"0|[1-9][0-9]{0,4}", v.value) for v in pair
                ):
                    rule = (0, self.receive_dt_last if base == code else RECEIVE_WORDS)
            self.add(
                "system",
                str(code),
                "ethernet.ftp"
                if self.plc == fp0h.ET and code in FTP_FIELDS.values()
                else "TOOL"
                if self.fp0r and 310 <= code <= 320
                else group_for(code, row.name),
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
        sensitive = bool(SENSITIVE.search(name)) or (
            self.plc == fp0h.ET and scope == "system" and ident in ("577", "578")
        )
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
            known_layout=self.known_layout,
            pmx=self.pmx.info() if self.pmx else None,
            pmx_issue=self.pmx_issue,
            input_assignments=self.input_assignments() if self.known_layout else [],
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
        if self.known_layout and item["scope"] == "system" and not item["sensitive"]:
            enum = self.port_enums.get(int(item["id"]))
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
            # Match rewrite(): a growable catalog uses level 9 then a tail append.
            # The older fixed layout tries a free slot at the default compression level.
            needed = len(zlib.compress(raw, 9 if self.growable else -1))
            limit = max(capacity, self._serial_tail_bytes.get(code, 0))
            fits = (
                value == row.value
                or needed <= limit
                or (
                    not self.growable
                    and self.space.candidate(row.key, needed + 36, self.space.free) is not None
                )
            )
            if not fits:
                size = len(pack_record(raw, capacity))
                fits = size <= limit or self._fits_tail(row, raw)
                # Only remember the verified payload length. Growing the file
                # can also allocate index pages, which cannot store row bytes.
                if fits and size > limit:
                    self._serial_tail_bytes[code] = size
            self._serial_fit[key] = fits
        return self._serial_fit[key]

    def _fits_tail(self, row, raw):
        if not self.growable:
            return False
        from .catalog import Catalog

        try:
            db = Catalog(self._binary)
            db.replace_declaration(self._sysrows[row.key], raw)
            db.finish()
            return True
        except ValueError:
            return False

    @property
    def known_layout(self):
        return self.profile or self.fp0r or self.fp0h

    @cached_property
    def growable(self):
        from .catalog import Catalog

        if not self.known_layout:
            return False
        try:
            Catalog(self._binary)
        except ValueError:
            return False
        return True

    def serial_ports(self, read_only=False):
        """Decode only the ports and enums belonging to this CPU layout."""
        check(self.known_layout, "未核对的配置请用 get_system_registers 读取原始值")
        ports = {}
        for port, fields in self.port_fields.items():
            detail = {}
            for name, code in fields.items():
                key = f"system:{code}"
                if key not in self.fields:
                    continue
                row = self.public(key, read_only)
                raw = row["value"]
                value = row.get("decoded")
                limits = {}
                if name == "station":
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
                        if row["editable"] and self._fits(code, s)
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
            receive_buffers=self.serial_receive_buffers(read_only),
            problems=self.problems,
            note="PLC 侧离线配置。Modbus RTU 使用 8 数据位。接口取决于 CPU 和通信插件。"
            + ("TOOL 不提供 Modbus RTU。" if self.fp0r else "")
            + ("COM3 对应 COM3/COM4 页面，COM4 通信模式固定。" if self.profile else ""),
        )

    def serial_receive_buffers(self, read_only=False):
        """Only recognized Pro7 field pairs. Capacity alone does not imply active traffic."""
        result = {}
        for port, base in self.receive_base.items():
            entry = result[port] = dict(field_ids=[base, base + 1], status="unknown")
            fields = [self.fields[f"system:{code}"] for code in entry["field_ids"]]
            if any(f["sensitive"] or f["flags"] != 0 or f["group"] != port for f in fields):
                continue
            if not all(re.fullmatch(r"[0-9]{1,5}", f["value"]) for f in fields):
                continue
            entry.update(
                editable=all(
                    self.public(f"system:{code}", read_only)["editable"] for code in entry["field_ids"]
                ),
                maximum_words_for_edit=RECEIVE_WORDS,
            )
            start, words = (int(f["value"]) for f in fields)
            if not words:
                entry.update(status="zero_capacity", words=0)
                continue
            end = start + words
            if end - 1 > self.receive_dt_last:
                entry.update(status="out_of_range")
                continue
            entry.update(
                status="configured",
                start=start,
                last=end - 1,
                words=words,
                matching_globals=[key for lo, hi, key in self._dt_globals if (lo, hi) == (start, end)],
            )
        return result

    def interrupt_warnings(self):
        """Binding a PRG does not enable its hardware trigger."""
        if not self.known_layout:
            return []
        result = []
        for i in INPUTS:
            task = f"Interrupt {i}"
            code = 240 + i
            if self.task_order.get(task) and code in self.rows and self.rows[code].value == "#0":
                result.append(
                    dict(
                        level="warning",
                        code="interrupt_input_disabled",
                        task=task,
                        system_id=code,
                        input=f"X{i}",
                        detail=f"{task} 已绑定程序，但 X{i} 中断输入未启用，请核对系统设置。",
                    )
                )
        return result

    def input_assignments(self):
        """Summarize saved counter, pulse catch, interrupt and filter codes together."""
        rows = []
        for i in INPUTS:
            codes = dict(counter=172 + i, pulse_catch=210 + i, interrupt=240 + i, filter=410 + i)
            if not any(k in self.rows for k in codes.values()):
                continue
            values = {
                name: self.public(f"system:{k}", True)["value"] if k in self.rows else None
                for name, k in codes.items()
            }
            rows.append(
                dict(
                    input=f"X{i}",
                    channel=i,
                    system_ids=codes,
                    raw=values,
                    conflict=sum(
                        values[k] not in (None, "#0") for k in ("counter", "pulse_catch", "interrupt")
                    )
                    > 1,
                    complete=all(v is not None for v in values.values()),
                )
            )
        return rows

    @cached_property
    def _dt_globals(self):
        """Known ranges of explicitly placed application GVLs, in DT words."""
        duts = {
            obj["name"].upper(): obj["variables"]
            for obj in self._entries.values()
            if obj["kind"] == "DUT" and not obj["library"]
        }
        ranges = []
        for obj in self._entries.values():
            if obj["kind"] != "GVL" or obj["library"]:
                continue
            for var in obj["variables"]:
                match = re.fullmatch(r"%M[WD]5\.([0-9]{1,5})", var["address"])
                if not match:
                    continue
                first = int(match[1])
                words = word_count(var["type"], duts)
                # Pro7 uses the first STRING word for its capacity and the next
                # for the received byte count. Only the latter is part of BUFSIZE.
                text = re.fullmatch(r"STRING\s*\[\s*([0-9]{1,5})\s*\]", var["type"], re.I)
                if text and int(text[1]) % 2 == 0:
                    first += 1
                    words = int(text[1]) // 2 + 1
                if words:
                    ranges.append((first, first + words, var["id"]))
        return ranges

    def _ethernet_field_issues(self, codes, updates=None):
        """Check saved fields against the same rules as direct edits, including invalid enums
        that have consequently been exposed as read-only.
        """
        updates = updates or {}
        for code in codes:
            rule = system_rule(code)
            if rule is None or code not in self.rows:
                continue
            row = self.rows[code]
            try:
                validate_value(rule, updates.get(f"system:{code}", row.value))
            except ValueError as exc:
                yield f"字段 {code}（{row.name}）{exc}"

    def _serial_intervals(self, updates):
        for port, base in self.receive_base.items():
            pair = [updates.get(f"system:{n}", self.rows[n].value) for n in (base, base + 1)]
            if all(re.fullmatch(r"[0-9]{1,5}", v) for v in pair):
                first, words = map(int, pair)
                if words:
                    yield port, first, first + words

    def _user_connections(self, updates=None):
        """Use the final stored values so a batch can move two buffers atomically."""
        updates = updates or {}

        def effective(code):
            key = f"system:{code}"
            if key not in self.fields or self.fields[key]["sensitive"]:
                return ""
            return updates.get(key, self.rows[code].value)

        count = effective(596)
        entries = {}
        buffers = []
        for i in USER_INDEX:
            if not all(base + i in self.rows for base in USER_SOCKET):
                continue
            enabled, mode, start, size, _, opening, _, source, dest, port, _ = (
                effective(base + i) for base in USER_SOCKET
            )
            group = f"user{i + 1}"
            warnings = list(self._ethernet_field_issues((base + i for base in USER_SOCKET), updates))
            entry = entries[group] = dict(
                within_configured_count=(i < int(count) if count in USER_COUNTS else None),
                buffer=None,
                matching_globals=[],
                warnings=warnings,
                advisories=[],
            )
            if enabled == "#1":
                if entry["within_configured_count"] is False:
                    warnings.append(f"{group} 超出用户连接数量 {count}")
                if opening == "#2" and (dest in ("", "0.0.0.0") or port in ("", "0")):
                    warnings.append(f"{group} 打开方法 #2 需设置目标 IPv4 和目标端口")
                if opening == "#0" and source in ("", "0"):
                    warnings.append(f"{group} 打开方法 #0 需设置源端口")
            if not all(re.fullmatch(r"[0-9]{1,5}", x) for x in (start, size)):
                continue
            first, words = int(start), int(size)
            if words > 2048 or first > DT_LAST or first + words > DT_LAST + 1:
                warnings.append(f"{group} 接收缓冲区超出 DT 或 2048 字上限")
            elif words:
                end = first + words
                entry["buffer"] = dict(start=first, last=end - 1, words=words)
                if enabled != "#1" or mode != "#2":
                    continue
                for port, lo, hi in self._serial_intervals(updates):
                    if lo < end and first < hi:
                        warnings.append(f"{group} 和 {port} 接收缓冲区重叠")
                entry["matching_globals"] = [
                    key for lo, hi, key in self._dt_globals if (lo, hi) == (first, end)
                ]
                if not entry["matching_globals"]:
                    entry["advisories"].append(
                        f"{group} 接收缓冲区 DT{first} 起 {words} 字，未识别到匹配的 GVL 固定地址声明。"
                        "请核对 Pro7 编译选项中的 DT 保留范围，避免与编译器分配区重叠。"
                    )
                for peer, lo, hi in buffers:
                    if lo < end and first < hi:
                        message = f"{peer} 和 {group} 接收缓冲区重叠"
                        warnings.append(message)
                        entries[peer]["warnings"].append(message)
                buffers.append((group, first, end))
        return entries

    def system_coverage(self, read_only=False):
        """Count actual project fields. Do not expose values or infer absent model registers."""
        groups = {}
        for key, f in self.fields.items():
            if f["scope"] != "system":
                continue
            row = groups.setdefault(f["group"], dict(total=0, editable=0, protected=0, no_write_rule=0))
            row["total"] += 1
            row["editable"] += int(self.public(key, read_only)["editable"])
            row["protected"] += int(f["sensitive"])
            row["no_write_rule"] += int(not f["sensitive"] and not f["rule"])
        return groups

    def ethernet(self, group="network", read_only=False):
        check((self.profile or self.fp0h) and 556 in self.rows, "未检测到已核对的 PLC 以太网配置")
        if group == "all":
            rows = [
                self.public(k, read_only)
                for k, v in self.fields.items()
                if v["scope"] == "system" and v["group"].startswith("ethernet")
            ]
            return dict(
                group=group,
                config_sha256=self.sha256,
                plc=self.plc,
                total=len(rows),
                editable=sum(x["editable"] for x in rows),
                settings={x["id"]: x for x in rows},
                read_only_ids=[x["id"] for x in rows if not x["editable"]],
                problems=list(self.problems),
            )
        fields = {
            "address": 556,
            "netmask": 557,
            "gateway": 558,
            "auto_address": 554,
            "auto_dns": 568,
            "primary_dns": 569,
            "secondary_dns": 570,
            "keep_settings": 633,
            "sntp_server": 572,
            "sync_at_start": 542,
            "sync_daily": 543,
            "daily_time": 544,
            "sync_weekly": 545,
            "weekly_day": 546,
            "weekly_time": 547,
            "sync_monthly": 548,
            "monthly_day": 549,
            "monthly_time": 550,
            "time_zone": 573,
            "user_connection_count": 596,
            "tcp_packet_lifetime": 562,
            "tcp_retry_timer": 564,
            "ip_reassembly_timeout": 566,
            "tcp_receive_timeout": 567,
            "time_setting": 635,
            "sync_retries": 636,
            "sync_retry_interval": 637,
        }
        if group == "ftp":
            check(self.plc == fp0h.ET, "FTP 组仅支持 FP0H ET")
            fields = FTP_FIELDS
        elif group == "system1":
            fields = dict(
                zip(
                    (
                        "enabled",
                        "transport",
                        "open_method",
                        "source_port",
                        "destination",
                        "destination_port",
                        "idle_timeout",
                    ),
                    SYSTEM_SOCKET,
                    strict=True,
                )
            )
        elif m := re.fullmatch(r"user([1-9])", group):
            fields = dict(
                zip(
                    (
                        "enabled",
                        "mode",
                        "buffer_start",
                        "buffer_capacity",
                        "transport",
                        "open_method",
                        "auto_open",
                        "source_port",
                        "destination",
                        "destination_port",
                        "idle_timeout",
                    ),
                    (code + int(m[1]) - 1 for code in USER_SOCKET),
                    strict=True,
                )
            )
        else:
            check(group == "network", "group 可选 network、system1、user1..user9 或 FP0H ET 的 ftp")
        values = {
            name: self.public(f"system:{code}", read_only)
            for name, code in fields.items()
            if code in self.rows
        }
        check(values, "所选连接组不存在")
        warnings = []
        advisories = []
        details = {}
        if group in ("network", "system1"):
            warnings.extend(self._ethernet_field_issues(SYSTEM_SOCKET))
        if group not in ("system1", "ftp"):
            connections = self._user_connections()
            if group == "network":
                warnings.extend(self._ethernet_field_issues(fields.values()))
                if any(
                    code in self.rows and self.rows[code].value == "#1" for code in (542, 543, 545, 548)
                ) and (572 not in self.rows or self.rows[572].value in ("", "0.0.0.0")):
                    warnings.append("启用时间同步时请同时指定 SNTP 服务器（system:572）")
                details["user_connections"] = connections
                advisories.extend(msg for row in connections.values() for msg in row["advisories"])
                warnings.extend(
                    dict.fromkeys(w for entry in connections.values() for w in entry["warnings"])
                )
            elif group in connections:
                details.update(connections[group])
                warnings = details.pop("warnings")
                advisories = details.pop("advisories")
        if group == "network" and all(k in values for k in ("address", "netmask", "gateway")):
            try:
                subnet = ipaddress.IPv4Network(
                    (values["address"]["value"], values["netmask"]["value"]), strict=False
                )
                gateway = ipaddress.IPv4Address(values["gateway"]["value"])
                if int(gateway) and gateway not in subnet:
                    warnings.append("默认网关不在静态地址的子网内")
            except ValueError:
                warnings.append("无法核对静态地址或掩码")
        return dict(
            plc=self.plc,
            config_sha256=self.sha256,
            group=group,
            settings=values,
            warnings=warnings,
            advisories=advisories,
            compiler_reservation_checked=False,
            **details,
            note="PLC 工程存储值。自动获取、保持设置和连接启用状态可能影响实际生效值。# 枚举按 Pro7 原值显示。",
        )

    def ethernet_changes(self, groups):
        """Resolve names before checking the final state of all connections as a unit."""
        check(isinstance(groups, dict), "ethernet 应为分组参数对象")
        changes = {}
        for group, values in groups.items():
            check(
                isinstance(group, str) and group != "all" and isinstance(values, dict) and values,
                "每组需要名称和待修改的参数",
            )
            fields = self.ethernet(group)["settings"]
            check(values.keys() <= fields.keys(), "未知的以太网字段，请先读取该组")
            for key, value in values.items():
                ident = "system:" + fields[key]["id"]
                self.validate(ident, value)
                changes[ident] = value
        return changes

    def serial_changes(self, port, *, buffer_start=None, buffer_words=None, **changes):
        fields = self.port_fields.get(port)
        check(
            self.known_layout and fields and fields["station"] in self.rows, "请使用当前机型已核对的串口"
        )
        check(changes.keys() <= fields.keys(), "未知串口字段")
        result = {}
        if buffer_start is not None or buffer_words is not None:
            check(port in self.receive_base, "接收缓冲区写入仅支持已核对的布局")
            check(
                type(buffer_start) is int and type(buffer_words) is int,
                "需同时指定 buffer_start 和 buffer_words 整数",
            )
            base = self.receive_base[port]
            for code, value in ((base, buffer_start), (base + 1, buffer_words)):
                self.validate(f"system:{code}", str(value))
                result[str(code)] = str(value)
        for name, value in changes.items():
            if value is None:
                continue
            code = fields[name]
            if name in ("station", "baud_rate", "data_bits", "stop_bits"):
                check(type(value) is int, f"{name} 应为整数")
            if name == "station":
                raw = str(value)
            else:
                raw = next((k for k, v in self.port_enums[code].items() if v == value), None)
                check(raw is not None, f"{port} 不支持该 {name}，请查 get_plc_serial_ports")
            self.validate(f"system:{code}", raw)
            result[str(code)] = raw
        check(result, "请至少指定一项串口参数")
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
        for key, value in updates.items():
            self.validate(key, value)

        def effective(code):
            return updates.get(f"system:{code}", self.rows[code].value if code in self.rows else "")

        moved = {
            port
            for port, base in self.receive_base.items()
            if f"system:{base}" in updates or f"system:{base + 1}" in updates
        }
        if moved:
            occupied = []
            for port, base in self.receive_base.items():
                pair = [effective(base), effective(base + 1)]
                check(all(re.fullmatch(r"[0-9]{1,5}", v) for v in pair), f"{port} 接收区原值无法核对")
            for port, first, end in self._serial_intervals(updates):
                check(end <= self.receive_dt_last + 1, f"{port} 接收区超出 DT 范围")
                for peer, lo, hi in occupied:
                    check(first >= hi or end <= lo, f"{port} 与 {peer} 接收区重叠")
                occupied.append((port, first, end))
            for i in USER_INDEX:
                if effective(1400 + i) == "#1" and effective(1560 + i) == "#2":
                    pair = effective(3776 + i), effective(3992 + i)
                    check(
                        all(re.fullmatch(r"[0-9]{1,5}", v) for v in pair), f"user{i + 1} 接收区无法核对"
                    )
                    first, words = map(int, pair)
                    for port, lo, hi in occupied:
                        if port in moved and words:
                            check(
                                first >= hi or first + words <= lo,
                                f"user{i + 1} 和 {port} 接收缓冲区重叠",
                            )

        # Validate the final pair here so raw system edits and named edits act alike.
        for port, fields in self.port_fields.items():
            mode, bits = fields["protocol"], fields["data_bits"]
            if bits in self.rows and (f"system:{mode}" in updates or f"system:{bits}" in updates):
                if self.port_enums[mode].get(effective(mode)) == "Modbus RTU":
                    check(effective(bits) == "#0", f"{port} Modbus RTU 需要 8 数据位")

        for i in INPUTS:
            counter, pulse, interrupt = 172 + i, 210 + i, 240 + i
            if not any(updates.get(f"system:{k}") == "#1" for k in (counter, pulse, interrupt)):
                continue
            # A compact CPU may map one counter to several inputs. Do not guess
            # that Xn is available solely from the state of counter n.
            if self.fp0h or self.fp0r:
                counters = COUNTERS.intersection(self.rows)
                check(
                    counters and all(effective(k) == "#0" for k in counters),
                    f"X{i} 请先在 Pro7 核对高速计数器的输入分配",
                )
                codes = (pulse, interrupt)
            else:
                codes = (counter, pulse, interrupt)
            check(
                sum(effective(k) != "#0" for k in codes) == 1,
                f"X{i} 高速计数、脉冲捕捉与中断输入冲突或缺少分配信息",
            )
        affected = {
            f"user{i + 1}" for code, (_, i) in USER_FIELDS.items() if f"system:{code}" in updates
        }
        if affected or "system:596" in updates:
            for name, entry in self._user_connections(updates).items():
                if name in affected or "system:596" in updates:
                    check(not entry["warnings"], "，".join(entry["warnings"]))
        time_ids = {542, 543, 545, 548}
        if updates.keys() & {f"system:{k}" for k in time_ids | {572}}:
            if any(effective(code) == "#1" for code in time_ids):
                check(
                    effective(572) not in ("", "0.0.0.0"),
                    "启用时间同步时请同时指定 SNTP 服务器（system:572）",
                )
        host_edits = []
        pmx_edits = {}
        mirror = None
        storage = None
        for key, value in sorted(updates.items()):
            if key.startswith("pmx:"):
                pmx_edits[key[4:]] = value
                continue
            item = self.fields[key]
            ident = item["id"]
            if item["scope"] == "system":
                code = int(ident)
                row = self.rows[code]
                if code in SERIAL_WRITES and storage is None and not self.growable:
                    storage = (self.space, self.space.free.copy())
                rewrite(
                    buffer,
                    p.sysrows[row.key],
                    row.patch(value),
                    key,
                    row=True,
                    storage=storage if code in SERIAL_WRITES else None,
                    allow_tail=self.growable,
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
                rewrite(buffer, p.contents[task], raw, key, allow_tail=self.growable)
        if pmx_edits:
            rewrite(
                buffer,
                p.contents[self.pmx.key],
                self.pmx.patch(pmx_edits),
                "PMX",
                allow_tail=self.growable,
            )
        if host_edits:
            text = self.text
            for start, end, value in sorted(host_edits, reverse=True):
                text = text[:start] + value + text[end:]
            rewrite(
                buffer,
                p.contents[self.connection_key],
                text.encode("utf-16le"),
                "Pro7 连接参数",
                allow_tail=self.growable,
            )
        if mirror is not None:
            rewrite(
                buffer,
                p.contents[self.memory_key],
                bytes(mirror),
                "PLC 保持区",
                allow_tail=self.growable,
            )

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
        if moved and self.growable:
            from .catalog import Catalog

            before, after = Catalog(self._binary), Catalog(other._binary)
            expected_rows = {self.fields[k]["row_id"] for k in updates if k.startswith("system:")}
            check(
                moved <= expected_rows
                and before.high(4) == after.high(4)
                and before.rows[5].keys() == after.rows[5].keys()
                and len(self._binary) <= len(other._binary),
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
            # Identical COM1 rate bytes can mean different speeds across CPU families.
            if key != "system:338" or a.public(key).get("decoded") == b.public(key).get("decoded"):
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
