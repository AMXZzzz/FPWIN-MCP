"""Lower structured local BOOL conditions into mutually exclusive LD contact paths."""

import re

from .project import check

# One bit per assignment of four stable local guards.
ALL = 0xFFFF
MASKS = (0xFF00, 0xF0F0, 0xCCCC, 0xAAAA)
CONTROL = re.compile(r"\b(?:IF|THEN|ELSIF|ELSE|END_IF)\b|;", re.I)
TOKEN = re.compile(r"BOOL#(?:TRUE|FALSE)\b|[^\W\d]\w*|<>|[=()]", re.I)


def _condition(expr, names, allowed):
    tokens = TOKEN.findall(expr)
    check(
        0 < len(tokens) <= 48 and re.sub(r"\s+", "", expr) == "".join(tokens),
        "条件只允许局部 BOOL、布尔常量、括号、逻辑运算及 =、<> 比较",
    )
    stream = iter(tokens)
    look = next(stream, None)

    def take():
        nonlocal look
        item = look
        look = next(stream, None)
        return item

    def primary():
        item = take()
        check(item is not None, "缺少条件操作数")
        key = item.casefold()
        if key == "not":
            return ALL ^ primary()
        if key in {"true", "bool#true", "false", "bool#false"}:
            return ALL if key.endswith("true") else 0
        if item == "(":
            result = parse(1)
            check(take() == ")", "布尔表达式括号不匹配")
            return result
        check(
            key in allowed and key not in {"and", "or", "xor"} and len(key) <= 64,
            "复合条件仅允许未绑定地址的本地 BOOL",
        )
        names.setdefault(key, item)
        check(len(names) <= len(MASKS), "同一条件块最多 4 个局部 BOOL")
        return MASKS[list(names).index(key)]

    def parse(minimum):
        value = primary()
        # Boolean equality binds tighter than AND. Only one comparison
        # per term is accepted, unless the user grouped it explicitly.
        if look in ("=", "<>"):
            op = take()
            value ^= primary()
            if op == "=":
                value ^= ALL
        precedence = {"or": 1, "xor": 2, "and": 3}
        while look and precedence.get(look.casefold(), 0) >= minimum:
            op = take().casefold()
            second = parse(precedence[op] + 1)
            value = value & second if op == "and" else value | second if op == "or" else value ^ second
        return value

    result = parse(1)
    check(look is None, "条件含多余操作数或缺少逻辑运算符")
    return result


def _guards(mask, names, domain=ALL, path=()):
    """Partition truth rows. Exactly one emitted path runs for each true row."""
    if not (domain & mask):
        return
    if domain & mask == domain:
        yield list(path)
        return
    for name, high in zip(names, MASKS, strict=False):
        if domain & high and domain & (ALL ^ high):
            for choice, flag in ((high, ""), (ALL ^ high, "N")):
                yield from _guards(mask, names, domain & choice, (*path, (name, flag)))
            return
    raise ValueError("条件无法展开为四个串联触点")


def structured_moves(code, bools, local_names, assign):
    # Parse only the small assignment language. Function calls, loops,
    # expressions in guarded inputs and unbound symbols are rejected later.
    parts = []
    offset = 0
    for match in CONTROL.finditer(code):
        if s := code[offset : match.start()].strip():
            parts.append(("text", s))
        parts.append((match[0].upper(), match[0]))
        offset = match.end()
    check(not code[offset:].strip() and len(parts) <= 512, "条件块过长或缺少结束符")
    parts.append(("end", ""))
    i = 0

    def take(token):
        nonlocal i
        check(parts[i][0] == token, f"条件块缺少 {token}")
        i += 1
        return parts[i - 1][1]

    def sequence(mask, depth):
        check(depth <= 6, "条件嵌套超过 6 层")
        first = i
        while parts[i][0] in ("IF", "text"):
            if parts[i][0] == "IF":
                branch(mask, depth + 1)
            else:
                value = take("text")
                take(";")
                check(mask, "存在不可达的条件赋值")
                rows.append((mask, value))
                check(len(rows) <= 16, "单个 IF 最多转换 16 条赋值")
        check(i > first, "条件分支为空")

    def branch(mask, depth):
        take("IF")
        while True:
            test = _condition(take("text"), names, allowed)
            check(test not in (0, ALL), "条件恒真或恒假，需人工确认")
            take("THEN")
            sequence(mask & test, depth)
            mask &= ALL ^ test
            if parts[i][0] != "ELSIF":
                break
            take("ELSIF")
        if parts[i][0] == "ELSE":
            take("ELSE")
            sequence(mask, depth)
        take("END_IF")
        take(";")

    allowed = set(bools) & set(local_names)
    while parts[i][0] != "end":
        if parts[i][0] == "text":
            statement = take("text")
            take(";")
            yield [], statement
            continue
        names, rows = {}, []
        branch(ALL, 1)
        for mask, value in rows:
            m = assign.fullmatch(value)
            check(
                m and m[1].casefold() in local_names and m[1].casefold() not in names,
                "条件块不得改变判断变量或写入别名",
            )
            for guards in _guards(mask, list(names.values())):
                yield guards, value
