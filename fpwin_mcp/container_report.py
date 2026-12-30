"""Read-only Pro7 diagnostics. Opt-in text uses typed fields, never a raw dump of the project."""

import re
from collections import Counter

from .catalog import HEADER, Catalog
from .project import check, digest, uint
from .slots import PAGE, USED

_NAMES = (b"SCOBJ_TAB", b"SCDECL_TAB", b"SCCONT_TAB", b"SCCOM_TAB", b"SCCRL_TAB")


def _strings(data, cat, directory):
    """Only name confirmed records. Do not decode freed slots, file paths or compressed payloads."""
    preamble = data[: min(r["directory_offset"] for r in directory)]
    for hit in re.finditer(
        rb"(SC!VERS|Pro!Vers:|PLC!Type:)\0{1,3}([A-Za-z0-9 ._(),+-]{1,128})\0", preamble
    ):
        yield dict(
            kind=hit[1].decode("ascii"),
            encoding="ascii",
            value=hit[2].decode("ascii"),
            byte_offset=hit.start(2),
            byte_length=len(hit[2]),
        )
    for row in directory:
        if row["name_matches"]:
            yield dict(
                kind="table",
                table_id=row["table_id"],
                value=row["expected_name"],
                encoding="ascii",
                byte_offset=row["directory_offset"] + 18,
                byte_length=len(row["expected_name"]),
            )
    # Catalog already checked the chain, all record spans and live keys against its index.
    pos = uint(data, cat.meta[2] + 16)
    while pos:
        at, pos = pos, uint(data, pos + 14)
        if data[at : at + 2] != USED or uint(data, at + 6) < 27:
            continue
        payload = at + 18
        length = uint(data, payload + 23) * 2
        if not 0 < length <= 512 or length + 27 > uint(data, at + 6):
            continue
        start = payload + 27
        try:
            value = data[start : start + length].decode("utf-16le")
        except UnicodeDecodeError:
            continue
        if value.strip() and re.fullmatch(r"[\w .()+,%\-]+", value):
            yield dict(
                kind="object",
                id=uint(data, payload),
                parent_id=uint(data, payload + 4),
                type_code=uint(data, payload + 8),
                encoding="utf-16le",
                value=value,
                byte_offset=start,
                byte_length=length,
            )


def report(data, offset=0, limit=100, *, strings=False, query=""):
    check(offset >= 0 and 1 <= limit <= 500, "offset 从 0 开始，limit 为 1..500")
    check(len(data) >= 16, "容器头截断")
    size, used, page = uint(data) + 1, uint(data, 8) + 1, uint(data, 12)
    issues = []
    if size != len(data):
        issues.append("file_length")
    if page != PAGE or len(data) % PAGE:
        issues.append("page_alignment")
    if not 16 <= used <= len(data):
        issues.append("used_length")
    rows = []
    for hit in re.finditer(re.escape(HEADER), data):
        start = hit.start() + 18
        meta = start + 255
        if meta + 128 > len(data):
            issues.append("short_directory")
            break
        table = uint(data, meta + 76)
        if not 2 <= table <= 11:
            continue
        check(len(rows) < 128, "表目录记录数量异常")
        name = _NAMES[table // 2 - 1] + (b".idx" if table % 2 else b".dat")
        valid = data.startswith(name + b" ", start)
        if not valid:
            issues.append("table_name")
        root, first = uint(data, meta + 28), uint(data, meta + 72)
        if any(x and not 18 <= x < min(len(data), used) for x in (first, root)):
            issues.append("index_offset")
        rows.append(
            dict(
                table_id=table,
                expected_name=name.decode("ascii"),
                name_matches=valid,
                directory_offset=hit.start(),
                index_root=root,
                first_leaf=first,
                chain_head=uint(data, meta + 16),
                index_entries=uint(data, meta + 24),
            )
        )
    count = Counter(r["table_id"] for r in rows)
    if any(count[t] != 1 for t in range(2, 8)):
        issues.append("core_directory")
    check(rows or data[12:16] == PAGE.to_bytes(4, "little") and b"SC!VERS" in data, "未识别 Pro7 表目录")
    verified = {}
    cat = None
    if not issues:
        try:
            cat = Catalog(data)
            for i in (2, 4, 6):
                verified[_NAMES[i // 2 - 1].decode()] = dict(
                    active=len(cat.rows.get(i + 1, ())), free=len(cat.rows.get(i, ()))
                )
        except (ValueError, IndexError, KeyError):
            issues.append("unverified_core_index")
    if strings:
        check(
            cat is not None and not issues, "字符串诊断需要已核对的 Pro7 目录和索引，请先查看 container"
        )
        check(isinstance(query, str) and len(query) <= 256, "字符串筛选最长 256 个字符")
        selected, total = [], 0
        needle = query.casefold()
        for item in _strings(data, cat, rows):
            if needle not in item["value"].casefold():
                continue
            if offset <= total < offset + limit:
                selected.append(item)
            total += 1
        return dict(
            scope="pro_container_strings",
            inspection_only=True,
            sha256=digest(data),
            header_hex=data[:16].hex(),
            total=total,
            items=selected,
            next_offset=offset + limit if offset + limit < total else None,
            note="仅列出可识别的版本、PLC、目录表及活动对象名称。偏移和长度均以字节计。",
        )
    return dict(
        scope="pro_container",
        inspection_only=True,
        sha256=digest(data),
        file_bytes=len(data),
        declared_bytes=size,
        used_bytes=used,
        page_bytes=page,
        tail_bytes=len(data) - used if used <= len(data) else None,
        verified_indexes=verified,
        issues=sorted(set(issues)),
        total=len(rows),
        items=rows[offset : offset + limit],
        next_offset=offset + limit if offset + limit < len(rows) else None,
        note="只核对对象、声明、正文三组索引。未验证的布局不代表损坏。",
    )
