"""Copy coherent, explicitly selected offline FP-XH settings from another saved project."""

import struct

from .analysis import hash_json
from .catalog import Catalog
from .configuration import SERIAL, TYPE_FLAGS
from .model_change import DEFAULTS, ET, _content, _convert
from .pmx import PAIRS, PULSE_FIELDS, require_pmx
from .project import Project, check, digest, uint

# Keep paired inputs and output modes together. No guessed mapping from enum to physical I/O.
GROUPS = {
    "inputs": {*range(172, 180), *range(210, 218), *range(240, 248), *range(410, 442)},
    "motion": {622, *PULSE_FIELDS},
    "serial": set().union(*SERIAL.values(), {621, 631}, range(152, 167)),
    "ethernet": set(DEFAULTS),
    "operation": {113, 121, 123, 126, 139, 144, 145, 147, 401, 630},
}


def _network(p):
    keys = [i for i, (_, _, kind) in p.objects.items() if kind == 31]
    check(
        len(keys) == 1
        and p.objects[keys[0]] == ("EtherNet/IP", 0, 31)
        and not any(owner == keys[0] for _, owner, _ in p.objects.values()),
        "EtherNet/IP 目录含未知对象",
    )
    raw = p.content(keys[0])
    check(
        len(raw) == 336434 and uint(raw) == 0xFFFFFFFF and uint(raw, 4) == len(raw) - 8,
        "未知 EtherNet/IP 对象布局",
    )
    return keys[0], raw


def _layout(p):
    check(
        type(p) is Project and p.config.profile and not p.config.problems and p.config.type_record,
        "目标与来源均须为无配置冲突的常规 FP-XH 工程",
    )
    raw = p.content(p.config.memory_key)
    check(
        struct.unpack_from("<II", raw, 34) == TYPE_FLAGS[p.plc]
        and uint(raw, 22) == {726: 0xFFFFFFFE, 730: 0xFFFFFFFD}[len(raw)],
        "机型或布局不一致",
    )
    return (len(raw), p.version)


def plan(target, libraries, source, groups, change_model=False):
    check(_layout(target) == _layout(source), "工程版本或机型记录长度不同，请先在同版本 Pro7 中另存")
    check(
        isinstance(groups, list)
        and groups
        and all(isinstance(g, str) and g in GROUPS for g in groups)
        and len(set(groups)) == len(groups),
        "groups 需为不同的 inputs、motion、serial、ethernet、operation",
    )
    check(
        type(change_model) is bool and (target.plc != source.plc) == change_model,
        "仅在同时切换到来源机型时明确指定 change_model=true",
    )
    before = target
    if change_model:
        target = _convert(before, source.plc)
    check("ethernet" not in groups or target.plc == ET, "T 组没有以太网配置")
    a, b = target.config, source.config
    if "inputs" in groups:
        for entry in b.input_assignments():
            check(not entry["conflict"], f"来源 {entry['input']} 高速计数与捕捉或中断冲突")
    check(a.rows.keys() == b.rows.keys(), "系统寄存器集合不同")
    selected = set.union(*(GROUPS[g] for g in groups))
    check(selected <= a.rows.keys(), "配置组缺少字段")
    db = Catalog(target.binary)
    changes = []
    expected = {}
    for code, row in sorted(a.rows.items()):
        raw = row.raw
        if code in selected:
            other = b.rows[code]
            check(
                row.name == other.name and row.flags in (0, 8) and other.flags in (0, 8),
                f"字段 {code} 名称或标志不匹配",
            )
            if row.raw != other.raw:
                db.replace_declaration(target.sysrows[row.key], other.raw)
                changes.append(
                    dict(
                        id=code,
                        name=row.name,
                        before=row.value,
                        after=other.value,
                        flags=[row.flags, other.flags],
                    )
                )
                raw = other.raw
        expected[code] = raw
    blocks = []
    copied = {}
    if "motion" in groups:
        pmx, donor = require_pmx(a), require_pmx(b)
        # An inactive PMX record can coexist with a different pulse output mode.
        if donor.mask or b.rows[622].value == "#1":
            donor.validate_allocation(b.rows)
        for bit, pair in PAIRS.values():
            if donor.mask & bit:
                donor.validate_interpolation(pair)
        copied[pmx.key] = donor.raw
    if "ethernet" in groups:
        warnings = b.ethernet()["warnings"]
        check(not warnings, "来源以太网配置异常，" + "，".join(warnings))
        key, _ = _network(target)
        copied[key] = _network(source)[1]
    for key, raw in copied.items():
        prior = target.content(key)
        if prior != raw:
            _content(db, key, raw, target.contents[key])
            blocks.append(
                dict(
                    id=key,
                    name=target.objects[key][0],
                    before_sha256=digest(prior),
                    after_sha256=digest(raw),
                )
            )
    q = Project(db.finish())
    check(
        q.objects == target.objects
        and q.version == before.version
        and q.plc == source.plc
        and not q.config.problems
        and q.config.profile
        and q.entries == before.entries
        and q.sources == before.sources
        and q.libraries == before.libraries
        and q.task_details == before.task_details
        and q.address_comments == before.address_comments
        and {k: r.raw for k, r in q.config.rows.items()} == expected
        and q.contents.keys() == target.contents.keys()
        and all(q.content(i) == (copied[i] if i in copied else target.content(i)) for i in q.contents),
        "配置组移植后出现计划外差异",
    )
    removed = [
        dict(id=k, value=before.config.rows[k].value)
        for k in sorted(before.config.rows.keys() - a.rows.keys())
    ]
    report = dict(
        operation="pro7_hardware",
        source_sha256=before.sha256,
        import_sha256=source.sha256,
        sha256=q.sha256,
        libraries=libraries,
        from_plc=before.plc,
        to_plc=q.plc,
        groups=groups,
        advisories=q.config.ethernet()["advisories"] if "ethernet" in groups else [],
        removed_fields=removed,
        added_fields=sorted(a.rows.keys() - before.config.rows.keys()),
        changes=changes,
        blocks=blocks,
        can_save=q.sha256 != before.sha256,
        compiled_by_mcp=False,
        requires_full_compile=True,
        note="整组替换。核对输入分配、轴和网络参数、共享地址及程序引用。保留本机连接参数与原应用。",
    )
    return report | dict(plan_sha256=hash_json(report)), q
