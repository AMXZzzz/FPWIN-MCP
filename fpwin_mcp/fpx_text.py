"""FP-XH byte blocks and ASCII instructions (WUME-FPXHPGRG §§13.5, 15.4–5, 26.1)."""

import re

from . import fpx_words as mem
from .project import check

MODELED = {"F64", "F73", "F74", "F95"}


def check_layout(op, profile):
    """Validate the base spans. The scanner rechecks the resolved addresses."""
    _, sources, targets = layout(op)
    mem.check_span(sources + targets, mem.dt_limit(profile))


def _comparison(control):
    digits = f"{int(control[1:], 16):04X}"
    check(
        digits[:2] in ("00", "01", "10", "11") and digits[2:].isdigit() and int(digits[2:]),
        "F64 需要两项字节选择和 01..99 的 BCD 字节数",
    )
    return int(digits[1]), int(digits[0]), int(digits[2:])


def layout(op):
    m, args = op["mnemonic"], op["operands"]
    if m == "F95":
        check(
            re.fullmatch(r"M[ -~]{12}", args[0]) and mem.dt(args[1]),
            "F95 需要 12 个 ASCII 字符及直接 DT",
        )
        return 16, [], mem.block_words(args[1], count=6)
    if m == "F64":
        check(re.fullmatch(r"H[0-9A-F]{1,4}", args[0]), "F64 需要 H 控制字")
        a, b, n = _comparison(args[0])
        return (
            16,
            mem.block_words(args[1], count=(a + n + 1) // 2)
            + mem.block_words(args[2], count=(b + n + 1) // 2),
            [],
        )
    check(
        all(mem.dt(a) or mem.INDEXED.fullmatch(a) for a in (args[0], args[2]))
        and re.fullmatch(r"H[0-9A-F]{1,4}", args[1]),
        "F73/F74 需要直接或变址 DT、H、直接或变址 DT",
    )
    n = int(args[1][1:], 16)
    # Only forward complete pairs. Do not guess partial nibbles in the last byte.
    if m == "F73":
        check(1 <= n <= 4, "F73 仅模拟正向转换 1..4 个字节")
        return 16, mem.block_words(args[0], count=(n + 1) // 2), mem.block_words(args[2], count=n)
    check(m == "F74" and n in (2, 4, 6, 8), "F74 仅模拟正向转换 2、4、6、8 个字符")
    targets = mem.block_words(args[2], count=(n + 3) // 4)
    return 16, mem.block_words(args[0], count=n // 2) + (targets[-1:] if n % 4 else []), targets


def _bytes(values):
    return b"".join((v & 65535).to_bytes(2, "little") for v in values)


def execute(op, power, words):
    m, args = op["mnemonic"], op["operands"]
    _, sources, targets = op["layout"]
    targets = [mem.resolve(name, words) for name in targets]
    mem.check_span(targets, op.get("dt_limit"))
    before = [words.get(k) for k in targets]
    event = dict(operands=args, power=power, write=False, destinations=targets)
    if targets:
        event.update(device=targets[0], bits=16 * len(targets), before=before, after=before)
    if not power:
        check(None not in before, f"{m} 缺少目标保持值")
        return event
    inputs = [mem.resolve(name, words) for name in sources]
    mem.check_span(inputs, op.get("dt_limit"))
    for name in inputs:
        check(name in words, f"{m} 缺少 {name} 读取值")
    data = _bytes(words[name] for name in inputs)
    if m == "F64":
        a, b, n = _comparison(args[0])
        pos = ((a + n + 1) // 2) * 2 + b
        equal = data[a : a + n] == data[pos : pos + n]
        return event | dict(flags={"R900B": equal}, comparison=equal, byte_count=n)
    if m == "F95":
        result = op["ascii_literal"].encode("ascii")
    elif m == "F73":
        digits = data[: len(targets)].hex()
        check(digits.isdecimal(), "F73 非法 BCD 数位")
        result = digits.encode("ascii")
    else:
        n = int(args[1][1:], 16)
        check(data[:n].isdigit(), "F74 输入包含非十进制字符")
        result = bytes.fromhex(data[:n].decode("ascii"))
        if n % 4:
            result += data[-1:]
    after = [int.from_bytes(result[i : i + 2], "little", signed=True) for i in range(0, len(result), 2)]
    words.update(zip(targets, after, strict=True))
    return event | dict(after=after, write=True)
