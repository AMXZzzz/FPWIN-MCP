"""Read-only IEC fragments. Preserve original source positions and spelling of identifiers."""

import re

from .project import check

# The callers already masked comments. Fold only structural words, never arbitrary
# identifiers, declaration contents or literal strings. All replacements keep their span.
_KEYWORDS = re.compile(
    r"^[ \t]*(?:(?:END_)?(?:FUNCTION_BLOCK|FUNCTION|PROGRAM|GLOBAL_VARIABLE_LIST|"
    r"CONFIGURATION|TYPE|STRUCT|BODY)\b|END_VAR\b"
    r"|VAR(?:_\w+)?(?:[ \t]+(?:RETAIN|NON_RETAIN|CONSTANT))?(?=[ \t]*\r?$))"
    r"|:[ \t]*STRUCT\b[ \t]*\r?$",
    re.M | re.I | re.ASCII,
)
_TYPE = r"(?:[^\W\d]\w*\.)*[^\W\d]\w*"
_BOUND = r"(?:[+-]?[0-9]+|[^\W\d]\w*)"
_DIMENSION = rf"{_BOUND}\s*\.\.\s*{_BOUND}"
_ARRAY = rf"ARRAY\s*\[\s*{_DIMENSION}(?:\s*,\s*{_DIMENSION})*\s*\]\s+OF\s+"
_ALIAS = re.compile(rf"(?P<base>(?:{_ARRAY})?{_TYPE}(?:\s*\[\s*\d+\s*\])?)\s*;", re.I)
_ENUM = re.compile(r"\(([^()]*)\)\s*(?::=\s*([^\W\d]\w*)\s*)?;")
_MEMBER = re.compile(r"([^\W\d]\w*)\s*(?::=\s*([+-]?[0-9]{1,10}))?")
_DECL = re.compile(
    r"(?P<names>[^\W\d]\w*(?:\s*,\s*[^\W\d]\w*)*)"
    r"(?:\s+AT\s+(?P<addr>[^\s:;]+))?\s*:\s*(?P<type>[^:;=]+?)"
    r"(?:\s*:=\s*(?P<initial>.+))?",
    re.I | re.S,
)
_STRING_OR_END = re.compile(r"""'(?:\$[^\r\n]|[^'\r\n$])*'|"(?:\$[^\r\n]|[^"\r\n$])*"|;|['"]""")


def declarations(original, masked, source):
    """Split IEC declarations at unquoted semicolons. The fragment reader never writes spans."""
    pos = 0
    for sep in _STRING_OR_END.finditer(masked):
        if sep[0] != ";":
            check(len(sep[0]) > 1, f"{source} 声明字符串未闭合")
            continue
        fragment = masked[pos : sep.start()]
        origin = pos + len(fragment) - len(fragment.lstrip())
        expr = fragment.strip()
        pos = sep.end()
        if re.fullmatch(r"@''\s*:\s*@''", expr):
            continue
        check(len(expr) <= 65536, f"{source} 声明过长")
        match = _DECL.fullmatch(expr)
        check(match, f"{source} 不支持的 IEC 变量声明")
        names = [x.strip() for x in match["names"].split(",")]
        check(
            len(names) <= 256 and len(set(x.casefold() for x in names)) == len(names),
            f"{source} 同组变量重名或过多",
        )
        loc = match["addr"] or ""
        check(not loc or len(names) == 1, f"{source} 多个变量不能共享一个 AT 地址")
        typ = " ".join(match["type"].split())
        check(
            typ and not re.search(r"\b(?:END_VAR|END_STRUCT|END_TYPE)\b", typ, re.I),
            f"{source} 类型不完整",
        )
        val = (match["initial"] or "").strip()
        check(match["initial"] is None or val, f"{source} 缺少初值")
        note = re.compile(r"[ \t]*(?:\(\*(.*?)\*\)|//([^\r\n]*))", re.S).match(original, pos)
        comment = (note[1] or note[2] or "").strip() if note else ""
        for name in names:
            yield name, loc, typ, val, comment, origin + match.start("addr") if loc else None
    check(not masked[pos:].strip(), f"{source} 声明缺少分号")


def fold_keywords(masked):
    return _KEYWORDS.sub(lambda match: match[0].upper(), masked)


def definition(name, body):
    """Return an alias or an enumeration. STRUCT fields use the regular declaration reader."""
    expr = body.strip()
    if re.fullmatch(r"STRUCT[ \t]*\r?\n.*\bEND_STRUCT[ \t]*;?", expr.removeprefix(":").lstrip(), re.S):
        return None
    check(expr.startswith(":"), f"{name} 缺少类型定义")
    expr = expr[1:].strip()
    check(len(expr) <= 65536, f"{name} 的枚举或别名定义过长")
    if match := _ALIAS.fullmatch(expr):
        target = match["base"]
        check(target.upper() not in {"STRUCT", "END_STRUCT", "ARRAY"}, f"{name} 的别名不完整")
        return dict(kind="alias", target=target)
    match = _ENUM.fullmatch(expr)
    check(match, f"{name} 仅支持 STRUCT、枚举和单一类型别名")
    members, seen = [], set()
    for item in match[1].split(","):
        m = _MEMBER.fullmatch(item.strip())
        check(m and len(members) < 4096, f"{name} 枚举项无效或过多")
        key = m[1].casefold()
        check(key not in seen, f"{name} 枚举项重复 {m[1]}")
        seen.add(key)
        members.append(dict(name=m[1], value=int(m[2]) if m[2] is not None else None))
    initial = match[2]
    check(initial is None or initial.casefold() in seen, f"{name} 默认值不是已声明的枚举项")
    # No inferred ordinal values or storage widths without a compiler/PLC profile.
    return dict(kind="enum", members=members, initial=initial)


def decode_legacy(raw):
    """Only used for BOM-less, non-UTF-8, unversioned material."""
    text = raw.decode("latin-1")
    check(
        not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", text),
        "非 UTF-8 数据含不可识别的控制字符",
    )
    return text
