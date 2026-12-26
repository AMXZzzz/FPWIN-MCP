"""FP-XH PMX record in Pro7 7.7.4.0, with positioning memory per WUME-FPXHPOSG-02 §11.3."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .analysis import hash_json
from .project import check, digest

CHANNELS = range(6)
TABLES = range(1, 21)
PULSE_FIELDS = (454, 455, 456, 457, 617, 618)
# FP-XH WUMC-FPXHPOS-02 §11.3.2. CH4 and CH5 require a six-axis CPU.
PAIRS = {"0+1": (0x100, 0x03), "2+3": (0x200, 0x0C), "4+5": (0x400, 0x30)}
CHANNEL_MASK = 0x073F
# The native record stores 25 table slots per channel. Pro7 FP-XH exposes 1..20.
AXIS_BASE, AXIS_STRIDE = 80, 60
TABLE_BASE, TABLE_STRIDE = 486, 500
SPEED = (1, 100000)
ACCEL = (1, 10000)
POSITION = (-1073741824, 1073741823)
INTERPOLATION_POSITION = (-8388608, 8388607)


@dataclass(frozen=True)
class Field:
    word: int
    fmt: str
    name: str
    unit: str = ""
    bounds: tuple[int, int] | None = None
    choices: tuple[int, ...] = ()
    bit: int | None = None
    labels: tuple[str, ...] = ()
    common: bool = False

    def describe(self):
        result = dict(
            name=self.name,
            word=self.word,
            words=self.words,
            unit=self.unit,
            writable=self.bounds is not None,
        )
        if self.choices:
            result["choices"] = list(self.choices)
        if self.bit is not None:
            result.update(bit=self.bit, value_map={str(i): s for i, s in enumerate(self.labels)})
        if self.common:
            result.update(
                area="COMMON_DATA",
                word_stride_per_channel=1,
                note="0、1 不重复，2..254 有限重复，255 无限重复。",
            )
        if self.bounds:
            result.update(minimum=self.bounds[0], maximum=self.bounds[1])
        return result

    @property
    def words(self):
        return struct.calcsize("<" + self.fmt) // 2


AXIS = {
    "control_code": Field(0, "H", "脉冲输出控制代码"),
    "pulse_output_mode": Field(
        0, "H", "脉冲输出方式", bounds=(0, 1), bit=0, labels=("Pulse/Sign", "CW/CCW")
    ),
    "positive_rotation": Field(0, "H", "正向旋转方向", bounds=(0, 1), bit=1, labels=("CW", "CCW")),
    "home_nc": Field(0, "H", "原点输入逻辑", bounds=(0, 1), bit=2, labels=("NO", "NC")),
    "near_home_nc": Field(0, "H", "近原点输入逻辑", bounds=(0, 1), bit=3, labels=("NO", "NC")),
    "limit_plus_nc": Field(0, "H", "正限位输入逻辑", bounds=(0, 1), bit=4, labels=("NO", "NC")),
    "limit_minus_nc": Field(0, "H", "负限位输入逻辑", bounds=(0, 1), bit=5, labels=("NO", "NC")),
    "repeat_count": Field(1, "H", "位置控制重复次数", bounds=(0, 255), common=True),
    "startup_speed": Field(1, "I", "启动速度", "pps", SPEED),
    "home_method": Field(3, "H", "回原方式", bounds=(0, 255), choices=(0, 1, 2, 5, 6, 255)),
    "home_direction": Field(4, "H", "回原方向", bounds=(0, 1)),
    "home_accel_ms": Field(5, "H", "回原加速时间", "ms", ACCEL),
    "home_decel_ms": Field(6, "H", "回原减速时间", "ms", ACCEL),
    "home_target_speed": Field(7, "I", "回原目标速度", "pps", SPEED),
    "home_creep_speed": Field(9, "I", "回原低速", "pps", SPEED),
    "counter_clear_ms": Field(11, "H", "偏差计数器清除时间", "ms", (0, 100)),
    "home_coordinate": Field(12, "i", "回原后坐标", "pulse", POSITION),
    "jog_accel_ms": Field(14, "H", "点动加速时间", "ms", (0, 10000)),
    "jog_decel_ms": Field(15, "H", "点动减速时间", "ms", (0, 10000)),
    "jog_speed": Field(16, "I", "点动速度", "pps", SPEED),
    "j_point_speed": Field(18, "I", "J 点变速目标速度", "pps", SPEED),
    "emergency_decel_ms": Field(20, "H", "急停减速时间", "ms", (0, 10000)),
    "limit_decel_ms": Field(21, "H", "限位停止减速时间", "ms", (0, 10000)),
}
TABLE = {
    "position_mode": Field(0, "H", "位置指定方式", bounds=(0, 1)),
    "control_pattern": Field(1, "H", "控制模式", bounds=(0, 3)),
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
            offset = 14 + (spec.word + ch) * 2 if spec.common else base + spec.word * 2
            ident = f"{group}.{field}"
            self.offsets[ident] = (offset, spec)
            value = struct.unpack_from("<" + spec.fmt, self.raw, offset)[0]
            self.fields[ident] = (value >> spec.bit) & 1 if spec.bit is not None else value

    def restriction(self, ch):
        group_name(ch)
        if self.mask & ~CHANNEL_MASK:
            return "通道设置含未识别位"
        if not self.mask & (1 << ch):
            return "该通道未启用"
        if self.mask & (1 << (8 + ch // 2)):
            return "插补轴组仅可读取"
        return ""

    def validate_allocation(self, rows):
        """The saved channel bits and all six system assignments must describe one PMX mode."""
        check(
            622 in rows and rows[622].value == "#1" and rows[622].flags in (0, 8),
            "PMX 输出模式字段 622 须为 #1",
        )
        check(not self.mask & ~CHANNEL_MASK, "PMX 含未识别的通道位")
        for ch, code in enumerate(PULSE_FIELDS):
            expected = "#1" if self.mask & (1 << ch) else "#0"
            check(
                code in rows and rows[code].value == expected and rows[code].flags in (0, 8),
                f"CH{ch} 脉冲分配字段 {code} 与 PMX 不一致或含专用模式",
            )
        for flag, axes in PAIRS.values():
            check(not self.mask & flag or self.mask & axes == axes, "PMX 插补轴组不完整")

    def validate_interpolation(self, axes):
        """§11.3.4–5. Existing single-axis coordinates can exceed interpolation limits."""
        lo, hi = INTERPOLATION_POSITION
        for ch in CHANNELS:
            if not axes & (1 << ch):
                continue
            suffixes = ["axis.home_coordinate", *(f"table{i}.movement" for i in TABLES)]
            for suffix in suffixes:
                ident = f"CH{ch}.{suffix}"
                check(lo <= self.fields[ident] <= hi, f"{ident} 超出插补坐标范围 {lo}..{hi}")
            # §4.2.3 and §11.3.5. Only the lower channel sets the pattern for a pair.
            if ch % 2 == 0:
                for table in TABLES:
                    ident = f"CH{ch}.table{table}.control_pattern"
                    pattern = self.fields[ident]
                    check(
                        pattern >> 8 in (0, 1) and pattern & 255 in (0, 1, 2),
                        f"{ident} 插补仅支持 E、P、C 和两种已知速度方式",
                    )

    def values(self, ch, table=None):
        group = group_name(ch, table)
        return {name: self.fields[f"{group}.{name}"] for name in (AXIS if table is None else TABLE)}

    def axis(self, ch, editable):
        values = self.values(ch)
        reason = self.restriction(ch)
        return dict(
            channel=ch,
            enabled=bool(self.mask & (1 << ch)),
            repeat_count=self.repeats[ch],
            repeat_mode=(
                "off" if self.repeats[ch] < 2 else "finite" if self.repeats[ch] < 255 else "infinite"
            ),
            restriction=reason,
            editable=editable and not reason,
            settings=values,
            pulse_output=AXIS["pulse_output_mode"].labels[values["pulse_output_mode"]],
            positive_rotation=AXIS["positive_rotation"].labels[values["positive_rotation"]],
            inputs={
                name: AXIS[name + "_nc"].labels[values[name + "_nc"]]
                for name in ("home", "near_home", "limit_plus", "limit_minus")
            },
            home_direction={0: "negative", 1: "positive"}.get(values["home_direction"]),
            home_method={0: "DOG1", 1: "DOG2", 2: "DOG3", 5: "Z", 6: "data_set", 255: "unused"}.get(
                values["home_method"]
            ),
        )

    def table(self, ch, n):
        values = self.values(ch, n)
        paired = self.mask & (1 << (8 + ch // 2))
        master = ch - ch % 2 if paired else ch
        pattern = self.fields[f"{group_name(master, n)}.control_pattern"]
        return dict(
            table=n,
            word_offset=10 * (n - 1),
            settings=values,
            mode={0: "increment", 1: "absolute"}.get(values["position_mode"]),
            pattern={0: "E", 1: "P", 2: "C", 3: "J"}.get(values["control_pattern"] & 255),
            pattern_channel=master,
            effective_pattern={0: "E", 1: "P", 2: "C", 3: "J"}.get(pattern & 255),
            interpolation_speed_mode=(
                {0: "composite", 1: "long_axis"}.get(pattern >> 8) if paired else None
            ),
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
            interpolation_groups=[[i, i + 1] for i in (0, 2, 4) if self.mask & (1 << (8 + i // 2))],
            requires_six_axes=bool(self.mask & 0x430),
            infinite_repeat_channels=[
                i for i in CHANNELS if self.mask & (1 << i) and self.repeats[i] >= 255
            ],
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
        if spec.common:
            first = spec.word + int(ch[2:])
            return ("COMMON_DATA", None, first, first + spec.words)
        axis = group == "axis"
        first = spec.word if axis else spec.word + 10 * (int(group[5:]) - 1)
        return ("AXIS_SETTING" if axis else "TABLE_DATA", int(ch[2:]), first, first + spec.words)

    def snapshot(self):
        # Existing v2 manifests already cover the control word and the six repeat words.
        values = {"channel_mask": self.mask, "repeat_counts": self.repeats}
        for ident, value in self.fields.items():
            _, spec = self.offsets[ident]
            if spec.bit is None and not spec.common:
                values[ident] = value
        return {key: hash_json(value) for key, value in values.items()}

    def validate(self, ident, value):
        self.field(ident)
        restriction = self.restriction(int(ident[2]))
        check(not restriction, restriction)
        _, spec = self.offsets[ident]
        check(spec.bounds is not None, "该 PMX 字段只读 " + ident)
        lo, hi = spec.bounds
        if spec.choices:
            check(
                self.fields[ident] in spec.choices and value in spec.choices,
                f"{ident} 只允许 {spec.choices}",
            )
        if ident.endswith((".position_mode", ".control_pattern", ".home_direction")):
            check(lo <= self.fields[ident] <= hi, "当前字段包含未支持的模式或插补位")
        check(
            type(value) is int and lo <= value <= hi, f"{ident} 须为 {lo}..{hi} 的整数，单位 {spec.unit}"
        )

    def patch(self, edits):
        buf = bytearray(self.raw)
        for ident, value in edits.items():
            self.validate(ident, value)
            offset, spec = self.offsets[ident]
            if spec.bit is not None:
                old = struct.unpack_from("<H", buf, offset)[0]
                value = (old & ~(1 << spec.bit)) | (value << spec.bit)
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
            if old != new and not self.offsets[ident][1].common:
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


def channels_plan(p, libraries, changes, interpolation=None, *, creating=False):
    """Synchronize PMX's axis mask and the PLC pulse allocation in a single new copy."""
    from .additions import _Builder
    from .project import Project

    check(type(p) is Project, "请选择常规 Pro7 工程")
    c = p.config
    pmx = require_pmx(c)
    check(not c.problems and c.profile, "仅支持已核对的 PMX 输出模式")
    pmx.validate_allocation(c.rows)
    if interpolation is None:
        interpolation = {}
    check(
        isinstance(interpolation, dict)
        and interpolation.keys() <= PAIRS.keys()
        and all(type(v) is bool for v in interpolation.values()),
        "插补组仅可指定 0+1、2+3、4+5 布尔值",
    )
    check(
        isinstance(changes, dict)
        and (changes or interpolation or creating)
        and changes.keys() <= {str(i) for i in CHANNELS}
        and all(type(v) is bool for v in changes.values()),
        "changes 需为通道 0..5 到布尔值的映射",
    )
    b = _Builder(p)
    mask = pmx.mask
    edited = []
    for ch, code in enumerate(PULSE_FIELDS):
        enabled = bool(mask & (1 << ch))
        if changes.get(str(ch), enabled) == enabled:
            continue
        row = c.rows[code]
        value = "#0" if enabled else "#1"
        mask ^= 1 << ch
        b.db.replace_declaration(p.sysrows[row.key], row.patch(value))
        edited.append(dict(channel=ch, system_id=code, before=enabled, after=not enabled))
    pairs = []
    for name, (flag, axes) in PAIRS.items():
        old = bool(pmx.mask & flag)
        new = interpolation.get(name, old)
        check(not new or mask & axes == axes, "启用插补时需同时启用组内两轴，停用通道前请解除插补")
        if old != new:
            if new:
                pmx.validate_interpolation(axes)
            mask ^= flag
            pairs.append(dict(pair=name, before=old, after=new))
    if creating and not (edited or pairs):
        return None, p
    check(edited or pairs, "无通道变更")
    raw = bytearray(pmx.raw)
    struct.pack_into("<H", raw, 14, mask)
    b._content(pmx.key, bytes(raw))
    q = Project(b.db.finish())
    other = q.config
    check(
        require_pmx(other).raw == raw
        and c.rows.keys() == other.rows.keys()
        and not other.problems
        and p.sources == q.sources
        and p.entries == q.entries
        and p.task_details == q.task_details
        and p.libraries == q.libraries
        and p.address_comments == q.address_comments
        and c.plc == other.plc
        and {k: v for k, v in c.blocks.items() if k != str(pmx.key)}
        == {k: v for k, v in other.blocks.items() if k != str(pmx.key)},
        "通道或项目配置回读异常",
    )
    expected = {x["system_id"]: "#1" if x["after"] else "#0" for x in edited}
    for code, row in c.rows.items():
        check(
            other.rows[code].raw == (row.patch(expected[code]) if code in expected else row.raw),
            "通道的系统分配回读不一致",
        )
    report = dict(
        operation="pro7_pmx_channels",
        source_sha256=p.sha256,
        sha256=q.sha256,
        libraries=libraries,
        changes=edited,
        interpolation=pairs,
        before_mask=pmx.mask,
        after_mask=mask,
        requires_six_axes=bool(mask & 0x30),
        requires_full_compile=True,
        compiled_by_mcp=False,
        note="同时修改脉冲输出分配和 PMX 通道位。保留轴参数和定位表，须核对实际端子和程序中的运行时写入。",
    )
    return report | dict(plan_sha256=hash_json(report)), q
