"""Summarize a saved Pro7 compile pane. A text log cannot attest to a particular binary."""

from __future__ import annotations

import codecs
import re

from .project import check, digest

DEFAULT_LOG = "FPWIN_Pro7_编译记录.txt"
PROJECT = re.compile(r"<(?:项目|Project)>", re.I)
STEPS = re.compile(r"<ROM_Download (?:程序代码|Program code) \(([0-9]{1,9}) (?:步|steps?)\)>", re.I)
BODY = re.compile(r"<([^<>:\r\n]{1,255}):\s*(?:本体|body)>", re.I)


def _decode(data):
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gb18030")


def summarize(data, project, older):
    lines = [s.strip() for s in _decode(data).splitlines() if s.strip()]
    check(len(lines) >= 3 and PROJECT.fullmatch(lines[0]), "请提供从项目标题开始的 Pro7 编译记录")
    check(sum(1 for s in lines if PROJECT.fullmatch(s)) == 1, "请单独保存一次编译的记录")
    errors = re.fullmatch(r"([0-9]{1,7})\s*(?:错误|errors?|error\(s\))", lines[-2], re.I)
    warnings = re.fullmatch(r"([0-9]{1,7})\s*(?:警告|warnings?|warning\(s\))", lines[-1], re.I)
    check(errors and warnings, "缺少完整的错误和警告统计")
    check(
        not any(re.fullmatch(r"[0-9]+\s*(?:错误|errors?|error\(s\))", s, re.I) for s in lines[:-2]),
        "发现多次编译的统计",
    )
    errors, warnings = int(errors[1]), int(warnings[1])
    steps = STEPS.fullmatch(lines[-3])
    steps = int(steps[1]) if steps else None
    # The log may contain untrusted text. Return counts only.
    seen = {m[1].strip().casefold() for s in lines if (m := BODY.fullmatch(s))}
    known = {
        project.entries[k]["name"].casefold()
        for k in set(project.sources) | set(getattr(project, "charts", {}))
    }
    unmatched = len(seen - known)
    if errors:
        status = "errors"
    elif not steps:
        status = "no_code_summary"
    else:
        status = "warnings" if warnings else "no_errors_reported"
    return dict(
        reported_status=status,
        errors=errors,
        warnings=warnings,
        steps=steps,
        named_bodies=len(seen),
        matched_bodies=len(seen & known),
        unmatched_bodies=unmatched,
        log_older_than_project=older,
        has_review_flags=bool(older or unmatched or not seen or errors or warnings or not steps),
        log_sha256=digest(data),
        project_sha256=project.sha256,
        project_match_proven=False,
        compiled_by_mcp=False,
        note="读取的是外部文本。日志没有工程摘要，名称和时间只能帮助排查版本差异。无法据此确认该工程已完成编译。",
    )
