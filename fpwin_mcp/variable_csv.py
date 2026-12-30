"""MCP text and Pro7 global declarations, including native UTF-16LE export."""

import base64
import csv
import io
import re

from .project import address, check, digest

FIELDS = ("name", "type", "initial", "address", "comment", "scope")
# Pro7 Offline Help t-0000014379, global declarations, not expanded elements.
PRO7 = ("scope", "name", "address", "fp", "type", "initial", "comment")
HEADERS = (
    PRO7,
    ("Class", "Name", "IEC address", "FP address", "Type", "Initial value", "Comment"),
    ("类别", "名称", "IEC地址", "FP地址", "类型", "初始值", "注释"),
    tuple(f"区段 {i}" for i in range(1, 8)),
    tuple(f"Field {i}" for i in range(1, 8)),
)


def _cell(value):
    # Escape dangerous spreadsheet prefixes reversibly, including literal leading apostrophes.
    if value.startswith("'") or (
        value.lstrip().startswith(("=", "+", "-", "@")) and not re.fullmatch(r"[+-]\d+(?:\.\d+)?", value)
    ):
        return "'" + value
    return value


def file_bytes(text, native):
    return b"\xff\xfe" + text.encode("utf-16le") if native else text.encode("utf-8")


def export(project, name, offset=0, limit=250, dialect="mcp", delimiter=""):
    check(0 <= offset and 1 <= limit <= 1000, "offset 或 limit 超出范围")
    obj = project.find(name)
    entries = obj["variables"]
    data = io.StringIO(newline="")
    check(dialect in ("pro7", "mcp") and delimiter in ("", ",", ";"), "CSV 方言或分隔符不支持")
    native = dialect == "pro7"
    check(not native or obj["kind"] == "GVL", "Pro7 七列 CSV 限全局变量表")
    check(native or delimiter in ("", ","), "MCP CSV 固定为逗号分隔")
    separator = delimiter or (";" if native else ",")
    writer = csv.writer(data, delimiter=separator)
    if not native:
        writer.writerow(FIELDS)
    rows = entries[offset : offset + limit]
    for var in rows:
        if native:
            check(var.get("scope") == "VAR_GLOBAL", "Pro7 七列 CSV 仅导出 VAR_GLOBAL 声明")
            values = [var.get(key, "") for key in PRO7]
            check(
                all(_cell(v) == v for v in values),
                "原生 CSV 无转义标志，含公式前缀或引号的值请使用 MCP 格式",
            )
            check(not values[3] or address(values[2]) == values[3], "无法核对 IEC 与 FP 地址")
            # Pro7 quotes the comment even if empty or free of separators.
            prefix = io.StringIO(newline="")
            csv.writer(prefix, delimiter=separator, lineterminator="\r\n").writerow(values[:-1])
            data.write(
                prefix.getvalue()[:-2] + separator + '"' + values[-1].replace('"', '""') + '"\r\n'
            )
        else:
            writer.writerow([_cell(var.get(field, "")) for field in FIELDS])
    check(data.tell() <= 256000, "CSV 内容过长，请减小 limit")
    result = dict(
        object=obj["name"],
        total=len(entries),
        offset=offset,
        count=len(rows),
        csv_text=data.getvalue(),
        encoding="UTF-8",
        format="fpwin-mcp.variables.v1",
    )
    payload = file_bytes(result["csv_text"], native)
    if native:
        has_gvl = any(
            item["kind"] == "GVL" and item["name"].casefold() == "gvl"
            for item in project.entries.values()
        )
        result.update(
            format="pro7.global",
            delimiter=separator,
            encoding="UTF-16LE BOM",
            columns=list(PRO7),
            header=False,
            file_base64=base64.b64encode(payload).decode("ascii"),
            ide_import=dict(
                creates_new_list=True,
                default_name="GVL",
                current_project_name_conflict=has_gvl,
                guidance="Pro7 导入会新建 GVL，重名时应给导入列表改名。更新已有表请使用 inspect_pro7_variables。",
            ),
        )
    result["csv_sha256"] = digest(payload)
    return result


def read(text):
    return parse(text)[0]


def parse(text):
    """Return declarations and whether the input uses Pro7's seven-column format."""
    check(len(text) <= 256000 and "\0" not in text, "CSV 超过 256000 字符或含空字符")
    text = text.removeprefix("\ufeff")
    reader = csv.reader(
        io.StringIO(text, newline=""),
        delimiter=";" if ";" in text.partition("\n")[0].split(",")[0] else ",",
        strict=True,
    )
    result = []
    try:
        first = next(reader, [])
        native = tuple(first) != FIELDS
        if native:
            check(
                tuple(first) in HEADERS or (len(first) == 7 and first[0] == "VAR_GLOBAL"),
                "CSV 表头应为 " + ",".join(FIELDS) + " 或使用 Pro7 七列全局变量格式",
            )
        from itertools import chain

        pending = [first] if native and tuple(first) not in HEADERS else []
        for row in chain(pending, reader):
            fields = PRO7 if native else FIELDS
            check(len(row) == len(fields), f"CSV 第 {reader.line_num} 行列数错误")
            if native:
                values = dict(zip(PRO7, row, strict=True))
                fp = values.pop("fp")
                check(
                    not fp or (values["address"] and address(values["address"]) == fp),
                    f"CSV 第 {reader.line_num} 行 IEC 与 FP 地址无法对应",
                )
            else:
                values = {
                    k: v[1:] if v.startswith("'") and _cell(v[1:]) == v else v
                    for k, v in zip(FIELDS, row, strict=True)
                }
            check(values.pop("scope") == "VAR_GLOBAL", "CSV 导入仅支持新增 VAR_GLOBAL")
            result.append(values)
    except csv.Error as exc:
        raise ValueError(f"CSV 第 {reader.line_num} 行无效") from exc
    check(result, "CSV 没有变量")
    return result, native
