"""Rebuild application blocks against a measured target CPU's ordinary GR7 defaults."""

import re
from collections import Counter

from . import gr7_settings
from .analysis import hash_json
from .fpx_defaults import MODELS, defaults
from .fpx_instructions import decode, matches
from .fpx_motion import PULSE_LIMITS
from .fpx_project import _assemble, _blocks, _encode, _verify
from .fpx_trace import requirements
from .gr7 import SAMPLES, Gr7File
from .project import check, digest


def _limits(native, ceiling):
    """Catch known word/address overruns. Do not infer I/O wiring or dynamic indices."""
    steps = sum(item["steps"] for item in native.programs)
    check(steps <= (16000 if ceiling == 12314 else 32000), "PB 程序字数超出目标保守容量上限")
    unknown = set()
    possible = set()
    highest = -1
    functions = Counter()
    for index, block in enumerate(native.networks, 1):
        for number, net in enumerate(block, 1):
            if not net.words:
                continue
            ops = decode(net)
            check(matches(net, ops, step_ladder=True), f"PB{index} 网络{number} 缺少完整程序字复核")
            for op in ops:
                functions[op["mnemonic"]] += 1
                for value in op.get("operands", []):
                    match = re.fullmatch(r"(I[0-9A-D])?DT([0-9]+)", str(value))
                    if match:
                        highest = max(highest, int(match[2]))
                        if match[1]:
                            possible.add(value)
    # The scanner expands implicit high words as well as explicit address operands.
    if any(p["enabled"] and p["steps"] for p in native.programs):
        offset = 0
        try:
            while True:
                row = requirements(native, offset, 100, zero_timer_mode="immediate")
                for field in row["items"]:
                    name = field["address"]
                    match = re.fullmatch(r"(?:I[0-9A-D])?DT([0-9]+)", name)
                    if match:
                        highest = max(highest, int(match[1]))
                offset = row["next_offset"]
                if offset is None:
                    break
                if offset >= 4096:
                    unknown.add("数据点超过展开检查上限")
                    break
        except ValueError as exc:
            unknown.add(str(exc)[:192])
    if any(not p["enabled"] and p["steps"] for p in native.programs):
        unknown.add("停用块仅核对显式 DT 地址")
    check(highest <= ceiling, f"DT{highest} 超出目标 DT{ceiling}，请先改址")
    return dict(
        max_checked_dt=None if highest < 0 else highest,
        dt_limit=ceiling,
        indexed_operands=sorted(possible)[:64],
        indexed_count=len(possible),
        unresolved_checks=sorted(unknown),
        instruction_counts=dict(functions),
        steps=steps,
    )


def plan(ws, spec, plan_sha256=None):
    check(
        isinstance(spec, dict)
        and {"migrate_current", "model"} <= spec.keys()
        and spec.keys() <= {"migrate_current", "model", "serial_ports", "retention"}
        and spec["migrate_current"] is True,
        "迁移需要 migrate_current=true 与目标 model，仅可另指定目标 serial_ports 或 retention",
    )
    model = spec["model"]
    check(isinstance(model, str) and model in MODELS, "请选择已验证默认配置的目标机型")
    target = MODELS[model]
    original = ws.fpx()
    check(not ws.dirty and original.editable, "请先另存草稿，迁移源必须是可编辑的普通 GR7 工程")
    ws._unchanged()
    check(original.profile != target, "源与目标机型相同")
    blocks = _blocks(original)
    comments = original.data[original.comment_start : original.comment_end]
    settings = defaults(target)
    setup = {}
    for field, configure in (
        ("serial_ports", gr7_settings.configure),
        ("retention", gr7_settings.configure_retention),
    ):
        if field in spec:
            settings[1], setup[field] = configure(target, settings[1], spec[field])
    data = _assemble(target, blocks, settings, comments)
    candidate = _verify(data, blocks, ws.fpx_provider)
    check(
        candidate.data[candidate.comment_start : candidate.comment_end] == comments,
        "地址注释区迁移校验失败",
    )
    check(
        gr7_settings.payload(candidate) == settings[1] and _blocks(candidate) == blocks,
        "迁移后的程序或系统寄存器回读不符",
    )
    info = _limits(candidate, PULSE_LIMITS.get(target, 32764))
    audit = dict(
        operation="migrate_gr7",
        source_sha256=ws.opened.sha256,
        source_profile=original.profile,
        source_model=SAMPLES[original.profile],
        model=model,
        profile_code=target,
        plc=SAMPLES[target],
        spec=spec,
        programs=candidate.programs,
        networks=sum(len(b.records) for b in blocks),
        address_comments=len(candidate.comments),
        content_sha256=digest(data[:362] + data[416:]),
        hardware_configuration="target_overrides" if setup else "target_defaults",
        target_overrides=setup,
        hardware_configuration_copied=False,
        requires_gr7_review=True,
        capacity_verified=False,
        compiled_by_mcp=False,
        libraries={},
        note="仅迁移程序块、局部记录和注释。未指定的系统寄存器、通信、保持区及定位采用目标默认值。须在目标 GR7 核对 I/O、动态变址、容量、指令和硬件设置。",
        **info,
    )
    token = hash_json(audit)
    audit.update(plan_sha256=token, saved=False)
    if plan_sha256 is None:
        return audit, None
    check(plan_sha256 == token, "迁移计划变化，请重新预检")
    check(
        ws.fpx_provider is None or ws.fpx_provider.status()["backend"] != "records",
        "记录型后端不能跨机型创建新文件",
    )
    result = Gr7File(_encode(data, ws.fpx_provider), ws.fpx_provider)
    check(result.native().data == candidate.data, "迁移副本回读不符")
    return audit | dict(saved=True, sha256=result.sha256), result
