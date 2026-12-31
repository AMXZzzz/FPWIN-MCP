"""DT arithmetic and block instructions. WUME-FP0RPGR-01 chapters 10, 12 and 15."""

from .fpx_words import block_words, dt, signed
from .project import check

# GR7 instruction step counts. Multiword destinations are checked separately.
BLOCK_STEPS = {10: 7, 15: 5, 16: 5, 18: 7}
BCD_STEPS = {
    40: 5,
    41: 7,
    42: 7,
    43: 11,
    45: 5,
    46: 7,
    47: 7,
    48: 11,
    50: 7,
    51: 11,
    52: 7,
    53: 11,
    55: 3,
    56: 3,
    57: 3,
    58: 3,
    80: 5,
    81: 5,
    82: 7,
    83: 7,
}
BCD = {f"F{i}" for i in BCD_STEPS}
BLOCK = {f"F{i}" for i in BLOCK_STEPS}
WIDE = {41, 43, 46, 48, 51, 53, 56, 58, 82, 83}
DT_STEPS = BLOCK_STEPS | BCD_STEPS


def indexed_end(code, args):
    """Last base DT for an indexed form, before applying runtime offsets.

    Each operand is (value, mode, device, flags), as in the parallel assembler.
    """
    if code in (80, 81):
        check({a[2:] for a in args} == {(21, 0), (29, 0)}, f"F{code} 需要直接 DT 和变址寄存器")
        return next(a[0] for a in args if a[2] == 21)
    first, last = args[:2] if code == 10 else args[1:]
    delta = last[0] - first[0]
    check(
        first[2] == 21 and first[2:] == last[2:] and 0 <= delta < 256,
        f"变址 F{code} 区间须同前缀且为 1..256 字",
    )
    if code == 11:
        check(args[0][2:] == (40, 0x2000) and args[0][0] <= 65535, "变址 F11 仅支持非负 K")
        return last[0]
    check(args[2][2] == 21 and args[2][0] + delta <= 65535, "变址 F10 目标超出 DT 范围")
    return max(last[0], args[2][0] + delta)


def direct_layout(code, numbers):
    """Return the two block starts and length, or validate a BCD instruction's DT spans."""
    if code in BCD_STEPS:
        width = 2 if code in WIDE else 1
        out = 2 * width if code in (50, 51) else width
        check(
            all(0 <= n <= 65536 - width for n in numbers) and numbers[-1] <= 65536 - out,
            "BCD 输入或目标超出 DT 字范围",
        )
        return
    first, second = numbers[0], numbers[-1]
    count = numbers[1] - first + 1 if code in (10, 18) else (2 if code == 16 else 1)
    check(
        count > 0 and min(first, second) >= 0 and max(first, second) + count <= 65536,
        "块范围倒置或超出 DT 字范围",
    )
    check(abs(first - second) >= count, "暂不支持相交或相同的块范围")
    return first, second, count


def block_layout(m, args):
    if m == "F10":
        # FP-XH §10.10 copies in the direction that preserves unread source words.
        # The simulator reads the complete source before publishing any destination.
        source = block_words(args[0], args[1])
        return 16, source, block_words(args[2], count=len(source))
    check(all(dt(arg) for arg in args), "块操作仅支持直接 DT")
    a, b, count = direct_layout(int(m[1:]), [int(arg[2:]) for arg in args])
    check(count <= 256, "单次块仿真最多 256 个字")
    left = [f"DT{a + i}" for i in range(count)]
    right = [f"DT{b + i}" for i in range(count)]
    # Every source is read before either side of an exchange is overwritten.
    return 16, right + left, left + right


def unpack(value, bits):
    digits = format(value & ((1 << bits) - 1), "X")
    check(digits.isdecimal(), "非法 BCD 数位，不模拟 PLC 错误标志")
    return int(digits)


def pack(value, bits):
    check(0 <= value < 10 ** (bits // 4), "超出 BCD 位数，不模拟 PLC 进位或借位")
    return signed(int(str(value), 16), bits)


def arithmetic(m, values, bits, width, event):
    if m in ("F80", "F82"):
        return pack(values[0], bits)
    operands = [unpack(n, bits) for n in values]
    if m in ("F81", "F83"):
        return operands[0]
    a = operands[0]
    if m in ("F40", "F41", "F42", "F43"):
        result = a + operands[1]
    elif m in ("F45", "F46", "F47", "F48"):
        result = a - operands[1]
    elif m in ("F50", "F51"):
        result = a * operands[1]
    elif m in ("F52", "F53"):
        check(operands[1] != 0, "BCD 除数为零，不模拟 PLC 错误标志")
        result, event["remainder_decimal"] = divmod(a, operands[1])
    elif m in ("F55", "F56"):
        result = a + 1
    elif m in ("F57", "F58"):
        result = a - 1
    else:
        raise ValueError("不支持的 BCD 运算")
    packed = pack(result, width)
    event.update(bcd_inputs=operands, bcd_result=str(result))
    return packed
