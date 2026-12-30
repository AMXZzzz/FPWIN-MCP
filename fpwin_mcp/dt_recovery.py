"""Compare two immutable local DT images. This module never touches a transport."""

from __future__ import annotations

import re

from pydantic import StrictInt

from . import dt_snapshot as dt
from .mewtocol import MAX_WRITE
from .project import check

_CPU = ("model", "capacity", "firmware")
_BASE = {"mode", "port", "station", *_CPU}
_BINDING = {"usb_binding", "binding_source"}


def _origin(target, image):
    # _load already validates mode, port and station against the configured target.
    origin = image["origin"]
    fields = set(origin)
    check(fields == _BASE or fields == _BASE | _BINDING, "DT 快照来源信息不完整或含未知字段")
    check(type(origin["station"]) is type(target.station), "DT 快照站号类型错误")
    for name in _CPU:
        check(
            isinstance(origin[name], str) and re.fullmatch("[0-9A-F]{2}", origin[name]),
            "DT 快照 CPU 代码格式无效",
        )
    binding = origin.get("usb_binding")
    source = origin.get("binding_source")
    if binding is None:
        check(source is None, "DT 快照 USB 绑定信息不完整")
    else:
        check(
            target.mode == "serial"
            and isinstance(binding, str)
            and re.fullmatch("[0-9a-f]{64}", binding)
            and source in ("adapter_and_port", "adapter_only", "port_only"),
            "DT 快照 USB 绑定格式或来源无效",
        )
    return origin


def _identity(target, backup, observed):
    first = _origin(target, backup)
    second = _origin(target, observed)
    check(all(first[k] == second[k] for k in _CPU), "两份快照的机型、容量或固件代码不一致")
    blocks = []
    if target.mode == "serial":
        if first.get("usb_binding") and second.get("usb_binding"):
            check(first == second, "两份快照的 USB 绑定或绑定来源不一致")
            binding = "matched_records"
        else:
            binding = "unbound"
            blocks.append("missing_usb_binding")
        # Only the static part of dt_snapshot._writable can be determined from files.
        if (first["model"], first["capacity"]) != ("20", "32"):
            blocks.append("unsupported_usb_cpu")
    else:
        binding = "not_applicable"
        if "usb_binding" not in first or "usb_binding" not in second:
            # Historical origin dictionaries cannot match the current restore format.
            blocks.append("legacy_origin")
    if not target.write_dt:
        blocks.append("write_disabled")
    summary = dict(
        mode=target.mode,
        port=target.serial_port,
        station=target.station,
        model=first["model"],
        capacity=first["capacity"],
        firmware=first["firmware"],
        usb_binding_status=binding,
        backup_binding_source=first.get("binding_source"),
        observed_binding_source=second.get("binding_source"),
    )
    return summary, blocks


def _groups(backup, observed, write_range):
    """Split changed runs on unchanged words, permission boundaries and frame size."""
    start = backup["start"]
    saved, seen = backup["words"], observed["words"]
    current = None
    for i, (desired, actual) in enumerate(zip(saved, seen, strict=True)):
        if desired == actual:
            if current:
                yield current
                current = None
            continue
        address = start + i
        inside = write_range is not None and write_range[0] <= address <= write_range[1]
        if current and (current["count"] == MAX_WRITE or current["in_write_range"] != inside):
            yield current
            current = None
        if current is None:
            current = dict(start=address, count=0, in_write_range=inside, saved=[], observed=[])
        current["count"] += 1
        current["saved"].append(desired)
        current["observed"].append(actual)
    if current:
        yield current


def inspect(monitor, backup_id, observed_id, offset=0, limit=32):
    check(
        type(offset) is int and offset >= 0 and type(limit) is int and 1 <= limit <= 128,
        "按变化分组分页，offset 从 0 开始，limit 为 1..128",
    )
    target = monitor.target
    # Old unbound images may be inspected but must never be called a verified pairing.
    backup = dt._load(target, backup_id, rehearsal=True)
    observed = dt._load(target, observed_id, rehearsal=True)
    check(
        backup["start"] == observed["start"] and len(backup["words"]) == len(observed["words"]),
        "两份 DT 快照必须具有相同的起始地址和字数",
    )
    origin, blocks = _identity(target, backup, observed)
    items = []
    differences = within = total = 0
    for row in _groups(backup, observed, target.write_dt):
        differences += row["count"]
        if row["in_write_range"]:
            within += row["count"]
        if offset <= total < offset + limit:
            reasons = list(blocks)
            if target.write_dt and not row["in_write_range"]:
                reasons.append("outside_write_range")
            items.append(dict(**row, blocked_reasons=reasons, preview_candidate=not reasons))
        total += 1
    return dict(
        backup_id=backup_id,
        observed_id=observed_id,
        origin=origin,
        start=backup["start"],
        count=len(backup["words"]),
        max_group_words=MAX_WRITE,
        match=differences == 0,
        differences=differences,
        write_range=list(target.write_dt) if target.write_dt else None,
        in_write_range_words=within,
        outside_write_range_words=differences - within,
        preview_candidate_words=0 if blocks else within,
        blocked_reasons=blocks,
        total_groups=total,
        items=items,
        next_offset=offset + limit if offset + limit < total else None,
        read_only=True,
        hardware_access=False,
        hardware_verified=False,
        note="纯离线比较。saved 是基准值，observed 是另一次快照值。preview_candidate 仅表示通过文件及配置检查。USB 摘要匹配不证明是同一台 PLC。未核对实时状态、当前值和实际可写性，未生成写入计划。",
    )


def register(app, monitor, read):
    local = read.model_copy(
        update={"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}
    )

    @app.tool(annotations=local)
    def inspect_mewtocol_recovery(
        backup_id: str, observed_id: str, offset: StrictInt = 0, limit: StrictInt = 32
    ) -> dict[str, object]:
        """仅离线比较同址同长的两份 DT 快照。backup_id 是恢复基准，observed_id 是观测副本。按连续变化、写区边界和 8 字上限分组，按组分页。只核对文件和权限，不连接设备或签发写入计划。"""
        return inspect(monitor, backup_id, observed_id, offset, limit)
