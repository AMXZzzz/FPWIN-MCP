"""Assemble ordinary, unprotected GR7 projects; relocate whole indexed PB records."""

from __future__ import annotations

import struct
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime

from . import fpx_calls, fpx_codec, fpx_motion
from .analysis import hash_json
from .fpx import (
    HEADER,
    LAYOUTS,
    SIGNATURE,
    Native,
    addr,
    bit_address,
    encoded_text,
    integer,
    pad_body,
    read_text,
)
from .fpx_defaults import MODELS, defaults
from .fpx_process import PROCESS_KEYS, processes
from .fpx_program import CONTROL_KEYS, SECTION_LIMIT, _build, _compile, _definition, _read_body, _record
from .gr7 import SAMPLES, Gr7File
from .project import check, digest

LOCAL = (60, 61, 62, 63)
VARIABLE = {2, 3, 40, *LOCAL}
MAX_BLOCKS = 1024
MAX_BUILD = 16 * 1024 * 1024


def _name(text):
    check(
        isinstance(text, str) and text and text == text.strip() and not text.startswith("#"),
        "PB 名不能为空、以 # 开头或含首尾空格",
    )
    encoded_text(text)
    return text


def _labels(values):
    return b"".join(encoded_text(v) for v in values)


def _strings(data, start, stop):
    labels = []
    for _ in range(3):
        text, start = read_text(data, start, stop)
        labels.append(text)
    return labels, start


def _comment_table(entries):
    return struct.pack(">I28x", len(entries)) + b"".join(
        struct.pack(">I", i) + data for i, data in sorted(entries.items())
    )


def _new_networks(networks, *, allow_processes=False):
    check(isinstance(networks, list) and 1 <= len(networks) <= 256, "每块一次新建 1..256 个网络")
    records, entries = [], {}
    drawing, code = 34, 16
    for i, item in enumerate(networks):
        if isinstance(item, dict) and set(item) == {"comment"}:
            label = item["comment"]
            check(isinstance(label, str) and label.strip(), "网络注释不能为空")
            entries[i] = bytes(10) + _labels([label, "", ""])
            record = (b"", _compile({})[1], 0x0100)
        else:
            check(
                allow_processes or not isinstance(item, dict) or not item.keys() & CONTROL_KEYS,
                "步进、子程序和循环仅允许在完整工程定义中创建",
            )
            record = _compile(item)
        code += 16 + len(record[0])
        drawing += 20 + len(record[1])
        check(max(code, drawing) <= SECTION_LIMIT, "新建 PB 数据段超出 2 MiB")
        records.append(record)
    for i, net in enumerate(_read_body(*_build(records, 0))):
        check(
            i in entries or _definition(net, processes=allow_processes) is not None,
            f"第 {i + 1} 网无法从串并联定义复原",
        )
    return records, entries


@dataclass
class Block:
    names: list[str]
    labels: bytes
    flags: bytes
    enabled: bool
    records: list
    local: dict[int, bytes]

    @classmethod
    def new(cls, spec, *, allow_processes=False):
        check(
            isinstance(spec, dict) and spec.keys() <= {"name", "enabled", "networks"},
            "PB 请提供 name、可选 enabled 和 networks",
        )
        names = [_name(spec.get("name"))] * 3
        enabled = spec.get("enabled", True)
        check(type(enabled) is bool, "enabled 必须是布尔值")
        records, comments = _new_networks(spec.get("networks", [{}]), allow_processes=allow_processes)
        return cls(
            names,
            _labels(names),
            bytes(2),
            enabled,
            records,
            {k: bytes(32) for k in LOCAL} | {62: _comment_table(comments)},
        )

    def descriptor(self, index):
        return self.labels + self.flags + struct.pack(">BHBB18x", self.enabled, index, 1, self.enabled)

    def renamed(self, name):
        # Preserve distinct translations and their original reserved bytes.
        name = _name(name)
        start, raw, updated = 0, [], []
        for old in self.names:
            end = start + 2 + 4 * integer(self.labels, start)
            linked = old == self.names[0]
            raw.append(encoded_text(name) if linked else self.labels[start:end])
            updated.append(name if linked else old)
            start = end
        return replace(self, names=updated, labels=b"".join(raw))


def _check_blocks(blocks):
    check(1 <= len(blocks) <= MAX_BLOCKS, "工程必须保留 1..1024 个 PB")
    check(any(b.enabled for b in blocks), "至少保留一个启用的 PB")
    check(len({b.names[0].casefold() for b in blocks}) == len(blocks), "PB 名称重复")


def _indexed(start, values, gap=b""):
    pos = start + 8 * len(values) + len(gap)
    refs = bytearray()
    for value in values:
        refs.extend(struct.pack(">Q", pos))
        pos += len(value)
    return bytes(refs) + gap + b"".join(values)


def _local_start(native, k):
    if k == 61:
        return native.comment_end
    return native.sections[k][0] + (48 if k == 63 else 0)


def _parts(native, k):
    pos = _local_start(native, k)
    return [native.data[x:y] for x, y in native.spans(pos, len(native.programs), native.sections[k][1])]


def _notes(data, records):
    """Section 62 contains zero-based links to type-1 comment rows, plus three labels."""
    check(len(data) >= 32 and not any(data[4:32]), "未知网络注释表头")
    pos = 32
    notes = {}
    count = integer(data, 0, 4)
    check(count <= len(records), "网络注释数量异常")
    blank = _compile({})[1]
    for _ in range(count):
        index = integer(data, pos, 4)
        check(
            index < len(records)
            and index not in notes
            and records[index] == (b"", blank, 0x0100)
            and data[pos + 4 : pos + 14] == bytes(10),
            "网络注释索引与图元不符",
        )
        _, end = _strings(data, pos + 14, len(data))
        notes[index] = data[pos + 4 : end]
        pos = end
    check(pos == len(data) and _comment_table(notes) == data, "网络注释顺序或长度不符")
    return notes


def network_notes(native, index):
    try:
        notes = _notes(_parts(native, 62)[index], [_record(n) for n in native.networks[index]])
        return {i + 1: _strings(entry, 10, len(entry))[0] for i, entry in notes.items()}
    except ValueError:
        return {}


@dataclass(frozen=True)
class _PreservedPB:
    """Read-only proof. Both original flag bytes are opaque and position-bound."""

    ordinal: int
    raw: bytes
    records: list
    local: dict[int, bytes]

    def descriptor(self, index):
        check(index == self.ordinal, "启用状态未确认，禁止改变 PB 顺序")
        return self.raw


def _blocks(native):
    native.require_known_flags()
    return _verification_records(native)


def _verification_records(native):
    n = len(native.programs)
    a, b = native.sections[2]
    names = native.spans(a + 41, n, b, 10)
    parts = {k: _parts(native, k) for k in LOCAL}
    blocks = []
    for i, ((x, y), p) in enumerate(zip(names, native.programs, strict=True)):
        records = [_record(net) for net in native.networks[i]]
        local = {k: parts[k][i] for k in LOCAL}
        if p["enabled"] is None:
            blocks.append(_PreservedPB(i + 1, native.data[x:y], records, local))
            continue
        blocks.append(
            Block(
                p["names"],
                native.data[x : y - 25],
                native.data[y - 25 : y - 23],
                p["enabled"],
                records,
                local,
            )
        )
    return blocks


def _header(profile):
    buf = bytearray(HEADER)
    buf[:8] = SIGNATURE
    buf[8:12] = bytes.fromhex(profile)
    struct.pack_into(">IH", buf, 16, HEADER, len(LAYOUTS[profile]))
    buf[416:422] = b"\x00\x01" + bytes(4)
    buf[426:] = b"\xff\xff" + bytes(4) + b"\xff" * 16
    return buf


def _assemble(profile, blocks, settings, comments, source=None):
    ids = LAYOUTS[profile]
    n = len(blocks)
    prefix = b"\0" + encoded_text("FPProject")
    gap = bytes(10)
    reserved = bytes(32)
    if source:
        a = source.sections[2][0]
        prefix = source.data[a : a + 39]
        x = a + 41 + 8 * len(source.programs)
        gap = source.data[x : x + 10]
        x = source.sections[63][0]
        reserved = source.data[x + 16 : x + 48]
    header = bytearray(source.data[:HEADER]) if source else _header(profile)
    stamp = datetime.now().strftime("%Y/%m/%d%H:%M:%S").encode("ascii")
    if not source:
        header[362:416] = stamp * 3
    else:
        header[380:398] = stamp
        if header[398:416] in (bytes(18), b"-" * 18):
            header[398:416] = source.data[380:398]
    buf = header + bytes(11 * len(ids))
    drawings = []
    for j, k in enumerate(ids):
        start = len(buf)
        struct.pack_into(">HBQ", buf, HEADER + 11 * j, k, 16, start)
        if k == 2:
            buf.extend(prefix + struct.pack(">H", n))
            buf.extend(_indexed(len(buf), [b.descriptor(i) for i, b in enumerate(blocks, 1)], gap))
        elif k == 3:
            # The drawing base follows the code and the intervening settings.
            base = start + 8 * n + sum(16 + sum(16 + len(r[0]) for r in b.records) for b in blocks)
            base += sum(len(settings[i]) for i in ids[ids.index(3) + 1 : ids.index(40)]) + 8 * n
            codes = []
            for block in blocks:
                code, drawing = _build(block.records, base)
                codes.append(code)
                drawings.append(drawing)
                base += len(drawing)
            buf.extend(_indexed(start, codes))
        elif k == 40:
            buf.extend(_indexed(start, drawings))
        elif k in LOCAL:
            if k == 61:
                buf.extend(struct.pack(">QQ", start + 16, start + 16 + len(comments)) + comments)
            elif k == 63:
                buf.extend(struct.pack(">QQ", start, start + 48) + reserved)
            buf.extend(_indexed(len(buf), [b.local[k] for b in blocks]))
        elif k == 501:
            buf.extend(settings[k])
            for i, offset in enumerate((40, 104, 508)):
                struct.pack_into(">Q", buf, start + 8 + i * 12, start + offset)
        else:
            buf.extend(settings[k])
    struct.pack_into(">I", buf, 422, len(buf) - HEADER)
    pad_body(buf, source)
    check(len(buf) <= fpx_codec.LIMIT, "FPX 超出文件大小上限")
    return bytes(buf)


def _verify(data, blocks, provider, *, defer_encoding=False, source=None):
    prepared = Native(data, provider, defer_encoding=defer_encoding)
    # Only an existing record with identical words, drawing and flag can
    # carry over a read-only instruction. New copies must pass authoring checks.
    retained = Counter()
    if source is not None and source.profile == prepared.profile:
        retained.update(_record(net) for nets in source.networks for net in nets)
    for block in blocks:
        for record in block.records:
            grid = record[1]
            previous = b""
            if retained and retained[record]:
                previous = grid
                retained[record] -= 1
            fpx_motion.check_grid(prepared.profile, grid, previous=previous)
    check(_blocks(prepared) == blocks, "PB 名称、程序步、网格或局部记录回读不符")
    return prepared


def _encode(data, provider):
    if provider is not None:
        provider.check_header(data[:HEADER])
    transform = provider.transform if provider is not None else fpx_codec.transform
    return data[:HEADER] + transform(data[HEADER:], encode=True)


def _address_table(comments):
    check(isinstance(comments, dict) and len(comments) <= 4096, "io_comments 应为最多 4096 组地址和注释")
    entries = {}
    for key, value in comments.items():
        check(
            isinstance(key, str) and isinstance(value, str) and value.strip(),
            "I/O 地址和注释应为非空字符串",
        )
        address = bit_address(key)
        check(address not in entries, "I/O 注释地址重复")
        entries[address] = _labels([value, "", ""])
    return struct.pack(">I28x", len(entries)) + b"".join(
        struct.pack(">HHI", 65535, *key) + v for key, v in sorted(entries.items())
    )


def _prepare(spec, provider=None):
    """Build and verify the in-memory project without opening a file backend."""
    check(
        isinstance(spec, dict)
        and spec.keys()
        <= {"model", "programs", "io_comments", "aligned_padding", "serial_ports", "retention"},
        "只支持 model、programs、io_comments、serial_ports、retention 和 aligned_padding",
    )
    model = spec.get("model", "FP0R_C32CTT23")
    check(isinstance(model, str) and model in MODELS, "新建机型请选择 " + "、".join(MODELS))
    profile = MODELS[model]
    specs = spec.get("programs", [{"name": "PB1"}])
    check(
        isinstance(specs, list) and 1 <= len(specs) <= MAX_BLOCKS,
        "需要非空的 programs 列表，最多 1024 项",
    )
    blocks = []
    size = 0
    for item in specs:
        block = Block.new(item, allow_processes=True)
        size += sum(len(w) + len(g) + 36 for w, g, _ in block.records)
        check(size <= MAX_BUILD, "新建工程程序与网格总计最多 16 MiB")
        blocks.append(block)
    _check_blocks(blocks)
    comments = _address_table(spec.get("io_comments", {}))
    settings = defaults(profile)
    if "serial_ports" in spec:
        from .gr7_settings import configure

        settings[1], _ = configure(profile, settings[1], spec["serial_ports"])
    if "retention" in spec:
        from .gr7_settings import configure_retention

        settings[1], retention_report = configure_retention(profile, settings[1], spec["retention"])
    data = _assemble(profile, blocks, settings, comments)
    alignment = spec.get("aligned_padding", 16)
    check(type(alignment) is int and alignment in (0, 16), "aligned_padding 仅可选 0 或 16")
    if alignment == 0 and len(data) - HEADER - integer(data, 422, 4) == 16:
        data = data[:-16]
    prepared = _verify(data, blocks, provider)
    step_info = {}
    if any(set(row) & PROCESS_KEYS for p in specs for row in p.get("networks", [])):
        info = processes(prepared, view="process_issues", limit=1)
        check(
            not info["renumber_blockers"] and info["starts"] and info["ends"],
            f"步进区域须完整配对且启用，检查 SSTP、目标编号和 STPE {info['items']}",
        )
        step_info = {
            k: info[k]
            for k in (
                "processes",
                "entries",
                "transitions",
                "clears",
                "ends",
                "reachable",
                "transition_mode",
            )
        }
    if any(set(row) & fpx_calls.KEYS for p in specs for row in p.get("networks", [])):
        step_info["branches"] = fpx_calls.validate_project(prepared)
    check(prepared.data[prepared.comment_start : prepared.comment_end] == comments, "地址注释回读不符")
    # Bind the spec and all generated bytes except wall-clock fields.
    token = hash_json([spec, digest(data[:362] + data[416:])])
    report = dict(
        operation="create_gr7_project",
        model=model,
        profile_code=profile,
        plc=SAMPLES[profile],
        programs=prepared.programs,
        **step_info,
        networks=sum(len(b.records) for b in blocks),
        network_comments=sum(integer(b.local[62], 0, 4) for b in blocks),
        steps=sum(p["steps"] for p in prepared.programs),
        address_comments=len(prepared.comments),
        plan_sha256=token,
        bytes=len(data),
        compiled_by_mcp=False,
        requires_gr7_review=True,
        libraries={},
        saved=False,
        template_required=False,
        note="普通离线工程，使用机型默认设置，仅含指定的注释。需兼容的完整文件后端封装。请在 GR7 核对容量、执行顺序、地址与硬件配置。",
    )
    if "serial_ports" in spec:
        from .gr7_settings import typed

        report["serial_ports"] = typed(prepared)
    if "retention" in spec:
        report["retention"] = retention_report
    if "serial_ports" in spec or "retention" in spec:
        report["note"] = "已应用指定的系统设置，其他设置来自机型默认值。请在 GR7 核对。"
    return report, prepared, data


def plan(spec, *, provider=None, plan_sha256=None):
    report, prepared, data = _prepare(spec, provider)
    if plan_sha256 is None:
        return report, None
    check(report["plan_sha256"] == plan_sha256, "新建计划有变化，请重新 inspect_new_gr7_project")
    check(
        provider is None or provider.status()["backend"] != "records",
        "特定工程的离线记录不能用于从零创建工程",
    )
    p = Gr7File(_encode(data, provider), provider)
    check(p.native().data == prepared.data, "新建工程封装回读不符")
    return report | dict(saved=True, sha256=p.sha256), p


def export_spec(native, *, include_report=False):
    """Recreate a lossless authoring spec for a project with measured default sections.

    Do not silently omit translations, secondary settings, local tables or drawing data.
    """
    models = {code: name for name, code in MODELS.items()}
    check(native.profile in models, "机型尚无可独立重建的默认配置")
    programs = []
    for i, (block, nets) in enumerate(zip(_blocks(native), native.networks, strict=True)):
        notes = _notes(block.local[62], block.records)
        check(len(nets) <= 256, "单块超过当前整机新建网络上限")
        networks = []
        for j, net in enumerate(nets):
            if j in notes:
                definition = dict(comment=_strings(notes[j], 10, len(notes[j]))[0][0])
            else:
                definition = _definition(net, processes=True)
                check(definition is not None, f"PB{i + 1} 第 {j + 1} 网需要保留原布局")
            networks.append(definition)
        programs.append(dict(name=block.names[0], enabled=block.enabled, networks=networks))
    comments = {addr(*key): value[1][0] for key, value in native.comments.items()}
    spec = dict(model=models[native.profile], programs=programs, io_comments=comments)
    from .gr7_settings import exported

    spec.update(exported(native, defaults(native.profile)[1]))
    if native.padding_bytes == 0:
        spec["aligned_padding"] = 0
    preview, _ = plan(spec)
    # plan() binds the canonical spec and the complete regenerated, unwrapped file except timestamps.
    data = native.padded_data()
    expected = hash_json([spec, digest(data[:362] + data[416:])])
    check(expected == preview["plan_sha256"], "项目含默认配置外的元数据、布局或注释，不能无损导出")
    return (preview if include_report else {}) | dict(
        spec=spec, plan_sha256=expected, matching_except_timestamps=True
    )


def verify_file_roundtrip(file):
    """Repack the PB records with the original non-program sections. Never publish a file."""
    native = file.native()
    provider = native.provider
    backend = provider.status()["backend"] if provider is not None else "panasonic"
    check(backend != "records", "记录型后端不支持独立文件往返核验")
    blocks = _verification_records(native)
    settings = {k: native.data[a:b] for k, (a, b) in native.sections.items() if k not in VARIABLE}
    comments = native.data[native.comment_start : native.comment_end]
    rebuilt = _assemble(native.profile, blocks, settings, comments, native)
    # Normal saves change two timestamps. A no-op proof must preserve them too.
    rebuilt = rebuilt[:380] + native.data[380:416] + rebuilt[416:]
    check(rebuilt == native.padded_data(), "程序块重组未能精确保留原文件内容，停止往返核验")
    encoded = _encode(rebuilt, provider)
    check(encoded == file.binary, "全文件重编码结果不同")
    other = Gr7File(encoded, provider).native()
    check(
        _verification_records(other) == blocks and other.padded_data() == rebuilt,
        "重组文件再次读取不一致",
    )
    return dict(
        backend=backend,
        sha256=file.sha256,
        bytes=len(encoded),
        sections=len(native.sections),
        programs=len(blocks),
        opaque_pb_descriptors=[b.ordinal for b in blocks if isinstance(b, _PreservedPB)],
        read_only_reason=native.read_only_reason,
        padding_bytes=native.padding_bytes,
        exact_match=True,
        saved=False,
        ide_verified=False,
    )


def rebuild(native, blocks):
    native.require_known_flags()
    settings = {k: native.data[a:b] for k, (a, b) in native.sections.items() if k not in VARIABLE}
    comments = native.data[native.comment_start : native.comment_end]
    data = _assemble(native.profile, blocks, settings, comments, native)
    new = _verify(data, blocks, native.provider, defer_encoding=native.defer_encoding, source=native)
    before, after = native.snapshot(), new.snapshot()
    delta = {int(k) for k in before if before[k] != after[k]}
    check(delta and delta <= VARIABLE, "PB 没有变化或涉及额外分区")
    check(new.data[new.comment_start : new.comment_end] == comments, "地址注释表发生变化")
    binary = None if native.defer_encoding else _encode(data, native.provider)
    return binary, new


def edit_block(native, action, name, position=None, new_name=None, enabled=None, networks=None):
    """One operation, one validated PB order. Select existing PBs by original names or #n."""
    supplied = {
        k
        for k, v in dict(
            position=position, new_name=new_name, enabled=enabled, networks=networks
        ).items()
        if v is not None
    }
    options = {
        "add": {"position", "networks", "enabled"},
        "delete": set(),
        "move": {"position"},
        "rename": {"new_name"},
        "enable": {"enabled"},
        "clone": {"position", "new_name"},
    }
    check(
        isinstance(action, str) and action in options and supplied <= options[action],
        "未知 PB 操作或参数不适用于该操作",
    )
    check(isinstance(name, str), "需要 PB 名称")
    blocks = _blocks(native)
    check(enabled is None or type(enabled) is bool, "enabled 必须为布尔值")
    if position is not None:
        check(
            type(position) is int and 1 <= position <= len(blocks) + (action in ("add", "clone")),
            "PB 位置越界",
        )
    if action == "add":
        block = Block.new(
            dict(
                name=name,
                enabled=True if enabled is None else enabled,
                networks=[{}] if networks is None else networks,
            )
        )
        blocks.insert((position or len(blocks) + 1) - 1, block)
    else:
        i = native.index(name)
        block = blocks[i]
        if action == "delete":
            blocks.pop(i)
        elif action == "move":
            check(position is not None, "move 需要 position")
            blocks.insert(position - 1, blocks.pop(i))
        elif action == "enable":
            check(enabled is not None, "enable 需要 enabled")
            blocks[i] = replace(block, enabled=enabled)
        elif action == "rename":
            blocks[i] = block.renamed(new_name)
        elif action == "clone":
            # Keep copied outputs inactive until explicitly enabled.
            blocks.insert(
                (position or len(blocks) + 1) - 1, replace(block.renamed(new_name), enabled=False)
            )
    _check_blocks(blocks)
    binary, new = rebuild(native, blocks)
    return (
        binary,
        new,
        dict(
            action=action,
            pb=name,
            before=native.programs,
            after=new.programs,
            definitions=networks,
            note="PB 序号随执行顺序变化。复制块初始禁用，保留地址。请核对重复输出及跨块调用。",
        ),
    )
