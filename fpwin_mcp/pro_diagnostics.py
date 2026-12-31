"""Explain rejected .pro files without relaxing the project's parser or enabling edits."""

import struct
import zlib

from .container_report import report
from .project import CONTENT_PAGE, Record, check, digest, string, uint
from .structure import StructureProject

_ERRORS = (ValueError, IndexError, KeyError, struct.error, zlib.error, OverflowError)


def _chain(data, start):
    # Called only after catalog verification, never search for signatures inside compressed bytes.
    while start:
        check(0 < start <= len(data) - 18, "记录地址越界")
        size, used, _, previous = struct.unpack_from("<IIII", data, start + 2)
        check(previous < start and used <= size - 18 and start + size <= len(data), "记录链不完整")
        if data[start : start + 2] == b"\xfa\xfa":
            yield Record(start, size, data[start + 18 : start + 18 + used])
        start = previous


def _body_issues(data, tables):
    heads = {r["table_id"]: r["chain_head"] for r in tables}
    names = {}
    for row in _chain(data, heads[2]):
        raw = row.data
        if len(raw) >= 27:
            names[uint(raw)] = (string(raw, 23)[0], uint(raw, 4), uint(raw, 8))
    for row in _chain(data, heads[6]):
        raw = row.data
        if len(raw) < 18 or uint(raw, 4):
            continue
        key = uint(raw)
        if key not in names:
            continue
        name, parent, kind = names[key]
        if names.get(parent, (None, None, None))[2] not in (15, 16, 17):
            continue
        context = dict(
            body_id=key, name=name, owner_id=parent, owner=names[parent][0], offset=row.offset
        )
        marker = struct.unpack_from("<i", raw, 8)[0]
        if len(raw) == CONTENT_PAGE and marker < 12 - CONTENT_PAGE:
            continue  # multi-part records are checked by the main parser
        expected = 12 - len(raw)
        if marker != expected:
            yield context | dict(
                code="body_length_marker",
                field_offset=row.offset + 26,
                actual=marker,
                expected=expected,
                record_bytes=len(raw),
            )
        if kind != 26:
            continue
        try:
            payload = row.unpack(16)
        except _ERRORS as exc:
            yield context | dict(code="body_decompression", detail=str(exc))
            continue
        count = uint(payload) if len(payload) >= 4 else None
        if count is None or 4 + count * 2 + 1 != len(payload):
            yield context | dict(
                code="st_length_prefix_or_trailer",
                declared_chars=count,
                actual_bytes=len(payload),
                expected_bytes=5 + 2 * count if count is not None else None,
            )


def diagnose(data, offset=0, limit=100):
    check(offset >= 0 and 1 <= limit <= 500, "offset 从 0 开始，limit 为 1..500")
    info = dict(sha256=digest(data), file_bytes=len(data), inspection_only=True, ide_verified=False)
    try:
        container = report(data, limit=128)
        info.update(container_issues=container["issues"], verified_indexes=container["verified_indexes"])
    except _ERRORS as exc:
        info.update(container_issues=["container_unrecognized"], container_error=str(exc))
    rows = []
    try:
        p = StructureProject(data)
        info.update(structure_readable=True, version=p.version, plc=p.plc, objects=len(p.objects))
    except _ERRORS as exc:
        info.update(structure_readable=False, parser_error=str(exc))
        if not info["container_issues"]:
            try:
                rows = list(_body_issues(data, container["items"]))
            except _ERRORS as err:
                info["record_error"] = str(err)
    info["status"] = (
        "readable"
        if info["structure_readable"] and not info["container_issues"]
        else "incompatible_body"
        if rows
        else "needs_review"
    )
    return info | dict(
        total=len(rows),
        items=rows[offset : offset + limit],
        next_offset=offset + limit if offset + limit < len(rows) else None,
        note="仅核对可识别的目录和正文格式。不能判断写入工具来源或原厂兼容性。保留原件，在目标 IDE 用副本重存并编译核对。",
    )
