"""Read-only checks for direct GR7 definitions, timer drawings and references."""

import re
from collections import Counter, defaultdict

from .fpx import CELL
from .fpx_instructions import TIMERS, _record, decode
from .fpx_parallel import CONTACTS
from .manual import page
from .project import check

TIMER_OPS = {label for label, _ in TIMERS.values()}
GROUPS = {
    **dict.fromkeys(TIMER_OPS, "timer"),
    "OT": "coil",
    "ALT": "coil",
    "SUB": "SUB",
    "LBL": "LBL",
    "SSTP": "SSTP",
}


def _site(pb, network, op):
    return dict(
        pb=pb,
        network=network,
        step=op["step"],
        row=op.get("row"),
        column=op.get("column"),
        mnemonic=op["mnemonic"],
        operands=op["operands"],
        words=op["words"][:8],
    )


def _timer_drawings(net, pb, number, enabled, ops, drawings, issues):
    """Keep discrepant timer anchors visible even if decode downgraded them to raw."""
    cells = list(CELL.iter_unpack(net.image[12:]))
    verified = {(op["row"], op["column"]) for op in ops if op["mnemonic"] in TIMER_OPS}
    for i, cell in enumerate(cells):
        v, kind, _, device, _, _, layout, size, offset = cell
        if kind != 11 or device not in TIMERS or layout != 0x1211:
            continue
        row, column = i // 10 + 1, i % 10 + 1
        if (row, column) in verified:
            continue
        address = f"T{v}"
        site = dict(pb=pb, network=number, row=row, column=column, mnemonic=TIMERS[device][0])
        if enabled is not True or not net.count:
            reason = "unknown_pb" if enabled is None else "disabled_pb" if not enabled else "zero_steps"
            drawings[address].append(site | dict(reason=reason))
            continue
        group = cells[i : i + 2]
        expected = _record(group) if len(group) == 2 and column < 10 else None
        valid = offset < net.count and 0 < size <= net.count - offset
        words = (
            [net.words[2 * j : 2 * j + 2].hex().upper() for j in range(offset, offset + min(size, 8))]
            if valid
            else []
        )
        issue = dict(
            kind="timer_encoding_mismatch",
            address=address,
            **site,
            step=net.start + offset if valid else None,
            words=words,
            expected_words=[f"{word:04X}" for word in expected] if expected else None,
        )
        if 256 <= v < 1024 and device == 3 and words[:1] == ["F8F9"]:
            issue["missing_page"] = True
            # Do not infer T0 just from an absent bank. Verify the entire alternative record.
            if len(words) == size == 4 and words[1].startswith("FA") and len(group) == 2:
                low = int(words[1][2:], 16)
                if _record([(low, *cell[1:]), group[1]], [int(w, 16) for w in words]):
                    issue["unpaged_candidate"] = f"T{low}"
        issues.append(issue)


def audit(native, timers=None, offset=0, limit=50):
    """PB and network numbers are one based. Steps are PB-relative word offsets."""
    selected = [] if timers is None else timers
    check(
        isinstance(selected, list)
        and len(selected) <= 16
        and all(
            isinstance(t, str) and re.fullmatch(r"T(0|[1-9][0-9]{0,3})", t) and int(t[1:]) < 1024
            for t in selected
        ),
        "audit_timers 最多 16 个直接地址 T0..T1023",
    )
    check(
        type(offset) is int and type(limit) is int and offset >= 0 and 1 <= limit <= 100,
        "audit_offset 从 0 开始，audit_limit 为 1..100",
    )
    definitions = defaultdict(list)
    contacts = defaultdict(list)
    drawings = defaultdict(list)
    terminals = defaultdict(list)
    modes, edges, sources = Counter(), Counter(), Counter()
    disabled, unknown, issues = [], [], []
    for pb, (program, block) in enumerate(zip(native.programs, native.networks, strict=True), 1):
        enabled = program["enabled"]
        if enabled is None:
            unknown.append(pb)
        elif not enabled:
            disabled.append(pb)
        for number, net in enumerate(block, 1):
            ops = decode(net) if enabled is True and net.count else []
            _timer_drawings(net, pb, number, enabled, ops, drawings, issues)
            for op in ops:
                sources[op["source"]] += 1
                name = op["mnemonic"]
                if not name:
                    continue
                if name in ("DF", "DF/") or name.endswith(("↑", "↓")):
                    edges[name] += 1
                args = op["operands"]
                if name in GROUPS and args:
                    site = _site(pb, number, op)
                    definitions[GROUPS[name], args[0]].append(site)
                    if name in TIMER_OPS:
                        modes[name] += 1
                        if site["column"] == 9:
                            terminals[pb, number].append(site)
                elif name in CONTACTS and args and re.fullmatch(r"T[0-9]+", args[0]):
                    contacts[args[0]].append(_site(pb, number, op))

    duplicates = dict.fromkeys(GROUPS.values(), 0)
    for (group, address), sites in definitions.items():
        if len(sites) > 1:
            duplicates[group] += 1
            issues.append(
                dict(
                    kind="duplicate_definition",
                    group=group,
                    address=address,
                    count=len(sites),
                    sites=sites[:8],
                )
            )
    for address, refs in contacts.items():
        for ref in refs:
            previous = terminals.get((ref["pb"], ref["network"] - 1), [])
            unused = (
                previous[0]
                if len(previous) == 1 and previous[0]["operands"][0] not in contacts
                else None
            )
            missing = ("timer", address) not in definitions
            if missing or unused:
                item = dict(
                    kind="no_active_definition" if missing else "check_adjacent_timer",
                    address=address,
                    contact=ref,
                )
                if unused:
                    item["nearby_unused_timer"] = unused
                if drawings.get(address):
                    item["drawing_sites"] = drawings[address][:8]
                issues.append(item)
    counts = Counter()
    for (group, _), sites in definitions.items():
        counts[group] += len(sites)
    return dict(
        scope="按启用 PB 核对直接定义和 T 触点。PB、网络从 1 起，step 是块内从 0 起的程序字偏移。相邻网提示需核对工艺。未证明运行路径、间接寻址或整机可下装。",
        disabled_pbs=disabled,
        unknown_pbs=unknown,
        instruction_sources=dict(sources),
        definition_counts={group: counts[group] for group in duplicates},
        duplicate_groups=duplicates,
        timer_modes=dict(modes),
        drawing_only_timers=sum(map(len, drawings.values())),
        edge_instructions=sum(edges.values()),
        edge_modes=dict(edges),
        issue_counts=dict(Counter(i["kind"] for i in issues)),
        issues=page(issues, offset, limit),
        hold_for_review=bool(issues or unknown or sources["raw"]),
        timer_crossrefs={
            t: dict(
                definitions=page(definitions.get(("timer", t), []), offset, limit),
                contacts=page(contacts.get(t, []), offset, limit),
                drawings=page(drawings.get(t, []), offset, limit),
            )
            for t in selected
        },
    )
