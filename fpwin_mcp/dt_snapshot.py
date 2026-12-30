"""Scoped DT image capture and one-frame USB writes. Never sends program or mode commands."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime

from mcp.types import ToolAnnotations
from pydantic import StrictInt

from . import mewtocol as wire
from .project import check

LIMIT = 32765


def _hash(payload):
    return hashlib.sha256(payload).hexdigest()


def _identity(port):
    adapter = wire._direct_adapter(port)
    key = (getattr(adapter, "location", None), getattr(adapter, "serial_number", None))
    check(any(key), "无法核对 USB 位置或设备标识")
    return key


@contextmanager
def session(monitor):
    """Caller holds the monitor lock. Retain a single port handle across every frame."""
    t = monitor.target
    if t.mode != "serial":
        yield None
        return
    identity = _identity(t.serial_port) if t.station == "EE" else None
    with wire._serial_connection(t) as port:
        if identity is not None:
            check(identity == _identity(t.serial_port), "端口设备已改变")
        monitor._channel = port
        try:
            yield identity
        finally:
            monitor._channel = None


def status(monitor):
    return wire._status(monitor._exchange("#RT"))


def _origin(t, cpu, identity=None):
    if t.serial_port:
        check(identity and any(identity), "无法关联 USB 设备")
    return dict(
        mode=t.mode,
        port=t.serial_port,
        station=t.station,
        model=cpu["model_code"],
        capacity=cpu["capacity_code"],
        firmware=cpu["version_code"],
        usb_binding=_hash(json.dumps(identity).encode()) if identity else None,
        binding_source=(
            "adapter_and_port" if all(identity) else "adapter_only" if identity[1] else "port_only"
        )
        if identity
        else None,
    )


def _bounds(t, start, count):
    check(
        t.backup_dir
        and t.read_dt
        and type(start) is int
        and type(count) is int
        and 1 <= count <= LIMIT
        and t.read_dt[0] <= start <= start + count - 1 <= min(t.read_dt[1], LIMIT - 1),
        "仅限授权的普通 DT0..DT32764，起点或字数越界",
    )
    if t.read_sd:
        check(start + count <= t.read_sd[0] or start > t.read_sd[1], "快照不能包含特殊 DT")


def _file(t, key):
    check(isinstance(key, str) and re.fullmatch("[a-f0-9]{64}", key), "快照摘要无效")
    root = t.backup_dir
    check(root and root.resolve(strict=True) == root, "快照目录已改变")
    path = root / ("dt-" + key + ".json")
    check(not path.is_symlink() and path.resolve() == path, "禁止链接到其他快照文件")
    return path


def _load(t, key, *, rehearsal=False):
    path = _file(t, key)
    check(path.is_file(), "未找到指定快照")
    with path.open("rb") as f:
        data = f.read(512 * 1024 + 1)
    check(len(data) <= 512 * 1024 and _hash(data) == key, "快照摘要不符或文件过大")
    doc = json.loads(data)
    check(
        isinstance(doc, dict)
        and doc.get("format") == "fpwin.dt.v1"
        and isinstance(doc.get("origin"), dict)
        and isinstance(doc.get("words"), list)
        and all(type(v) is int and 0 <= v <= 65535 for v in doc["words"]),
        "无效的 DT 快照",
    )
    _bounds(t, doc.get("start"), len(doc["words"]))
    origin = doc["origin"]
    check(
        origin.get("mode") == t.mode
        and origin.get("port") == t.serial_port
        and origin.get("station") == t.station,
        "快照所属会话类型、端口或站号不符",
    )
    if t.serial_port and not rehearsal:
        check(
            isinstance(origin.get("usb_binding"), str)
            and re.fullmatch("[a-f0-9]{64}", origin["usb_binding"]),
            "快照缺少 USB 绑定信息，仅允许内存恢复演练",
        )
    return doc


def _save(t, cpu, start, values, purpose, identity):
    _bounds(t, start, len(values))
    stamp = datetime.now(UTC).isoformat(timespec="microseconds")
    data = dict(
        format="fpwin.dt.v1",
        origin=_origin(t, cpu, identity),
        captured=stamp,
        purpose=purpose,
        start=start,
        words=values,
        nonce=secrets.token_hex(8),
    )
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    key = _hash(payload)
    path = _file(t, key)
    with path.open("xb") as out:
        out.write(payload)
        out.flush()
        os.fsync(out.fileno())
    check(_load(t, key) == data, "保存后快照内容不符")
    return dict(
        backup_id=key,
        file=path.name,
        origin=data["origin"],
        start=start,
        count=len(values),
        captured=stamp,
        atomic=False,
        program_included=False,
        scope="DT",
    )


def _read(monitor, start, count):
    values = []
    for i in range(0, count, wire.MAX_READ):
        values.extend(monitor._read(start + i, min(wire.MAX_READ, count - i)))
    return values


def capture(monitor, start, count):
    t = monitor.target
    _bounds(t, start, count)
    with monitor.lock, session(monitor) as identity:
        cpu = status(monitor)
        values = _read(monitor, start, count)
        second = _read(monitor, start, count)
        check(status(monitor) == cpu, "两轮采样之间 CPU 状态改变，未保存")
        check(values == second, "两轮 DT 采样存在变化，未保存。请缩小到稳定范围")
        return _save(t, cpu, start, values, "snapshot", identity) | dict(matching_reads=2)


def rehearse(monitor, key):
    """Exercise every saved word with an isolated framed peer, never the configured transport."""
    doc = _load(monitor.target, key, rehearsal=True)
    start, words = doc["start"], doc["words"]
    span = (start, start + len(words) - 1)
    scratch = wire.Monitor(wire.Target(span, write_dt=span))
    # Make even zero words require an actual change. Use ordinary preview/apply and readback.
    scratch.peer.words = {start + i: v ^ 0xFFFF for i, v in enumerate(words)}
    chunks = 0
    for i in range(0, len(words), wire.MAX_WRITE):
        values = words[i : i + wire.MAX_WRITE]
        plan = scratch.preview(start + i, values)
        result = scratch.apply(plan["plan_id"], start + i, values)
        check(result["verified"], "内存副本的分段回读不符")
        chunks += 1
    check(_read(scratch, start, len(words)) == words, "内存副本的全段回读不符")
    return dict(
        backup_id=key,
        start=start,
        count=len(words),
        simulated_chunks=chunks,
        simulation_verified=True,
        hardware_access=False,
        hardware_restore_verified=False,
        binding_source=doc["origin"].get("binding_source"),
        program_included=False,
        atomic=False,
        note="校验摘要后在独立内存中按原地址分段恢复并逐字比较。未核对当前设备、实际写权限或实机恢复能力。",
    )


def compare(monitor, key, offset=0, limit=64):
    check(
        type(offset) is int and offset >= 0 and type(limit) is int and 1 <= limit <= 256, "分页参数无效"
    )
    t = monitor.target
    with monitor.lock:
        data = _load(t, key)
        with session(monitor) as identity:
            cpu = status(monitor)
            check(
                _origin(t, cpu, identity) == data["origin"],
                "快照所属会话类型、USB 标识、端口、站号或 CPU 代码不符",
            )
            start, words = data["start"], data["words"]
            live = _read(monitor, start, len(words))
            check(status(monitor) == cpu, "采样时 CPU 状态改变")
        diff = [
            dict(dt=start + i, saved=a, current=b)
            for i, (a, b) in enumerate(zip(words, live, strict=True))
            if a != b
        ]
        return dict(
            backup_id=key,
            start=start,
            count=len(words),
            match=not diff,
            atomic=False,
            differences=len(diff),
            items=diff[offset : offset + limit],
            next_offset=offset + limit if len(diff) > offset + limit else None,
        )


@dataclass(frozen=True)
class _Plan:
    key: str
    deadline: float
    start: int
    before: tuple
    values: tuple
    cpu: dict
    identity: tuple
    rollback: str
    restore: str | None


def _writable(cpu):
    check(
        cpu["model_code"] == "20"
        and cpu["capacity_code"] == "32"
        and not cpu["test_mode"]
        and not cpu["self_diagnostic_code"]
        and set(cpu["errors"]) <= {"battery", "battery_held"},
        "仅允许已核对的 FP-XH 32k 台架，检查机型、诊断及运行状态",
    )


def prepare(monitor, start, values, restore=None):
    """Only for USB. Caller holds the lock. Persist the original value before issuing the plan."""
    monitor.pending = None
    t = monitor.target
    check(t.usb_write, "未启用 USB 写入")
    monitor._range(start, len(values), True)
    wire._words(values)
    with session(monitor) as identity:
        cpu = status(monitor)
        _writable(cpu)
        if restore:
            check(restore["origin"] == _origin(t, cpu, identity), "快照来源和目标不匹配")
        before = monitor._read(start, len(values))
        check(before != list(values), "DT 值未变化，无需写入")
        check(before == monitor._read(start, len(values)), "原值不稳定，未生成计划")
    undo = _save(t, cpu, start, before, "before_write", identity)
    key = secrets.token_hex(16)
    monitor.pending = _Plan(
        key,
        time.monotonic() + wire.TTL,
        start,
        tuple(before),
        tuple(values),
        cpu,
        identity,
        undo["backup_id"],
        restore["id"] if restore else None,
    )
    return dict(
        target=t.info(),
        cpu=deepcopy(cpu),
        plan_id=key,
        ttl_seconds=wire.TTL,
        start=start,
        before=before,
        values=list(values),
        written=False,
        rollback_id=undo["backup_id"],
        binding_source=undo["origin"]["binding_source"],
        restoring=monitor.pending.restore,
    )


def commit(monitor, plan, key, start, values):
    t = monitor.target
    check(
        t.usb_write
        and isinstance(plan, _Plan)
        and key == plan.key
        and start == plan.start
        and tuple(values) == plan.values
        and time.monotonic() < plan.deadline,
        "写入计划无效、已消耗、已过期或参数已改变",
    )
    area = monitor._range(start, len(values), True)
    message = "#WDD" + area + wire._words(values)
    saved = _load(t, plan.rollback)
    check(tuple(saved["words"]) == plan.before and saved["start"] == start, "原值快照无效")
    source = _load(t, plan.restore) if plan.restore else None
    with session(monitor) as identity:
        check(
            identity == plan.identity and status(monitor) == plan.cpu,
            "USB 位置、CPU 或状态已改变，未写入",
        )
        check(tuple(monitor._read(start, len(values))) == plan.before, "DT 值已变动，未写入")
        check(time.monotonic() < plan.deadline, "计划已过期，未写入")
        try:
            check(monitor._exchange(message) == "$WD", "WD 应答不符")
            actual = monitor._read(start, len(values))
        except (ValueError, OSError) as exc:
            raise RuntimeError(
                f"DT{start} 写入结果未确认，禁止自动重试，先只读核对。原值快照 {plan.rollback}"
            ) from exc
        return dict(
            target=t.info(),
            start=start,
            before=list(plan.before),
            requested=list(values),
            actual=actual,
            acknowledged=True,
            verified=actual == list(values),
            rollback_id=plan.rollback,
            restoring=plan.restore,
            restored=bool(plan.restore and actual == list(values)),
            restored_range=[start, start + len(values) - 1]
            if source and actual == list(values)
            else None,
            snapshot_count=len(source["words"]) if source else None,
        )


def restore_plan(monitor, key, start, count):
    t = monitor.target
    with monitor.lock:
        monitor.pending = None
        monitor._range(start, count, True)
        doc = _load(t, key)
        off = start - doc["start"]
        check(0 <= off and off + count <= len(doc["words"]), "请求不在快照范围内")
        values = doc["words"][off : off + count]
        if t.usb_write:
            return prepare(monitor, start, values, dict(id=key, origin=doc["origin"]))
        check(t.mode == "simulation" and doc["origin"] == _origin(t, status(monitor)), "快照来源不符")
        return monitor._preview(start, values, restoring=key) | dict(restoring=key)


def register(app, monitor, read):
    local = ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=monitor.peer is None
    )

    @app.tool(annotations=local)
    def backup_mewtocol_dt(start: StrictInt, count: StrictInt) -> dict[str, object]:
        """只读采样授权的普通 DT 区间两遍，一致后另存到启动时指定的本机目录。含原值明文，不含程序、系统配置或其他存储区。"""
        return capture(monitor, start, count)

    @app.tool(annotations=read)
    def compare_mewtocol_dt_backup(
        backup_id: str, offset: StrictInt = 0, limit: StrictInt = 64
    ) -> dict[str, object]:
        """核验本地快照和目标类型，重新只读相同区间，返回变化的 DT 和前后值。分页会重新采样。"""
        return compare(monitor, backup_id, offset, limit)

    @app.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def rehearse_mewtocol_restore(backup_id: str) -> dict[str, object]:
        """仅在内存中对本地快照按原址分段恢复并整段复查。不打开物理端口，不获取实际写权限，不返回原值。"""
        return rehearse(monitor, backup_id)

    if monitor.target.write_dt:

        @app.tool(annotations=local)
        def preview_mewtocol_restore(
            backup_id: str, start: StrictInt, count: StrictInt
        ) -> dict[str, object]:
            """预览恢复原地址的 1..8 字。确认物理目标、范围和前后值后，才可用 apply_mewtocol_write 执行。"""
            return restore_plan(monitor, backup_id, start, count)
