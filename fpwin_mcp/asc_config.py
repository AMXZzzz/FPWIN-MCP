"""Read metadata in the BEGIN_OBJECT dialect, even without IEC sources."""

from __future__ import annotations

import re

from .project import check

_MARK = re.compile(r"(BEGIN|END)_OBJECT[ \t]+([A-Za-z0-9_]+)")
_VERSION = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,3}){1,3}")
# Never return arbitrary configuration values (connection credentials, paths, etc.).
_KEYS = {"Name", "Release", "Version", "PlcType", "Language"}


def read_header(text):
    stack, rows = [], []
    pos = 0
    for line_no, line in enumerate(text.splitlines(keepends=True), 1):
        pos += len(line)
        value = line.strip()
        if not value:
            continue
        mark = _MARK.fullmatch(value)
        if mark and mark[1] == "BEGIN":
            check(stack or mark[2] == "PROJECT", "ASC 配置应从 PROJECT 开始")
            check(len(stack) < 64 and len(rows) < 10000, "ASC 配置树超过限制")
            row = dict(
                id=len(rows) + 1,
                parent_id=stack[-1]["id"] if stack else None,
                kind=mark[2],
                name="",
                line=line_no,
                attributes={},
            )
            rows.append(row)
            stack.append(row)
        elif mark:
            check(stack and stack[-1]["kind"] == mark[2], "完整 ASC 配置块不匹配")
            stack.pop()["end_line"] = line_no
            if not stack:
                break
        else:
            check(stack and not value.startswith(("BEGIN_OBJECT", "END_OBJECT")), "ASC 配置标记错误")
            key, sep, data = value.partition("=")
            key = key.strip()
            if sep and key in _KEYS:
                row = stack[-1]
                check(key not in row["attributes"] and len(data) <= 512, "ASC 配置属性重复或过长")
                row["attributes"][key] = data.strip()
                if key == "Name":
                    row["name"] = data.strip()
    check(rows and not stack and "\x00" not in text, "完整 ASC 配置块未闭合或含空字符")
    root = rows[0]["attributes"]
    version = root.get("Version", "")
    check(not version or _VERSION.fullmatch(version), "ASC 配置版本无效")
    plcs = list(
        dict.fromkeys(
            r["attributes"]["PlcType"]
            for r in rows
            if r["kind"] == "EM_PLCTYPE" and r["attributes"].get("PlcType")
        )
    )
    return pos, dict(project=root, plc_types=plcs, objects=len(rows)), rows
