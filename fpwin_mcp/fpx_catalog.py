"""Restricted high-level FPX layouts. FP0R WUME-FP0RPGR-01 §1.2, ch.10,13–16,26–27.

Signature letters are direct DT spans (w=1, d=2, q=4), a K/H control (n)
or a GR7 decimal immediate (f). Step counts include all trailing FD00 words.
The same checks apply to newly built grids and decoded instructions.
"""

import re
from decimal import Decimal, localcontext

from .fpx_words import dt, span
from .project import check

FORMATS = {
    5: (7, "wnw"),
    6: (7, "wnw"),
    7: (7, "wwd"),
    8: (11, "ddq"),
    60: (5, "ww"),
    61: (9, "dd"),
    62: (7, "www"),
    63: (13, "ddd"),
    69: (9, "wwww"),
    89: (3, "d"),
    90: (7, "wnw"),
    91: (5, "wd"),
    92: (7, "wnw"),
    93: (7, "wnw"),
    94: (7, "wnw"),
    96: (7, "www"),
    97: (9, "ddd"),
    100: (5, "wn"),
    101: (5, "wn"),
    102: (5, "dn"),
    103: (5, "dn"),
    105: (3, "w"),
    106: (3, "w"),
    108: (7, "wwn"),
    109: (7, "wwn"),
    110: (5, "ww"),
    111: (5, "ww"),
    112: (5, "ww"),
    113: (5, "ww"),
    309: (8, "fd"),
    **dict.fromkeys(range(314, 323), (10, "dd")),
    323: (14, "ddd"),
    324: (10, "dd"),
    325: (6, "wd"),
    327: (8, "dw"),
    329: (8, "dw"),
    330: (8, "dd"),
    331: (8, "dw"),
    **dict.fromkeys(range(333, 339), (8, "dd")),
    345: (10, "dd"),
    346: (14, "ddd"),
    347: (18, "dddd"),
}
TESTS = {"F60", "F61", "F62", "F63", "F345", "F346"}
SHIFTS = {f"F{i}" for i in (100, 101, 102, 103, 105, 106, 108, 109, 110, 111, 112, 113)}
SPECIAL = {f"F{i}" for i in FORMATS if i < 309} | TESTS
FLOATS = {f"F{i}" for i in FORMATS if i >= 309} - TESTS
FLAGS = {"R9009", "R900A", "R900B", "R900C"}


def inventory(query=""):
    """Describe the implemented file forms independently of device or vendor availability."""
    from .fpx_instructions import FUNCTIONS, READ_FUNCTIONS
    from .fpx_trace import SUPPORTED

    result = dict(
        known=len(FUNCTIONS) + len(READ_FUNCTIONS),
        restricted_forms=len(FUNCTIONS),
        structural_only=[f"F{i}" for i in sorted(READ_FUNCTIONS)],
        note="仅统计本工具登记的 F 指令。一种格式可重建不保证所有形式、机型或 IDE 都支持。传 function=F编号 或 all 查询。",
    )
    if not query:
        return result
    name = query.upper()
    codes = sorted(FUNCTIONS.keys() | READ_FUNCTIONS.keys())
    if name != "ALL":
        check(name in {f"F{i}" for i in codes}, "未登记的指令，使用 F 编号或 all")
        codes = [int(name[1:])]
    rows = []
    for code in codes:
        label = f"F{code}"
        if code in READ_FUNCTIONS:
            rows.append(
                dict(
                    function=label,
                    alias=READ_FUNCTIONS[code][0],
                    structural_only=True,
                    offline_model=False,
                    reason="仅核对网格与程序字",
                )
            )
            continue
        alias, argc, steps = FUNCTIONS[code]
        item = dict(
            function=label,
            alias=alias,
            argument_count=argc,
            program_words=steps,
            structural_only=False,
            offline_model=label in SUPPORTED,
        )
        if code in FORMATS:
            kinds = {"w": "DT16", "d": "DT32", "q": "DT64", "n": "K/H16", "f": "REAL# / float_bits:"}
            item["operands"] = [kinds[k] for k in FORMATS[code][1]]
            if code == 309:
                item["example"] = ["REAL#3.5", "DT16"]
                item["raw_literal"] = "float_bits:403567E0"
            if code == 97:
                item["note"] = "3 个 DT 低字地址，末地址指向最后一个双字的低字。四参数记录仅保留结构。"
            item["range_depends_on_operands"] = code in (
                90,
                92,
                93,
                94,
                96,
                97,
                108,
                109,
                110,
                111,
                112,
                113,
            )
        elif code in (10, 11, 80, 81):
            item["note"] = {
                10: "直接 DT 块，或变址 DT 块。变址时源首尾前缀相同，长度 1..256 字，目标可独立变址。",
                11: "K、DT..DT 或 WR..WR。变址 DT 区间须同前缀、非负 K 和 1..256 字。",
                80: "DT 转 DT 或 DT 与 I0..ID 互转，输入整数，输出 BCD。",
                81: "DT 转 DT 或 DT 与 I0..ID 互转，输入 BCD，输出整数。",
            }[code]
            item["parallel_authoring"] = True
            item["editable_operands"] = list(range(1, argc + 1))
            item["edit_scope"] = "仅修改已核对的同类同宽字段，不更换变址前缀。"
        elif code in (64, 73, 74, 95, 159):
            item["note"] = {
                64: "H 控制字、两个直接或变址 DT 块，比较结果在 R900B。变址需提供对应 I 寄存器。",
                73: "直接或变址 DT、H、直接或变址 DT，模拟正向 1..4 字节。",
                74: "直接或变址 DT、H、直接或变址 DT，模拟正向 2/4/6/8 个字符。",
                95: "固定保留 12 个 ASCII 字符及字符串索引，允许修改连续 6 字的 DT 目标起点。",
                159: "DT、DT/K0、K0..K3。可新建或整网重画，fp_xh 模型离线模拟四个端口，需显式提供应答。",
            }[code]
            if code == 159:
                item["offline_model"] = True
                item["requires_offline_model"] = "fp_xh"
            item["parallel_authoring"] = code != 95
            item["editable_operands"] = [2] if code == 95 else [1, 2, 3]
            if code != 95:
                item["edit_scope"] = (
                    "只改已核对的同类同宽操作数。F64、F73 和 F74 保持变址前缀。F159 的固定 K0 长度不可改，以实际网络中返回的可编辑字段为准。"
                )
        rows.append(item)
    return result | dict(items=rows)


def control(token):
    check(re.fullmatch(r"K[0-9]{1,5}|H[0-9A-F]{1,4}", token), "控制字需要 16 位 K 或 H 常量")
    n = int(token[1:], 16 if token[0] == "H" else 10)
    check(n <= 65535, "控制字超出 16 位范围")
    return n


def decimal_value(raw):
    """GR7 grid immediates use seven decimal digits. DT values use binary32."""
    significand = raw & 0xFFFFFF
    exponent = ((raw >> 24) & 127) - 64
    if raw in (0, 0x40000000):
        return Decimal(0)
    check(1 <= significand <= 9999999 and -7 <= exponent <= 6, "未验证的 GR7 REAL 常量格式")
    with localcontext() as ctx:
        ctx.prec = 20
        value = Decimal(significand).scaleb(exponent - 6)
        if raw & 0x80000000:
            value = -value
        check(Decimal("1e-6" if value < 0 else "1e-7") <= abs(value) <= 9999999, "GR7 REAL 常量超出范围")
        return value.normalize()


def literal_token(text):
    """Encode exactly or reject. Do not round an eighth significant decimal digit."""
    check(isinstance(text, str) and len(text) <= 40, "需要 REAL# 十进制常量或 float_bits: 原始字段")
    if re.fullmatch(r"float_bits:[0-9a-fA-F]{1,8}", text):
        raw = int(text[11:], 16)
    else:
        check(
            re.fullmatch(r"REAL#[+-]?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]{1,2})?", text, re.I),
            "需要 REAL# 十进制常量或 float_bits: 原始字段",
        )
        with localcontext() as ctx:
            ctx.prec = 48
            value = Decimal(text[5:])
            exponent = value.adjusted() if value else 0
            check(-7 <= exponent <= 6, "GR7 REAL 常量超出范围")
            mantissa = abs(value).scaleb(6 - exponent)
            check(mantissa == int(mantissa), "GR7 REAL 常量最多七位有效数字")
            raw = ((exponent + 64) << 24) | int(mantissa) | (int(value < 0) << 31)
    decimal_value(raw)
    return f"float_bits:{raw:X}"


def validate(code, args):
    signature = FORMATS[code][1]
    check(len(args) == len(signature), f"F{code} 操作数数量错误")
    for token, kind in zip(args, signature, strict=True):
        if kind == "n":
            n = control(token)
        elif kind == "f":
            literal_token(token)
        else:
            check(dt(token), f"F{code} 仅支持直接 DT")
            span(token, {"w": 16, "d": 32, "q": 64}[kind])
    if code == 5:
        check(not n & 0xF0F0, "F5 仅支持一个位的复制")
    elif code == 6:
        count = 1 + ((n >> 4) & 15)
        check(not n & 0xF000 and (n & 15) + count <= 4 and (n >> 8) + count <= 4, "F6 数位范围越界")
    elif code in (90, 92):
        size = n & 15
        check(not n & 0xF0F0 and 1 <= size <= 8 and (n >> 8) + size <= 16, "编解码控制字范围错误")
        span(args[-1 if code == 90 else 0], max(16, 1 << size))
    elif code in (93, 94):
        check(1 <= n <= 4, "合并或拆分需要 1..4 个数位")
        span(args[0 if code == 93 else -1], 16 * n)
    elif 100 <= code <= 103:
        check(n <= 255, "移位次数超出低字节")
    elif code in (108, 109):
        check(n <= 16, "多字移位次数应为 0..16")
    if code in (96, 97) or 108 <= code <= 113:
        start, end = args[1:] if code in (96, 97) else args[:2]
        length = int(end[2:]) - int(start[2:])
        check(length >= 0, "DT 区间倒置")
        if code == 97:
            check(not length % 2, "F97 末地址必须是最后一个双字的低字")


def fields(code, args, argument):
    parts = []
    canonical = []
    for kind, text in zip(FORMATS[code][1], args, strict=True):
        if kind == "f":
            text = literal_token(text)
            parts.append((int(text[11:], 16), 32, 45, 0x4000))
        else:
            parts.append(argument(text, 32, 16, ("K", "H") if kind == "n" else ("DT",)))
            text = text.upper()
        canonical.append(text)
    validate(code, canonical)
    return parts


def layout(m, args):
    """Expand each implicit input and destination into 16-bit DT words."""
    code = int(m[1:])
    validate(code, args)
    if m in TESTS:
        return (
            16,
            [
                w
                for a, k in zip(args, FORMATS[code][1], strict=True)
                for w in span(a, 32 if k == "d" else 16)
            ],
            [],
        )
    if code in (96, 97) or 108 <= code <= 113:
        start, end = args[1:] if code in (96, 97) else args[:2]
        size = 2 if code == 97 else 1
        length = int(end[2:]) - int(start[2:]) + size
        check(length <= 256, "单次搜索或移位最多 256 字")
        group = span(start, length * 16)
        if code in (96, 97):
            return 16, [*span(args[0], size * 16), *group], []
        return 16, group, group
    if m in SHIFTS:
        group = span(args[0], 32 if code in (102, 103) else 16)
        return 16, group, group
    if code in (5, 6):
        return 16, [args[0], args[-1]], [args[-1]]
    if code == 89:
        return 16, args, span(args[0], 32)
    if code in (90, 92, 93, 94):
        n = control(args[1])
        width = 16 * n if code in (93, 94) else max(16, 1 << (n & 15))
        return (
            16,
            span(args[0], width if code in (92, 93) else 16),
            span(args[2], width if code in (90, 94) else 16),
        )
    size = 32 if code == 8 else 16
    return (
        16,
        [w for a in args[:-1] for w in span(a, size)],
        span(args[-1], {7: 32, 8: 64, 91: 32, 69: 16}[code]),
    )
