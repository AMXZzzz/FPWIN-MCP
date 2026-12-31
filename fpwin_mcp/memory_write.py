"""Typed in-memory test vectors and separately enabled, single-frame FP-XH bench relays."""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import struct
import time
from copy import deepcopy

from mcp.types import ToolAnnotations

from . import dt_snapshot as dt
from . import mewtocol as wire
from .ladder_watch import TYPES, WORD
from .project import check, digest


def validate(t, contacts):
    check(
        not (t.mode_control or t.usb_write or t.usb_test_dt is not None or t.simulate_write_r),
        "请单独启用存储区写入，不与模式控制或其他继电器测试共用",
    )
    if t.usb_write_r:
        check(
            t.mode == "serial"
            and t.station == "EE"
            and t.cpu
            and t.backup_dir
            and t.axis_family in (None, "FP-XH")
            and not t.write_dt
            and not t.simulate_contacts
            and not t.simulate_sd
            and len(t.usb_write_r) <= 8,
            "R 写入仅限明确配置快照、CPU 的 FP-XH 32k USB 直连台架，最多 8 点",
        )
    else:
        check(t.mode == "simulation", "多区域赋值仅用于内存仿真")
    allowed = [wire._point(k) for k in t.usb_write_r or t.simulate_contacts]
    check(
        len(allowed) == len(set(allowed)) and set(allowed) <= set(contacts),
        "写入点重复或未列入 --contacts",
    )
    if t.usb_write_r:
        check(
            all(x.startswith("R") and int(x[1:4]) < 100 for x in allowed),
            "USB 台架只能授权普通内部继电器 R0 至 R99F",
        )
    if t.simulate_sd:
        lo, hi = t.simulate_sd
        check(t.read_sd and t.read_sd[0] <= lo <= hi <= t.read_sd[1], "模拟 SD 写入超出许可")


def _encode(word_type, value):
    check(isinstance(word_type, str) and word_type in TYPES, "字变量类型不支持")
    check(
        type(value) is int or (word_type == "REAL" and type(value) is float and math.isfinite(value)),
        "需要整数或有限 REAL 数值",
    )
    try:
        data = struct.pack("<" + TYPES[word_type], value)
    except (struct.error, OverflowError):
        raise ValueError("数值超出变量类型范围") from None
    return struct.unpack("<" + "H" * (len(data) // 2), data)


def _canonical(t, writes):
    check(isinstance(writes, list) and 1 <= len(writes) <= 16, "每次提交 1..16 个变量")
    allowed = {wire._point(x) for x in t.usb_write_r or t.simulate_contacts}
    result = {}
    for item in writes:
        check(
            isinstance(item, dict) and item.keys() == {"address", "type", "value"},
            "请提供 address、type、value",
        )
        addr, kind, value = item["address"], item["type"], item["value"]
        check(isinstance(addr, str) and 1 <= len(addr) <= 7, "无效地址")
        match = WORD.fullmatch(addr.upper())
        if match:
            check(t.mode == "simulation", "USB 存储区接口仅允许指定的 R 点")
            area, start = match[1], int(match[2])
            bounds = t.simulate_sd if area == "SD" else t.write_dt
            words = _encode(kind, value)
            check(
                bounds and bounds[0] <= start <= start + len(words) - 1 <= bounds[1],
                "变量写入超出允许的字范围",
            )
            for pos, word in enumerate(words, start):
                check(f"DT{pos}" not in result and f"SD{pos}" not in result, "字地址重叠")
                result[area + str(pos)] = word
        elif wire.AUX.fullmatch(addr.upper()):
            addr = addr.upper()
            check(
                t.mode == "simulation"
                and addr in t.simulate_aux
                and addr not in result
                and kind in ("INT", "UINT"),
                "模拟辅助字未授权、重复或类型错误",
            )
            result[addr] = _encode(kind, value)[0]
        else:
            point = wire._point(addr)
            check(
                point in allowed and point not in result and kind == "BOOL" and type(value) is bool,
                "触点未授权、重复或值不是 BOOL",
            )
            result[point] = value
    bits = sum(type(v) is bool for v in result.values())
    check(bits <= 8 and len(result) - bits <= 8, "每批最多 8 个位及 8 个字")
    return dict(sorted(result.items()))


def _vector(values):
    return [
        dict(address=k, type="BOOL" if type(v) is bool else "UINT", value=v) for k, v in values.items()
    ]


def _read(monitor, keys):
    bits = [p for p in keys if not WORD.fullmatch(p) and not wire.AUX.fullmatch(p)]
    raw = monitor._read_contacts(bits) if bits else {}
    for name in keys:
        if wire.AUX.fullmatch(name):
            raw[name] = monitor._aux(name)
        if m := WORD.fullmatch(name):
            raw[name] = monitor._read(int(m[2]), 1, m[1] == "SD")[0]
    return raw


def _write(m, desired, simulation):
    contacts = {}
    for point, value in desired.items():
        if match := WORD.fullmatch(point):
            check(simulation, "设备通道禁止写字")
            i = int(match[2])
            check(
                m._exchange(f"#WDD{i:05d}{i:05d}" + wire._words([value])) == "$WD", "模拟字写入应答不符"
            )
        elif wire.AUX.fullmatch(point):
            check(simulation, "禁止向设备写辅助字")
            m.peer.aux[point] = value
        elif point[0] in "XTC":
            # External inputs and timer/counter completion are injected into the simulated image only.
            check(simulation, "禁止向 PLC 写 X、T、C")
            m.peer.contacts[point] = value
        else:
            check(simulation or point.startswith("R"), "禁止通过设备通道写非 R 点")
            contacts[point] = value
    if contacts:
        body = "".join(k + str(int(v)) for k, v in contacts.items())
        check(m._exchange("#WCP" + str(len(contacts)) + body) == "$WC", "触点写入应答不符")


def _file(t, backup_id):
    check(t.usb_write_r and re.fullmatch("[a-f0-9]{64}", backup_id), "无效的继电器快照")
    root = t.backup_dir
    path = root / ("relays-" + backup_id + ".json")
    check(
        root.resolve(strict=True) == root and path.resolve() == path and not path.is_symlink(),
        "快照路径已变化",
    )
    return path


def _save(t, origin, before, desired):
    data = json.dumps(
        dict(
            format="fpwin.r.v1",
            origin=origin,
            before=before,
            requested=desired,
            captured_ns=time.time_ns(),
            nonce=secrets.token_hex(8),
        ),
        sort_keys=True,
    ).encode()
    key = digest(data)
    with _file(t, key).open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    check(_load(t, key)["before"] == before, "继电器快照复核失败")
    return key


def _load(t, key):
    with _file(t, key).open("rb") as f:
        data = f.read(8193)
    check(len(data) <= 8192 and digest(data) == key, "继电器快照摘要不符")
    doc = json.loads(data)
    check(
        doc.get("format") == "fpwin.r.v1"
        and isinstance(doc.get("before"), dict)
        and isinstance(doc.get("requested"), dict)
        and doc["before"].keys() == doc["requested"].keys()
        and all(type(v) is bool for d in (doc["before"], doc["requested"]) for v in d.values()),
        "继电器快照内容无效",
    )
    return doc


class Memory:
    def __init__(self, monitor):
        self.m = monitor
        self.pending = None

    def preview(self, writes=None, *, restore=None):
        return self._run(writes, None, restore)

    def apply(self, writes, plan_id):
        check(isinstance(plan_id, str) and plan_id, "需要一次性计划")
        return self._run(writes, plan_id, None)

    def _run(self, writes, token, restore):
        m = self.m
        t = m.target
        sim = t.mode == "simulation"
        with m.lock:
            previous, self.pending = self.pending, None
            check(
                (m.has_simulator and (t.simulate_contacts or t.simulate_sd or t.simulate_aux))
                or (not sim and t.usb_write_r and m.peer is None),
                "未启用对应的写入通道",
            )
            if token is not None:
                check(
                    previous and token == previous["plan_id"] and time.monotonic() < previous["expires"],
                    "计划无效、已消耗或过期",
                )
                restore = previous["restoring"]
            if restore is not None:
                source = _load(t, restore)
                if token is None:
                    writes = _vector(source["before"])
            desired = _canonical(t, writes)
            if token is not None:
                check(
                    previous["requested"] == desired and previous["writes"] == writes and not m.pending,
                    "参数或当前计划已发生变化",
                )
            m.pending = None
            with dt.session(m) as identity:
                cpu = origin = None
                if not sim:
                    cpu = dt.status(m)
                    dt._writable(cpu)
                    check(cpu["mode"] == "PROG" and cpu["remote"], "仅允许处于远程 PROG 的隔离台架")
                    origin = dt._origin(t, cpu, identity)
                before = _read(m, desired)
                if restore is not None:
                    check(
                        source["origin"] == origin
                        and source["requested"] == before
                        and source["before"] == desired,
                        "快照来源或当前点值不符，拒绝覆盖后续变化",
                    )
                if token is None:
                    check(before != desired, "所有点值均未改变")
                    check(sim or _read(m, desired) == before, "原值不稳定")
                    key = None if sim else _save(t, origin, before, desired)
                    self.pending = dict(
                        plan_id=secrets.token_hex(16),
                        ttl_seconds=wire.TTL,
                        expires=time.monotonic() + wire.TTL,
                        written=False,
                        target=t.info(),
                        cpu=cpu,
                        origin=origin,
                        before=before,
                        requested=desired,
                        writes=deepcopy(writes),
                        rollback_id=key,
                        restoring=restore,
                    )
                    return deepcopy({k: v for k, v in self.pending.items() if k != "expires"})
                check(
                    previous["origin"] == origin
                    and previous["cpu"] == cpu
                    and previous["before"] == before,
                    "设备、状态或点值已变化，未写入",
                )
                backup = previous["rollback_id"]
                if not sim:
                    saved = _load(t, backup)
                    check(
                        saved["before"] == before
                        and saved["requested"] == desired
                        and saved["origin"] == origin,
                        "原值快照不符",
                    )
                    check(
                        cpu == dt.status(m) and dt._identity(t.serial_port) == identity,
                        "CPU 或端口状态已改变",
                    )
                if sim:
                    image = m.peer.contacts.copy(), m.peer.words.copy(), m.peer.aux.copy()
                check(time.monotonic() < previous["expires"], "写入前计划已过期")
                try:
                    _write(m, desired, sim)
                    actual = _read(m, desired)
                    if sim:
                        check(actual == desired, "仿真回读不符")
                    else:
                        check(dt.status(m) == cpu, "写入后 CPU 状态有变化")
                except (ValueError, OSError) as exc:
                    if sim:
                        m.peer.contacts, m.peer.words, m.peer.aux = image
                        raise ValueError("仿真失败，内存已回滚") from exc
                    raise RuntimeError(
                        f"继电器写入结果未知，请先只读核对，禁止重试。原值快照 {backup}"
                    ) from exc
                return dict(
                    target=t.info(),
                    before=before,
                    requested=desired,
                    actual=actual,
                    verified=actual == desired,
                    acknowledged=True,
                    rollback_id=backup,
                    restoring=restore,
                    undo_writes=_vector(before) if sim else None,
                    simulation=sim,
                )


def register(app, monitor):
    service = Memory(monitor)
    live = bool(monitor.target.usb_write_r)
    plan = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=live)
    commit = ToolAnnotations(readOnlyHint=False, destructiveHint=live, openWorldHint=live)

    @app.tool(annotations=plan)
    def preview_mewtocol_memory(writes: list[dict[str, object]]) -> dict[str, object]:
        """预览 address、type、value 列表。模拟支持 BOOL 点和 DT/SD 的 INT、UINT、DINT、UDINT、REAL。直连台架仅允许授权 R 点。"""
        return service.preview(writes)

    @app.tool(annotations=commit)
    def apply_mewtocol_memory(writes: list[dict[str, object]], plan_id: str) -> dict[str, object]:
        """明确确认设备、原值和目标后使用一次计划及原列表。设备最多一帧 R，回读未确认时不要重试。"""
        return service.apply(writes, plan_id)

    if live:

        @app.tool(annotations=plan)
        def preview_mewtocol_relay_restore(backup_id: str) -> dict[str, object]:
            """核对原值快照、USB 设备和写后值，生成还原 R 计划，仍需确认后 apply_mewtocol_memory。"""
            return service.preview(restore=backup_id)
