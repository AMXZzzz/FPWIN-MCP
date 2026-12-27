"""Convert verified FP-XH, FP0R and FP0H layouts on a private catalog.

Check each 726/730-byte layout before changing the type words,
system fields, EtherNet/IP object and project header form a single change.
Never load a target project, inherit its POUs or copy a compiled program from it.
"""

import struct
import zlib
from collections import Counter

from . import fp0h, fp0r
from .additions import _text
from .analysis import footprints, hash_json
from .catalog import Catalog
from .configuration import PROFILES, TYPE_FLAGS, XH_TASKS, retention_changes
from .project import Project, check, records, uint

ET = "FP-XH 32k C40ET,C60ET"
T = "FP-XH 32k C30T/P,C40T,C60T/P"
MODELS = (ET, T, *fp0r.MODELS, *fp0h.MODELS)
EMPTY_NETWORK = struct.pack("<II", 0xFFFFFFFF, 336426) + bytes(336426)


# Default target fields transcribed from the public Mixed demo, grouped by
# native ID. These are project field IDs, not CPU register numbers.
def _et_fields():
    yield from (
        (640, "输出过电流", "#0"),
        (499, "以太网配置或初始化错误", "#0"),
        (498, "以太网网络错误", "#0"),
        (633, "PLC保持当前的IP地址和TCP时间设置", "#1"),
        (554, "自动获取IPv4地址", "#1"),
        (556, "IPv4地址", "192.168.1.5"),
        (557, "IPv4子网掩码", "255.255.255.0"),
        (558, "IPv4默认网关", "192.168.1.1"),
        (568, "自动获取DNS服务器IP地址", "#1"),
        (569, "首选DNS服务器IPv4地址", "0.0.0.0"),
        (570, "备用DNS服务器IPv4地址", "0.0.0.0"),
        (542, "上电时同步时间", "#0"),
        (543, "每天一次同步时间", "#0"),
        (544, "时刻", "00:00"),
        (545, "每星期一次同步时间", "#0"),
        (546, "星期", "#0"),
        (547, "时刻", "00:00"),
        (548, "每月一次同步时间", "#0"),
        (549, "日期", "1"),
        (550, "时刻", "00:00"),
        (572, "SNTP服务器IPv4地址或主机名", "0.0.0.0"),
        (573, "时区", "+00:00"),
        (635, "时间设置", "6.0"),
        (636, "重试次数", "3"),
        (637, "重试间隔", "600"),
        (1000, "系统连接1", "#0"),
        (1064, "通信方式", "#0"),
        (1032, "打开方法", "#0"),
        (1096, "源端口号", "32769"),
        (1144, "目标IPv4地址", "0.0.0.0"),
        (1112, "目标端口号", "0"),
        (1160, "空闲超时", "60"),
    )
    for i in range(9):
        yield from (
            (1400 + i, f"用户连接{i + 1}", "#0"),
            (1560 + i, "通信模式", "#0"),
            (3776 + i, "接收缓冲区起始地址", "0"),
            (3992 + i, "接收缓冲区容量", "0"),
            (1528 + i, "通信方式", "#0"),
            (1464 + i, "打开方法", "#0"),
            (1496 + i, "自动打开", "#0"),
            (1592 + i, "源端口号", str(60001 + i)),
            (1688 + i, "目标IPv4地址", "0.0.0.0"),
            (1624 + i, "目标端口号", "0"),
            (1720 + i, "空闲超时", "60"),
        )
    yield from (
        (562, "TCP数据包的生存时间", "6.5"),
        (564, "TCP重发定时器", "2.0"),
        (566, "IP重组超时", "0.3"),
        (567, "TCP接收超时", "0.020"),
        (596, "用户连接数量", "5"),
    )


DEFAULTS = {code: (name, value) for code, name, value in _et_fields()}


def _system(code, name, value):
    return _text(name) + b"\xff" * 4 + _text(value) + struct.pack("<IIIH", code, 0xFFFFFFFE, 0, 0)


def _content(db, key, raw, old=None):
    compressed = zlib.compress(raw)
    db.write(6, struct.pack("<IIiI", key, 0, -4 - len(compressed), len(raw)) + compressed, old)


def _model_header(db, source, target):
    prefix = b"PLC!Type:\0"
    start = db.buf.find(prefix)
    pos = start + len(prefix)
    check(
        db.buf.count(prefix) == 1
        and start >= 30
        and db.buf[start - 30 : start - 20] == b"\xfe\xfe" + struct.pack("<II", 140, 118)
        and db.buf[pos : pos + 96] == source.encode("ascii").ljust(96, b"\0"),
        "工程机型文件头布局不符",
    )
    db.buf[pos : pos + 96] = target.encode("ascii").ljust(96, b"\0")


def _convert(p, target):
    check(p.plc in (ET, T) and target in (ET, T) and p.plc != target, "该机型组合尚无同系列转换规则")
    c = p.config
    check(
        c.profile and not c.problems and c.memory_key is not None and c.type_record,
        "机型配置未识别或存在冲突",
    )
    memory = bytearray(p.content(c.memory_key))
    check(
        (len(memory), p.plc) in PROFILES
        and uint(memory, 22) == {726: 0xFFFFFFFE, 730: 0xFFFFFFFD}[len(memory)]
        and c.model_code in (0xC14, PROFILES[(len(memory), p.plc)])
        and struct.unpack_from("<II", memory, 34) == TYPE_FLAGS[p.plc]
        and any(t == 31 for _, _, t in p.objects.values()) == (p.plc == ET),
        "仅支持已核对的 726、730 字节 FP-XH 机型记录",
    )
    check(
        len(c.rows.keys() - DEFAULTS.keys()) == 148
        and (c.rows.keys() & DEFAULTS.keys()) == (set(DEFAULTS) if p.plc == ET else set()),
        "源工程系统字段不属于已核对的 ET/T 布局",
    )
    db = Catalog(p.binary)
    _model_header(db, p.plc, target)
    struct.pack_into("<II", memory, 34, *TYPE_FLAGS[target])
    if len(memory) == 726 and c.model_code != 0xC14:
        struct.pack_into("<I", memory, 362, PROFILES[(726, target)])
    _content(db, c.memory_key, bytes(memory), p.contents[c.memory_key])
    if target == T:
        network = [k for k, (name, parent, kind) in p.objects.items() if kind == 31]
        check(
            len(network) == 1 and p.objects[network[0]] == ("EtherNet/IP", 0, 31),
            "EtherNet/IP 对象不唯一或名称不同",
        )
        key = network[0]
        check(p.content(key) == EMPTY_NETWORK, "存在自定义 EtherNet/IP 数据，请使用 Pro7 确认迁移")
        check(not any(parent == key for _, parent, _ in p.objects.values()), "EtherNet/IP 含子对象")
        obj = next(r for t, r in records(p.binary) if t == 2 and uint(r.data) == key)
        db.retire(2, obj)
        # Pro7 keeps a zero-length content slot for the retired object ID.
        db.write(6, struct.pack("<III", key, 0, 0), p.contents[key])
        for code in DEFAULTS:
            db.retire(4, p.sysrows[c.rows[code].key])
    else:
        key = db.high(2) + 1
        db.write(
            2, struct.pack("<III", key, 0, 31) + bytes(10) + b"\x02" + _text("EtherNet/IP"), reuse=True
        )
        _content(db, key, EMPTY_NETWORK)
        for code, (name, value) in DEFAULTS.items():
            raw = _system(code, name, value)
            db.write(
                4,
                struct.pack("<IIIBBI", db.high(4) + 1, 0, 61, 0, 2, len(raw)) + zlib.compress(raw),
                reuse=True,
            )
    candidate = type(p)(db.finish())
    updated = candidate.config
    check(
        candidate.plc == target
        and candidate.version == p.version
        and updated.profile
        and not updated.problems
        and candidate.content(updated.memory_key) == memory
        and updated.mirrors == c.mirrors
        and candidate.entries == p.entries
        and candidate.sources == p.sources
        and getattr(p, "charts", {}) == getattr(candidate, "charts", {})
        and candidate.tasks == p.tasks
        and candidate.libraries == p.libraries
        and candidate.address_comments == p.address_comments,
        "迁移后机型、程序、任务、保持区或配套库核对失败",
    )
    check(
        {k: v for k, v in c.rows.items() if k not in DEFAULTS}
        == {k: v for k, v in updated.rows.items() if k not in DEFAULTS},
        "公共系统字段改变",
    )
    check(
        {k: v.raw for k, v in updated.rows.items() if k in DEFAULTS}
        == ({k: _system(k, *v) for k, v in DEFAULTS.items()} if target == ET else {}),
        "目标系统字段核对失败",
    )
    ignore = {key, c.memory_key}
    check(
        p.contents.keys() - ignore == candidate.contents.keys() - ignore
        and all(p.contents[k].data == candidate.contents[k].data for k in p.contents.keys() - ignore),
        "非目标对象发生变化",
    )
    if target == ET:
        check(
            candidate.content(key) == EMPTY_NETWORK and candidate.objects[key] == ("EtherNet/IP", 0, 31),
            "以太网对象复核失败",
        )
    return candidate


def _hardware_objects(p):
    """Find only the controller-specific blocks, never retire a child subtree."""
    by_kind = {}
    for key, (name, parent, kind) in p.objects.items():
        if (parent == 36 and kind not in (100, 73)) or kind in (27, 31):
            empty = p.plc == fp0h.ET and kind in fp0h.OPTIONAL
            check(
                (
                    (empty and (name, parent) == fp0h.OPTIONAL[kind][:2] and key not in p.contents)
                    or (kind in (25, 31) and key in p.contents)
                )
                and kind not in by_kind
                and not any(owner == key for _, owner, _ in p.objects.values()),
                "目标机型不能接收未知、重复或带子对象的硬件配置",
            )
            by_kind[kind] = key
    return by_kind


def _hardware_data(p):
    return {kind: p.content(k) if k in p.contents else None for kind, k in _hardware_objects(p).items()}


def _type_layout(raw, size):
    """Match the short Pro7 record without changing the source file's metadata layout."""
    if size == 730:
        return raw
    check(size == 726 and uint(raw, 378) == 1, "机型记录版本未知")
    return raw[:22] + struct.pack("<I", 0xFFFFFFFE) + raw[26:378] + raw[382:]


def _cross_family(p, target, report):
    """Rebuild the hardware of an identified project without translating CPU-specific fields."""
    from .new_project import blank

    c = p.config
    check(
        c.known_layout
        and not c.problems
        and c.type_record
        and c.memory_key == 37
        and c.connection_key == 54
        and 37 in p.contents
        and len(p.content(37)) in (726, 730)
        and c.model_code == 0xC14
        and p.objects.get(37, ())[1:] == (36, 100)
        and p.objects.get(42, ())[1:] == (p.root, 76)
        and 42 in p.contents,
        "跨系列换型仅适用已核对的 726/730 字节机型与内存结构（0xC14）",
    )
    if target in fp0r.MODELS or target in fp0h.MODELS:
        limit = fp0r.DT_LIMITS.get(target, fp0h.DT_LAST)
        for row, space, _, end in footprints(p):
            if space in ("DT", "unknown") and end - 1 > limit:
                raise ValueError(f"{row['name']} 占用至 DT{end - 1}，超出 {target} 范围 DT0..DT{limit}")
    if target not in fp0r.MODELS:
        tasks = fp0h.TASKS if target in fp0h.MODELS else XH_TASKS
        unsupported = sorted(p.tasks.keys() - tasks)
        check(not unsupported, f"请先调整目标 {target} 不开放的任务槽 " + ", ".join(unsupported))
    src, dst = blank(p.version, p.plc), blank(p.version, target)
    check(c.rows.keys() == src.config.rows.keys(), "源机型系统字段集不同")
    old_hw = _hardware_objects(p)
    check(
        _hardware_data(p) == _hardware_data(src),
        "跨系列换型不移除自定义 PMX 或 EtherNet/IP，请先在 Pro7 人工核对",
    )
    if p.plc == fp0h.ET:
        check(
            all(c.rows[code].raw == src.config.rows[code].raw for code in fp0h.SERVER),
            "请先在 Pro7 人工核对自定义 FTP 和 SD 卡配置",
        )
    check(len(p.content(42)) == len(src.content(42)), "源机型的内存分配记录布局未知")
    binary_type = bytearray(p.content(37))
    src_type = _type_layout(src.content(37), len(binary_type))
    dst_type = _type_layout(dst.content(37), len(binary_type))
    check(
        binary_type[:82] == src_type[:82] and binary_type[366:386] == src_type[366:386],
        "源机型控制字或元数据布局未知",
    )
    # Keep project identity and metadata. Recreate the CPU words, memory partitions,
    # and free space for the target. Do not carry over a previous CPU's executable.
    binary_type[:366] = dst_type[:366]
    db = Catalog(p.binary)
    _model_header(db, p.plc, target)
    _content(db, 37, bytes(binary_type), p.contents[37])
    _content(db, 42, dst.content(42), p.contents[42])
    changed = {37, 42}
    for k, (_, parent, kind) in p.objects.items():
        if kind == 105 and k in p.contents:
            check(
                k in src.contents and src.objects[k][1:] == (parent, kind) and len(src.content(k)) == 4,
                "编译缓存布局未知",
            )
            if p.content(k) != src.content(k):
                _content(db, k, src.content(k), p.contents[k])
                changed.add(k)
    objects = {uint(r.data): r for t, r in records(p.binary) if t == 2}
    for k in old_hw.values():
        db.retire(2, objects[k])
        if k in p.contents:
            db.write(6, struct.pack("<III", k, 0, 0), p.contents[k])
        changed.add(k)
    for k in _hardware_objects(dst).values():
        new_key = db.high(2) + 1
        name, parent, kind = dst.objects[k]
        attr = fp0h.OPTIONAL[kind][2] if kind in fp0h.OPTIONAL else 2
        db.write(2, struct.pack("<III10xB", new_key, parent, kind, attr) + _text(name), reuse=True)
        if k in dst.contents:
            _content(db, new_key, dst.content(k))
    desired = dst.config.rows
    kept = {code for code, row in c.rows.items() if code in desired and row.raw == desired[code].raw}
    for code, row in c.rows.items():
        if code not in kept:
            db.retire(4, p.sysrows[row.key])
    for code, row in desired.items():
        if code not in kept:
            raw = row.raw
            db.write(
                4,
                struct.pack("<IIIBBI", db.high(4) + 1, 0, 61, 0, 2, len(raw)) + zlib.compress(raw),
                reuse=True,
            )
    q = type(p)(db.finish())
    d = q.config
    check(
        q.plc == target
        and q.version == p.version
        and d.known_layout
        and not d.problems
        and q.content(37) == binary_type
        and q.content(42) == dst.content(42)
        and {i: r.raw for i, r in d.rows.items()} == {i: r.raw for i, r in desired.items()}
        and _hardware_data(q) == _hardware_data(dst),
        "目标机型、系统配置或内存复核失败",
    )
    check(
        p.entries == q.entries
        and p.sources == q.sources
        and p.task_details == q.task_details
        and p.address_comments == q.address_comments
        and p.libraries == q.libraries
        and getattr(p, "charts", {}) == getattr(q, "charts", {})
        and q.cached_steps() is None
        and all(k in q.contents and p.content(k) == q.content(k) for k in p.contents.keys() - changed),
        "换型后程序、任务、注释、编译缓存或库复核失败",
    )
    fields = []
    for code in sorted((c.rows.keys() | desired.keys()) - kept):
        old, new = c.rows.get(code), desired.get(code)
        fields.append(
            dict(
                id=code,
                name=(old or new).name,
                before=c.public(f"system:{code}", True)["value"] if old else None,
                after=d.public(f"system:{code}", True)["value"] if new else None,
            )
        )
    report.update(
        target_code=d.model_code,
        sha256=q.sha256,
        retention_impact_counts=dict(Counter(row["change"] for row in retention_changes(p, q))),
        field_action="reset_controller_defaults",
        affected_fields=fields,
        non_default_fields=sorted(i for i, v in c.rows.items() if v.raw != src.config.rows[i].raw),
        preserved_fields=len(kept),
        interrupt_warnings=d.interrupt_warnings(),
        compiled_cache_cleared=sorted(changed - {37, 42} - set(old_hw.values())),
        note="跨系列另存使用目标机型默认硬件和保持区，保留电脑连接、程序与任务。请复核地址、指令及物理 I/O 并全编译。",
    )
    return q


def plan(project, libraries, target_model=""):
    from .sfc_edit import ChartProject

    check(type(project) in (Project, ChartProject), "请选择已支持的 .pro 工程")
    targets = [model for model in MODELS if model != project.plc] if project.plc in MODELS else []
    target = target_model or (targets[0] if project.plc in (ET, T) else "")
    report = dict(
        operation="pro7_model",
        source_sha256=project.sha256,
        libraries=libraries,
        from_plc=project.plc,
        record_bytes=project.config.summary()["type_record_bytes"],
        source_code=project.config.model_code,
        to_plc=target,
        available_targets=targets,
        uses_template=False,
        requires_full_compile=True,
        compiled_by_mcp=False,
        blockers=[],
    )
    candidate = None
    try:
        check(target in targets, "该机型组合尚无免模板转换规则")
        if project.plc not in (ET, T) or target not in (ET, T):
            candidate = _cross_family(project, target, report)
        else:
            candidate = _convert(project, target)
    except ValueError as exc:
        report["blockers"].append(str(exc))
    if candidate and "field_action" not in report:
        config = candidate.config if target == ET else project.config
        fields = config.rows
        report.update(
            target_code=candidate.config.model_code,
            sha256=candidate.sha256,
            field_action="add_defaults" if target == ET else "remove",
            affected_fields=[
                dict(id=k, name=fields[k].name, value=config.public(f"system:{k}", True)["value"])
                for k in DEFAULTS
            ],
            non_default_fields=[k for k, (_, v) in DEFAULTS.items() if fields[k].value != v],
            preserved_fields=len(fields) - len(DEFAULTS),
            network_data="empty",
            note="核对将移除或新增的配置及程序使用的机型专用指令。保留旧编译缓存，必须重新全编译。",
        )
    report["can_save"] = candidate is not None
    return report | dict(plan_sha256=hash_json(report)), candidate
