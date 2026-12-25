"""FP-XH PMX record in Pro7 7.7.4.0, with positioning memory per WUME-FPXHPOSG-02 §11.3."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .analysis import hash_json
from .project import check, digest

CHANNELS = range(6)
TABLES = range(1, 21)
PULSE_FIELDS = (454, 455, 456, 457, 617, 618)
# The native record stores 25 table slots per channel. Pro7 FP-XH exposes 1..20.
AXIS_BASE, AXIS_STRIDE = 80, 60
TABLE_BASE, TABLE_STRIDE = 486, 500
SPEED = (1, 100000)
ACCEL = (1, 10000)
POSITION = (-1073741824, 1073741823)


@dataclass(frozen=True)
class Field:
    word: int
    fmt: str
    name: str
    unit: str = ""
    bounds: tuple[int, int] | None = None

    def describe(self):
        result = dict(
            name=self.name,
            word=self.word,
            words=self.words,
            unit=self.unit,
            writable=self.bounds is not None,
        )
        if self.bounds:
            result.update(minimum=self.bounds[0], maximum=self.bounds[1])
        return result

    @property
    def words(self):
        return struct.calcsize("<" + self.fmt) // 2


AXIS = {
    "control_code": Field(0, "H", "脉冲输出控制代码"),
    "startup_speed": Field(1, "I", "启动速度", "pps", SPEED),
    "home_method": Field(3, "H", "回原方式"),
    "home_direction": Field(4, "H", "回原方向"),
    "home_accel_ms": Field(5, "H", "回原加速时间", "ms", ACCEL),
    "home_decel_ms": Field(6, "H", "回原减速时间", "ms", ACCEL),
    "home_target_speed": Field(7, "I", "回原目标速度", "pps", SPEED),
    "home_creep_speed": Field(9, "I", "回原低速", "pps", SPEED),
    "counter_clear_ms": Field(11, "H", "偏差计数器清除时间", "ms"),
    "home_coordinate": Field(12, "i", "回原后坐标", "pulse", POSITION),
    "jog_accel_ms": Field(14, "H", "点动加速时间", "ms", (0, 10000)),
    "jog_decel_ms": Field(15, "H", "点动减速时间", "ms", (0, 10000)),
    "jog_speed": Field(16, "I", "点动速度", "pps", SPEED),
    "j_point_speed": Field(18, "I", "J 点变速目标速度", "pps", SPEED),
    "emergency_decel_ms": Field(20, "H", "急停减速时间", "ms"),
    "limit_decel_ms": Field(21, "H", "限位停止减速时间", "ms"),
}
TABLE = {
    "position_mode": Field(0, "H", "位置指定方式"),
    "control_pattern": Field(1, "H", "控制模式"),
    "accel_ms": Field(2, "H", "定位加速时间", "ms", ACCEL),
    "decel_ms": Field(3, "H", "定位减速时间", "ms", ACCEL),
    "target_speed": Field(4, "I", "目标速度", "pps", SPEED),
    "movement": Field(6, "i", "移动量或目标位置", "pulse", POSITION),
    "dwell_ms": Field(8, "H", "停留时间", "ms", (0, 32767)),
}


def group_name(channel, table=None):
    check(type(channel) is int and channel in CHANNELS, "PMX 通道须为 0..5")
    if table is None:
        return f"CH{channel}.axis"
    check(type(table) is int and table in TABLES, "PMX 定位表号须为 1..20")
    return f"CH{channel}.table{table}"


class Pmx:
    def __init__(self, key, raw, record):
        check(
            len(raw) == 3486 and struct.unpack_from("<IHH", raw) == (0xFFFFFFFF, 16, 3),
            "未识别的 PMX 文件头或块长度",
        )
        for offset, area, count in ((8, 1, 30), (74, 2, 200), (480, 3, 1500)):
            check(struct.unpack_from("<HI", raw, offset) == (area, count), "PMX 分区标识或字数不符")
        self.key = key
        self.raw = raw
        self.sha256 = digest(raw)
        self.capacity = record.capacity - 34
        self.used = len(record.data) - 16
        self.mask, *self.repeats = struct.unpack_from("<7H", raw, 14)
        self.fields = {}
        self.offsets = {}
        for ch in CHANNELS:
            self._group(ch, None, AXIS_BASE + ch * AXIS_STRIDE, AXIS)
            for n in TABLES:
                self._group(ch, n, TABLE_BASE + ch * TABLE_STRIDE + 20 * (n - 1), TABLE)

    def _group(self, ch, table, base, schema):
        group = group_name(ch, table)
        for field, spec in schema.items():
            offset = base + spec.word * 2
            ident = f"{group}.{field}"
            self.offsets[ident] = (offset, spec)
            self.fields[ident] = struct.unpack_from("<" + spec.fmt, self.raw, offset)[0]

    def restriction(self, ch):
        group_name(ch)
        if self.mask & ~0x033F:
            return "通道设置含未识别位"
        if not self.mask & (1 << ch):
            return "该通道未启用"
        if ch < 4 and self.mask & (1 << (8 + ch // 2)):
            return "插补轴组仅可读取"
        return ""

    def values(self, ch, table=None):
        group = group_name(ch, table)
        return {name: self.fields[f"{group}.{name}"] for name in (AXIS if table is None else TABLE)}

    def axis(self, ch, editable):
        values = self.values(ch)
        code = values["control_code"]
        reason = self.restriction(ch)
        return dict(
            channel=ch,
            enabled=bool(self.mask & (1 << ch)),
            repeat_count=self.repeats[ch],
            restriction=reason,
            editable=editable and not reason,
            settings=values,
            pulse_output="CW/CCW" if code & 1 else "Pulse/Sign",
            home_method={0: "DOG1", 1: "DOG2", 2: "DOG3", 5: "Z", 6: "data_set", 255: "unused"}.get(
                values["home_method"]
            ),
        )

    def table(self, ch, n):
        values = self.values(ch, n)
        return dict(
            table=n,
            word_offset=10 * (n - 1),
            settings=values,
            mode={0: "increment", 1: "absolute"}.get(values["position_mode"]),
            pattern={0: "E", 1: "P", 2: "C", 3: "J"}.get(values["control_pattern"] & 255),
        )

    def info(self):
        return dict(
            block_id=self.key,
            pmx_sha256=self.sha256,
            compressed_bytes=self.used,
            capacity_bytes=self.capacity,
            channel_mask=self.mask,
            channel_note=(
                "文件未启用 PMX 通道。Configurator PMX 首次打开时可能预选 CH0。保存前请核对脉冲输出分配。"
                if not self.mask
                else "通道位仅代表工程初值，请另核对脉冲输出分配和程序内的参数写入。"
            ),
            interpolation_groups=[[i, i + 1] for i in (0, 2) if self.mask & (1 << (8 + i // 2))],
            tables_per_channel=len(TABLES),
        )

    def field(self, ident):
        check(ident in self.fields, "未知 PMX 字段 " + ident)
        group = ident.rsplit(".", 1)[0]
        _, spec = self.offsets[ident]
        return dict(
            scope="pmx", id=ident, group=group, name=spec.name, value=self.fields[ident], unit=spec.unit
        )

    def region(self, ident):
        ch, group, _ = ident.split(".")
        _, spec = self.offsets[ident]
        axis = group == "axis"
        first = spec.word if axis else spec.word + 10 * (int(group[5:]) - 1)
        return ("AXIS_SETTING" if axis else "TABLE_DATA", int(ch[2:]), first, first + spec.words)

    def snapshot(self):
        values = {"channel_mask": self.mask, "repeat_counts": self.repeats, **self.fields}
        return {key: hash_json(value) for key, value in values.items()}

    def validate(self, ident, value):
        self.field(ident)
        restriction = self.restriction(int(ident[2]))
        check(not restriction, restriction)
        _, spec = self.offsets[ident]
        check(spec.bounds is not None, "该 PMX 字段只读 " + ident)
        lo, hi = spec.bounds
        check(
            type(value) is int and lo <= value <= hi, f"{ident} 须为 {lo}..{hi} 的整数，单位 {spec.unit}"
        )

    def patch(self, edits):
        buf = bytearray(self.raw)
        for ident, value in edits.items():
            self.validate(ident, value)
            offset, spec = self.offsets[ident]
            struct.pack_into("<" + spec.fmt, buf, offset, value)
        return bytes(buf)

    def delta(self, other):
        if self.sha256 == other.sha256:
            return []
        rows = []
        for key, x, y in [
            ("channel_mask", self.mask, other.mask),
            ("repeat_counts", self.repeats, other.repeats),
        ]:
            if x != y:
                rows.append(
                    dict(key="pmx:" + key, group="common", name=key, state="changed", before=x, after=y)
                )
        for ident, old in self.fields.items():
            new = other.fields[ident]
            if old != new:
                row = self.field(ident)
                rows.append(
                    dict(
                        key="pmx:" + ident,
                        group=row["group"],
                        name=row["name"],
                        unit=row["unit"],
                        state="changed",
                        before=old,
                        after=new,
                    )
                )
        return rows


def require_pmx(cfg):
    check(cfg.pmx is not None, cfg.pmx_issue or "当前工程无已识别的 PMX 配置")
    return cfg.pmx
