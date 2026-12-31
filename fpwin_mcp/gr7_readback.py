"""Compare two already saved GR7 files. No active draft, IDE or hardware access."""

import time
from collections import Counter
from hashlib import sha256
from itertools import chain, zip_longest

from .fpx import CELL, addr
from .fpx_program import _record
from .fpx_project import _notes, _parts, _strings
from .gr7 import HEADER_SIZE, SAMPLES, native_comparison
from .manual import page
from .project import check, digest


def _section_digests(native):
    # Keep the displacement of each validated pointer. Both ends move together
    # when an earlier section grows. Clearing pointers would also erase changes
    # to PB boundaries inside otherwise opaque sections (60..63).
    data = bytearray(native.data)
    for pos, target in native.refs.items():
        data[pos : pos + 8] = (target - pos).to_bytes(8, "big", signed=True)
    view = memoryview(data)
    return {str(k): digest(view[start:end]) for k, (start, end) in native.sections.items()}


def _summary(project, native):
    # Compare the flat stream separately from network records. A split, join
    # or extra empty rung may leave this stream byte-identical.
    stream = sha256()
    for networks in native.networks:
        for net in networks:
            stream.update(net.words)
    unknown = [
        dict(pb=i, enable_flags=block["enable_flags"])
        for i, block in enumerate(native.programs, 1)
        if block["enabled"] is None
    ]
    return dict(
        sha256=project.sha256,
        profile_code=native.profile,
        sample_plc_hint=SAMPLES.get(native.profile),
        timestamps=project.header["timestamps"],
        programs=len(native.programs),
        networks=sum(map(len, native.networks)),
        steps=sum(p["steps"] for p in native.programs),
        unknown_enable_flags=len(unknown),
        first_unknown_enable=unknown[0] if unknown else None,
        address_comments=len(native.comments) + len(native.special_comments),
        word_stream_sha256=stream.hexdigest(),
    )


def _pb(block):
    if block is None:
        return None
    # Native.read_programs only collapses the pair when both bytes agree.
    enabled = block["enabled"]
    return dict(
        name=block["name"],
        names=block["names"],
        enabled=enabled,
        enable_flags=block["enable_flags"] if enabled is None else [int(enabled)] * 2,
    )


def _grid(net):
    # Bytes 2..9 repeat the cumulative PB step offset and the code length.
    # Exclude those, retain type, flags, row count and every cell.
    return None if net is None else net.image[:2] + net.image[10:]


def _net(net, word):
    if net is None:
        return None
    return dict(
        step_start=net.start,
        steps=net.count,
        word=net.words[word * 2 : word * 2 + 2].hex().upper()
        if word is not None and word < net.count
        else None,
        rows=int.from_bytes(net.image[10:12], "big"),
        marker=net.image[:2].hex(),
    )


def _first_byte(a, b):
    return next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))


def _network(pb, index, a, b):
    if a is not None and b is not None and a.words == b.words and a.image == b.image:
        return None
    left, right = _grid(a), _grid(b)
    missing = a is None or b is None
    boundaries = missing or a.count != b.count
    words = a.words if a is not None else b""
    other = b.words if b is not None else b""
    if not boundaries and words == other and left == right:
        return None
    offset = _first_byte(words, other) // 2 if words != other else None
    row = dict(
        kind="network",
        pb=pb,
        network=index,
        boundaries_changed=boundaries,
        words_changed=words != other,
        grid_changed=left != right,
        word_offset=offset,
        reference=_net(a, offset),
        readback=_net(b, offset),
    )
    if not missing and left != right:
        # Grid headers can differ without any cell difference.
        if left[4:] != right[4:]:
            cell = _first_byte(left[4:], right[4:]) // CELL.size
            row.update(first_cell=dict(row=cell // 10 + 1, column=cell % 10 + 1))
    return row


def _network_notes(data, networks):
    if data is None:
        return {}
    entries = _notes(data, [_record(net) for net in networks])
    return {i + 1: _strings(raw, 10, len(raw))[0] for i, raw in entries.items()}


def _comments(a, b):
    for special in (False, True):
        before, after = [(n.special_comments if special else n.comments) for n in (a, b)]
        for key in sorted(before.keys() | after.keys()):
            first = before[key][1] if key in before else None
            second = after[key][1] if key in after else None
            if first != second:
                group, value = key
                info = (
                    dict(tag=group)
                    if special
                    else dict(device=group, address=addr(group, value) or None)
                )
                yield dict(kind="address_comment", value=value, reference=first, readback=second, **info)


# Bound both working storage per PB and the total work of the optional second pass.
MAX_ALIGNMENT_PAIR = 65536
MAX_ALIGNMENT_NETWORKS = 131072
MAX_ALIGNMENT_BYTES = 64 * 1024 * 1024
SAMPLE_POSITIONS = 6


def _ordinal_index(keys):
    positions = {}
    for i, key in enumerate(keys, 1):
        positions.setdefault(key, []).append(i)
    return positions


def _reordered(pairs):
    """Mark both ends of every inversion without constructing a quadratic pair matrix."""
    result = set()
    maximum = 0
    for src, target in pairs:
        if target < maximum:
            result.add(src)
        maximum = max(maximum, target)
    minimum = float("inf")
    for src, target in reversed(pairs):
        if target > minimum:
            result.add(src)
        minimum = min(minimum, target)
    return result


def _pair_keys(left, right, level, emit, counts):
    # Preserve source order, then list groups present only on the readback side.
    a, b = _ordinal_index(left), _ordinal_index(right)
    pairs = []
    for key in chain(a, (k for k in b if k not in a)):
        src, dst = a.get(key, []), b.get(key, [])
        labels = dict(name_key=key) if level == "pb" else {}
        if key is None or len(src) > 1 or len(dst) > 1:
            emit(
                level + "_ambiguous",
                reference_count=len(src),
                readback_count=len(dst),
                reference_positions=src[:SAMPLE_POSITIONS],
                readback_positions=dst[:SAMPLE_POSITIONS],
                reason="duplicate" if key is not None else "unidentified",
                **labels,
            )
        elif not src:
            emit(level + "_readback_only", readback_position=dst[0], **labels)
        elif not dst:
            emit(level + "_reference_only", reference_position=src[0], **labels)
        else:
            pairs.append((src[0], dst[0]))
    counts[level + "_matched"] += len(pairs)
    moved = _reordered(pairs)
    # A single insertion can shift thousands of matches. Compact contiguous
    # runs and flag actual relative-order changes separately from renumbering.
    i = 0
    while i < len(pairs):
        old, new = pairs[i]
        reorder = old in moved
        if not reorder and old == new:
            i += 1
            continue
        j = i + 1
        while (
            j < len(pairs)
            and pairs[j] == (old + j - i, new + j - i)
            and ((old + j - i in moved) == reorder)
        ):
            j += 1
        emit(
            level + ("_reordered" if reorder else "_shifted"),
            reference_position=old,
            readback_position=new,
            length=j - i,
        )
        i = j
    return pairs


def _comment_keys(nets, notes):
    positions = {i for i, net in enumerate(nets, 1) if not net.count and net.image[:2] == b"\x01\x00"}
    if not positions:
        return {}
    try:
        comments = _network_notes(bytes(notes), nets)
    except ValueError:
        return None
    return comments if comments.keys() == positions else None


def _identities(nets, comments):
    # Reuse immutable program bytes. Equal words with different drawings are
    # still duplicate candidates, never resolved by their accidental position.
    for i, net in enumerate(nets, 1):
        if net.count:
            yield net.words
        elif net.image[:2] == b"\x01\x00":
            yield ("comment", tuple(comments[i])) if comments is not None else None
        else:
            yield ("empty", digest(_grid(net)))


def _note_views(native):
    start, end = native.sections[62]
    data = memoryview(native.data)
    return [data[x:y] for x, y in native.spans(start, len(native.programs), end)]


def _alignment(a, b, offset, limit):
    counts = Counter(
        {
            f"{level}_{kind}": 0
            for level in ("pb", "network")
            for kind in (
                "matched",
                "ambiguous",
                "reference_only",
                "readback_only",
                "reordered",
                "shifted",
            )
        }
    )
    counts.update(pb_metadata=0, network_grid_changed=0, skipped=0)
    items = []
    total = used = volume = 0
    first = None
    context = {}

    def emit(kind, **info):
        nonlocal total, first
        counts[kind] += info.get("length", 1)
        if total == 0 or offset <= total < offset + limit:
            row = dict(kind=kind, **context, **info)
            if kind.endswith("_only"):
                side = "reference" if kind.endswith("reference_only") else "readback"
                position = info[side + "_position"] - 1
                native = a if side == "reference" else b
                if kind.startswith("pb_"):
                    row[side] = _pb(native.programs[position])
                else:
                    row[side] = _net(native.networks[context[side + "_pb"] - 1][position], 0)
            if not total:
                first = row
            if offset <= total < offset + limit:
                items.append(row)
        total += 1

    names = ([p["name"].casefold() or None for p in native.programs] for native in (a, b))
    blocks = _pair_keys(*names, "pb", emit, counts)
    notes_a, notes_b = _note_views(a), _note_views(b)
    for old, new in blocks:
        left, right = a.programs[old - 1], b.programs[new - 1]
        context = dict(reference_pb=old, readback_pb=new, name=left["name"])
        if _pb(left) != _pb(right):
            emit("pb_metadata", reference=_pb(left), readback=_pb(right))
        x, y = a.networks[old - 1], b.networks[new - 1]
        amount = len(x) + len(y)
        raw_x, raw_y = notes_a[old - 1], notes_b[new - 1]
        if amount > MAX_ALIGNMENT_PAIR or amount + used > MAX_ALIGNMENT_NETWORKS:
            emit("skipped", reason="network_limit", networks=amount)
            continue
        size = len(raw_x) + len(raw_y) + sum(len(r.words) + len(r.image) for r in chain(x, y))
        if size + volume > MAX_ALIGNMENT_BYTES:
            emit("skipped", reason="byte_limit", networks=amount)
            continue
        used += amount
        volume += size
        labels_x, labels_y = _comment_keys(x, raw_x), _comment_keys(y, raw_y)
        # Opaque labels on either side cannot prove that a known comment vanished.
        if labels_x is None or labels_y is None:
            labels_x = labels_y = None
        pairs = _pair_keys(_identities(x, labels_x), _identities(y, labels_y), "network", emit, counts)
        for i, j in pairs:
            change = _network(old, i, x[i - 1], y[j - 1])
            if change:
                emit(
                    "network_grid_changed",
                    reference_position=i,
                    readback_position=j,
                    first_cell=change.get("first_cell"),
                    reference=change["reference"],
                    readback=change["readback"],
                )

    ambiguous = bool(counts["pb_ambiguous"] or counts["network_ambiguous"])
    return dict(
        advisory_only=True,
        method="unique_pb_name_and_network_words",
        complete=not counts["skipped"] and not ambiguous,
        ambiguous=ambiguous,
        budget_exhausted=bool(counts["skipped"]),
        limits=dict(
            networks_per_pair=MAX_ALIGNMENT_PAIR,
            networks=MAX_ALIGNMENT_NETWORKS,
            bytes=MAX_ALIGNMENT_BYTES,
            position_examples=SAMPLE_POSITIONS,
        ),
        networks_examined=used,
        bytes_examined=volume,
        counts=dict(counts),
        first_difference=first,
        total=total,
        items=items,
        next_offset=offset + limit if offset + limit < total else None,
        note="按唯一 PB 主名和块内唯一程序字对齐。仅在一侧出现也可能是改名或修改。歧义组不配对，换序记录表示相对次序发生改变，无法推断实际操作。",
    )


def _program_review(a, b, changed):
    """Compare the executable grids without hiding structural differences in the strict report."""
    from .fpx_parallel import EMPTY

    blank = CELL.pack(*EMPTY) * 10
    extras = []
    same = a.profile == b.profile and len(a.programs) == len(b.programs)
    for index, (before, after) in enumerate(zip(a.networks, b.networks, strict=False)):
        pb = a.programs[index]
        if pb["enabled"] is None or _pb(pb) != _pb(b.programs[index]):
            same = False
        if len(before) > len(after) or any(
            x.words != y.words or _grid(x) != _grid(y) for x, y in zip(before, after, strict=False)
        ):
            same = False
        for number, net in enumerate(after[len(before) :], len(before) + 1):
            if net.words or net.image[:2] != b"\x02\x00" or net.image[12:] != blank:
                same = False
            else:
                extras.append(dict(pb=index + 1, network=number))
    return dict(
        matching_pb_words_and_drawings=same,
        extra_trailing_blank_count=len(extras),
        extra_trailing_blanks=extras[:32],
        other_changed_sections=[x for x in changed if x not in (3, 40)],
        note="按原位置核对机型、PB 名称、启用状态、程序字和图形，仅容许读回件各块末尾追加标准单行空网。配置、注释与未知分区须另查，不代表可直接下载。",
    )


def _resaved(ws, reference_path, readback_path, original, wait_ms):
    """Wait for a stable independent file. An unchanged copy alone proves no IDE action."""
    from .gr7 import Gr7File
    from .workspace import read_file

    left, right = (ws._resolve(name) for name in (reference_path, readback_path))
    check(right != left and right.suffix.lower() == ".fpx", "重存验证需要独立的 .fpx 副本")
    deadline = time.monotonic() + wait_ms / 1000
    while True:
        check(ws._resolve(readback_path) == right, "等待期间重存路径已变化")
        try:
            if right.is_file() and right.stat().st_size:
                check(right.stat().st_nlink == 1 and not left.samefile(right), "重存验证要求独立文件")
                first = read_file(right)
                if digest(first) != original or time.monotonic() >= deadline:
                    time.sleep(0.15)
                    check(
                        ws._resolve(readback_path) == right and right.stat().st_nlink == 1,
                        "等待期间重存路径已变化",
                    )
                    if first == read_file(right):
                        try:
                            candidate = Gr7File(first, ws.fpx_provider)
                            candidate.native()
                        except ValueError:
                            if time.monotonic() >= deadline:
                                raise
                        else:
                            check(
                                ws._resolve(reference_path) == left
                                and digest(read_file(left)) == original,
                                "重存期间原文件已变化，请重新建立基准",
                            )
                            return candidate
        except (FileNotFoundError, PermissionError):
            pass
        remaining = deadline - time.monotonic()
        check(remaining > 0, "尚未取得稳定的重存文件，可在 GR7 保存后重新核对")
        time.sleep(min(0.2, remaining))


def compare(
    ws,
    reference_path,
    readback_path,
    offset=0,
    limit=100,
    alignment_offset=None,
    *,
    resave_sha256=None,
    wait_ms=0,
):
    """Report positional differences without changing the loaded project or claiming provenance."""
    check(type(offset) is int and type(limit) is int, "offset 和 limit 须为整数")
    page((), offset, limit)
    if alignment_offset is not None:
        check(type(alignment_offset) is int and alignment_offset >= 0, "alignment_offset 须为非负整数")
    reference = ws.read(reference_path, gr7=True)
    check(type(wait_ms) is int and 0 <= wait_ms <= 30000, "wait_ms 范围为 0..30000")
    if resave_sha256 is not None:
        check(reference.sha256 == resave_sha256, "重存基准摘要已变化")
        readback = _resaved(ws, reference_path, readback_path, resave_sha256, wait_ms)
        report = _compare_files(reference, readback, offset, limit, alignment_offset)
        if report["same_binary"]:
            status = "unchanged_copy"
        elif not report["same_except_timestamps"]:
            status = "content_changed"
        elif report["same_timestamp_bytes"]:
            status = "wrapper_only"
        else:
            status = "timestamps_only"
        report["resave"] = dict(
            status=status,
            stable=True,
            reference_preserved=True,
            ide_execution_verified=False,
            note="比较文件证据。副本相同无法证明重存，时间改变也不能证明由哪款软件写入。",
        )
        return report
    check(not wait_ms, "等待重存需要 resave_sha256 基准摘要")
    readback = ws.read(readback_path, gr7=True)
    return _compare_files(reference, readback, offset, limit, alignment_offset)


def _compare_files(reference, readback, offset=0, limit=100, alignment_offset=None):
    """Compare the same validated bytes used for archiving, without reopening caller paths."""
    a, b = reference.native(), readback.native()
    summaries = _summary(reference, a), _summary(readback, b)
    snap_a, snap_b = _section_digests(a), _section_digests(b)
    sections = native_comparison(snap_a, snap_b, a.comment_digest(), b.comment_digest())
    changed = sections["changed_sections"]
    counts = Counter(
        pb=0,
        pb_order_changed=0,
        enable_flags_changed=0,
        network=0,
        boundaries_changed=0,
        words_changed=0,
        grid_changed=0,
        address_comment=0,
        network_comment=0,
        opaque_network_comments=0,
        section=0,
    )
    items = []
    total = 0
    first = program = None

    def add(row):
        nonlocal total, first, program
        if first is None:
            first = row
        if row["kind"] == "network":
            for key in ("boundaries_changed", "words_changed", "grid_changed"):
                counts[key] += int(row[key])
            if program is None and (row["words_changed"] or row["boundaries_changed"]):
                program = row
        if offset <= total < offset + limit:
            items.append(row)
        total += 1
        counts[row["kind"]] += 1

    if a.profile != b.profile:
        add(dict(kind="profile", reference=a.profile, readback=b.profile))
    notes_a, notes_b = (_parts(a, 62), _parts(b, 62)) if 62 in changed else ([], [])
    for i, (before, after) in enumerate(zip_longest(a.programs, b.programs)):
        left, right = _pb(before), _pb(after)
        if left != right:
            order = not left or not right or left["name"] != right["name"]
            flags = not left or not right or left["enable_flags"] != right["enable_flags"]
            counts["pb_order_changed"] += int(order)
            counts["enable_flags_changed"] += int(flags)
            add(
                dict(
                    kind="pb",
                    pb=i + 1,
                    name_or_position_changed=order,
                    enable_flags_changed=flags,
                    reference=left,
                    readback=right,
                )
            )
        x = a.networks[i] if before else ()
        y = b.networks[i] if after else ()
        for n, (src, dst) in enumerate(zip_longest(x, y), 1):
            row = _network(i + 1, n, src, dst)
            if row:
                add(row)
        raw_a = notes_a[i] if i < len(notes_a) else None
        raw_b = notes_b[i] if i < len(notes_b) else None
        if raw_a != raw_b:
            try:
                old, new = _network_notes(raw_a, x), _network_notes(raw_b, y)
            except ValueError:
                # Never interpret a table of an unknown variant as an empty table.
                add(
                    dict(
                        kind="opaque_network_comments",
                        pb=i + 1,
                        reference=digest(raw_a) if raw_a is not None else None,
                        readback=digest(raw_b) if raw_b is not None else None,
                    )
                )
            else:
                for number in sorted(old.keys() | new.keys()):
                    if old.get(number) != new.get(number):
                        add(
                            dict(
                                kind="network_comment",
                                pb=i + 1,
                                network=number,
                                reference=old.get(number),
                                readback=new.get(number),
                            )
                        )
    if not sections["same_address_comments"]:
        for comment in _comments(a, b):
            add(comment)
    for number in changed:
        add(
            dict(
                kind="section",
                section=number,
                reference=snap_a.get(str(number)),
                readback=snap_b.get(str(number)),
            )
        )
    # Two legal empty timestamp encodings normalize to None. Compare the slots
    # separately from the rest of the header and the entire stored payload.
    left, right = reference.binary, readback.binary
    same_times = reference.header["timestamps"] == readback.header["timestamps"]
    same_time_bytes = left[362:416] == right[362:416]
    same_except_times = (
        left[:362] == right[:362]
        and left[416:HEADER_SIZE] == right[416:HEADER_SIZE]
        and reference.header["payload_sha256"] == readback.header["payload_sha256"]
    )
    if not same_time_bytes:
        add(
            dict(
                kind="timestamps",
                reference=reference.header["timestamps"],
                readback=readback.header["timestamps"],
            )
        )
    if a.padding_bytes != b.padding_bytes:
        add(dict(kind="padding", reference=a.padding_bytes, readback=b.padding_bytes))
    if not same_except_times and total == counts["timestamps"]:
        add(dict(kind="file_bytes", reference=reference.sha256, readback=readback.sha256))
    from .gr7_settings import readback_delta

    return dict(
        mode="gr7_readback",
        system_register_changes=readback_delta(a, b),
        program_review=_program_review(a, b, changed),
        **(
            {"alignment": _alignment(a, b, alignment_offset, limit)}
            if alignment_offset is not None
            else {}
        ),
        reference=summaries[0],
        readback=summaries[1],
        same_binary=reference.sha256 == readback.sha256,
        same_profile=a.profile == b.profile,
        same_timestamps=same_times,
        same_timestamp_bytes=same_time_bytes,
        same_except_timestamps=same_except_times,
        same_pb_order=not counts["pb_order_changed"],
        same_enable_flags=not counts["enable_flags_changed"],
        same_word_stream=summaries[0]["word_stream_sha256"] == summaries[1]["word_stream_sha256"],
        same_network_boundaries=not counts["boundaries_changed"],
        same_program_words=program is None,
        same_grids=not counts["grid_changed"],
        same_program_sections=sections["same_program"],
        same_address_comments=sections["same_address_comments"],
        same_network_comment_section=sections["same_network_comment_section"],
        same_network_comments=False
        if counts["network_comment"]
        else None
        if counts["opaque_network_comments"]
        else True,
        changed_sections=changed,
        first_difference=first,
        first_program_difference=program,
        counts=dict(counts),
        total=total,
        items=items,
        next_offset=offset + limit if offset + limit < total else None,
        hardware_access=False,
        live_verified=False,
        provenance_verified=False,
        restore_verified=False,
        note="仅按 PB 及网络位置比较两份本地文件。程序字含分界，网格另比。分区行与明细行可重叠。原始启用标志相同不代表已理解其含义。无法证明文件来源、与在线 PLC 等价或可恢复。",
    )
