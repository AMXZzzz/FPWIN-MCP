"""Recover two observed single-record writer defects against an intact sibling .pro."""

import struct
from types import SimpleNamespace

from .analysis import hash_json
from .asc import clean
from .pro_diagnostics import diagnose
from .project import (
    CONTENT_PAGE,
    Project,
    Record,
    body_span,
    check,
    digest,
    network_type,
    networks,
    uint,
)
from .workspace import Workspace, sha


def _segments(source):
    """Separate embedded ST from every byte of the surrounding drawing and metadata."""
    fixed, fragments, pos = [], {}, 0
    for index, net in enumerate(networks(source), 1):
        if network_type(net[0]) != "ST":
            continue
        start, end = body_span(net[0])
        fixed.append(source[pos : net.start() + start])
        pos = net.start() + end
        fragments[index] = source[net.start() + start : pos]
    return fixed + [source[pos:]], fragments


def _source(project, entry, record, codes):
    data = record.data
    marker = struct.unpack_from("<i", data, 8)[0]
    # Known variant counts one extra byte. Never infer the size of a multipart chain.
    check(
        len(data) < CONTENT_PAGE and marker == 12 - len(data) - int("body_length_marker" in codes),
        "正文长度标记不属于已核对的格式",
    )
    payload = record.unpack(16)
    key = entry["id"]
    language = entry["language"]
    if language == "ST":
        if "st_length_prefix_or_trailer" not in codes:
            check(
                len(payload) >= 5
                and len(payload) == 5 + uint(payload) * 2
                and payload[-1:] == project.content(entry["body_id"])[-1:],
                "ST 尾字节或字符数异常",
            )
            payload = payload[4:-1]
    else:
        check(language == "LD" and codes == {"body_length_marker"}, "只支持 ST 或带内嵌 ST 的 LD")
        if len(payload) % 2:
            check(payload[-1:] == project.ladder_suffixes.get(key), "梯形图尾字节不符")
            payload = payload[:-1]
    check(len(payload) % 2 == 0, "正文不是完整的 UTF-16LE")
    text = payload.decode("utf-16le")
    check(
        text.strip()
        and not text.startswith(("\ufeff", "\ufffe"))
        and not any(ord(c) < 32 and c not in "\t\r\n" for c in text),
        "正文含未知控制字符或为空",
    )
    original = project.sources[key]
    changed = []
    if language == "LD":
        baseline, old = _segments(original)
        fixed, updated = _segments(text)
        check(
            old and fixed == baseline and old.keys() == updated.keys(),
            "内嵌 ST 以外的梯形图结构或内容有变化",
        )
        for index, code in updated.items():
            if code != old[index]:
                check(code.strip(), "内嵌 ST 为空")
                clean(code, True)
                changed.append(index)
    else:
        clean(text, True)
    return text, changed


def _recover(project, data):
    check(isinstance(project, Project), "参考工程必须为可读的原版 .pro")
    original = project.binary
    check(len(data) == len(original), "需同一原版 .pro，文件大小必须一致")
    diagnostic = diagnose(data, limit=500)
    check(
        diagnostic["status"] == "incompatible_body"
        and not diagnostic["container_issues"]
        and not diagnostic.get("record_error")
        and diagnostic["next_offset"] is None,
        "仅支持目录完整、已定位到单记录正文异常的工程",
    )
    grouped = {}
    for issue in diagnostic["items"]:
        check(
            issue["code"] in ("body_length_marker", "st_length_prefix_or_trailer"),
            "存在不支持修复的正文错误",
        )
        grouped.setdefault(issue["offset"], set()).add(issue["code"])
    entries = {
        project.contents[row["body_id"]].offset: row
        for row in project.entries.values()
        if row.get("editable")
        and row.get("body_id") in project.contents
        and row["id"] in project.sources
    }
    pos = 0
    changes = {}
    records = []
    for offset, codes in sorted(grouped.items()):
        entry = entries.get(offset)
        check(entry, "参考工程未找到同位置的可编辑本体")
        block = project.contents[entry["body_id"]]
        check(
            not block.parts
            and pos <= offset
            and data[pos : offset + 6] == original[pos : offset + 6]
            and data[offset + 10 : offset + 26] == original[offset + 10 : offset + 26],
            "参考工程目录、记录位置、标识或其他内容不一致",
        )
        used = uint(data, offset + 6)
        check(16 < used <= block.capacity - 18, "正文超出原记录容量")
        end = offset + 18 + used
        pos = offset + block.capacity
        check(data[end:pos] == original[end:pos] or not any(data[end:pos]), "记录剩余区域包含未知修改")
        record = Record(offset, block.capacity, data[offset + 18 : end])
        text, affected = _source(project, entry, record, codes)
        key = entry["id"]
        before = project.sources[key]
        if text != before:
            changes[key] = text
        records.append(
            dict(
                body_id=entry["body_id"],
                name=entry["name"],
                language=entry["language"],
                offset=offset,
                codes=sorted(codes),
                networks=affected,
                source_changed=text != before,
                reference_text_sha256=sha(before),
                recovered_text_sha256=sha(text),
            )
        )
    check(records and data[pos:] == original[pos:], "异常正文之外还有其他修改，不能自动恢复")
    # Render from the known-good project. No pointers or metadata from the broken copy survive.
    binary = project.render(changes)
    project.verify(binary, changes)
    check(diagnose(binary)["status"] == "readable", "候选工程未通过结构复核")
    return type(project)(binary), records


def repair(ws, path, reference_path, *, save=None):
    check(path and reference_path, "请指定异常工程与写入前正常原件")
    if save is not None:
        ws._writable()
    ref = Workspace(ws.roots, ws.output, read_only=ws.read_only)
    check(ref._resolve(reference_path).suffix.lower() == ".pro", "参考文件须为 .pro")
    ref.load(reference_path)
    check(all(ref.libs.values()), "参考工程的配套库缺失")
    damaged_path = ref._resolve(path)
    data = ref.pro_bytes(damaged_path)
    candidate, records = _recover(ref.opened, data)
    info = dict(
        operation="pro7_repair",
        source_sha256=digest(data),
        reference_sha256=ref.opened.sha256,
        sha256=candidate.sha256,
        libraries=ref.libs,
        records=records,
        changed=[r["body_id"] for r in records if r["source_changed"]],
        ide_verified=False,
        requires_full_compile=True,
        hardware_access=False,
    )
    info["plan_sha256"] = hash_json(info)
    if save is None:
        return info | dict(saved=False)
    name, token = save
    check(token == info["plan_sha256"], "修复计划已变化，请重新检查")
    return ref._publish(
        name,
        candidate,
        info | dict(saved=True),
        dependency=(damaged_path, SimpleNamespace(sha256=info["source_sha256"]), {}),
    )
