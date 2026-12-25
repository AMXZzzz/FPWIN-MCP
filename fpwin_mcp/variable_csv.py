"""UTF-8 CSV exchanged as MCP text. No filesystem access or Excel evaluation."""

import csv
import io
import re

from .project import check

FIELDS = ("name", "type", "initial", "address", "comment", "scope")


def _cell(value):
    # Escape dangerous spreadsheet prefixes reversibly, including literal leading apostrophes.
    if value.startswith("'") or (
        value.lstrip().startswith(("=", "+", "-", "@")) and not re.fullmatch(r"[+-]\d+(?:\.\d+)?", value)
    ):
        return "'" + value
    return value


def export(project, name, offset=0, limit=250):
    check(0 <= offset and 1 <= limit <= 1000, "offset 或 limit 超出范围")
    obj = project.find(name)
    entries = obj["variables"]
    data = io.StringIO(newline="")
    writer = csv.writer(data)
    writer.writerow(FIELDS)
    rows = entries[offset : offset + limit]
    for var in rows:
        writer.writerow([_cell(var.get(field, "")) for field in FIELDS])
    check(data.tell() <= 256000, "CSV 内容过长，请减小 limit")
    return dict(
        object=obj["name"],
        total=len(entries),
        offset=offset,
        count=len(rows),
        csv_text=data.getvalue(),
        encoding="UTF-8",
        format="fpwin-mcp.variables.v1",
    )


def read(text):
    check(len(text) <= 256000 and "\0" not in text, "CSV 超过 256000 字符或含空字符")
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    result = []
    try:
        check(tuple(next(reader, ())) == FIELDS, "CSV 表头应为 " + ",".join(FIELDS))
        for row in reader:
            check(len(row) == len(FIELDS), f"CSV 第 {reader.line_num} 行列数错误")
            values = {
                k: v[1:] if v.startswith("'") and _cell(v[1:]) == v else v
                for k, v in zip(FIELDS, row, strict=True)
            }
            check(values.pop("scope") == "VAR_GLOBAL", "CSV 导入仅支持新增 VAR_GLOBAL")
            result.append(values)
    except csv.Error as exc:
        raise ValueError(f"CSV 第 {reader.line_num} 行无效") from exc
    check(result, "CSV 没有变量")
    return result
