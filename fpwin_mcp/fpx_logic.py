"""Bounded GR7 transforms on an isolated image. No special-DT addresses assumed."""

from .fpx_catalog import SHIFTS, TESTS, control
from .fpx_runtime import _real
from .fpx_words import signed
from .project import check

# Pro7 t-0000014321, bits g..a. Digit 7 also lights segment f.
SEGMENTS = (
    0x3F,
    0x06,
    0x5B,
    0x4F,
    0x66,
    0x6D,
    0x7D,
    0x27,
    0x7F,
    0x6F,
    0x77,
    0x7C,
    0x39,
    0x5E,
    0x79,
    0x71,
)


def _join(values):
    return sum((v & 65535) << (16 * i) for i, v in enumerate(values))


def comparison(m, values):
    real = m in ("F345", "F346")
    width = 16 if m in ("F60", "F62") else 32
    if width == 32:
        values = [signed(_join(values[i : i + 2]), 32) for i in range(0, len(values), 2)]
    if real:
        values = [_real(v) for v in values]
    x, low = values[:2]
    high = values[-1]
    check(low <= high, f"{m} 上下限倒置")
    flags = dict(R900A=x > high, R900B=low <= x <= high, R900C=x < low)
    if m in ("F60", "F61"):
        mask = (1 << width) - 1
        flags["R9009"] = (x & mask) < (low & mask)
    elif m == "F345" and x == low:
        flags["R9009"] = False
    return dict(inputs=values, bits=width, flags=flags)


def _shift(m, args, values, event):
    n = (
        control(args[-1])
        if m in ("F100", "F101", "F102", "F103", "F108", "F109")
        else 16
        if m in ("F110", "F111")
        else 4
    )
    size = len(values) * 16
    bits = _join(values)
    left = m in ("F101", "F103", "F106", "F109", "F111", "F113")
    event["shift_bits"] = n
    if not n:
        event["write"] = False
        return bits
    if m in ("F100", "F101", "F102", "F103"):
        index = size - n if left else n - 1
        event["flags"] = {"R9009": bool(0 <= index < size and bits & (1 << index))}
    if m in ("F105", "F106"):
        event["shifted_digit"] = (bits >> (size - 4) if left else bits) & 15
    return bits << n if left else bits >> n


def transform(m, args, values, event):
    if m in SHIFTS:
        return _shift(m, args, values, event)
    x = values[0] & 65535
    if m in ("F5", "F6"):
        n = control(args[1])
        size = 1 if m == "F5" else 4
        src, dst = (n & 15) * size, (n >> 8) * size
        mask = (1 << (size * (1 + ((n >> 4) & 15)))) - 1
        if m == "F6" and args[1] == "H22":
            # Opt-in DGT model: digit 2, 3, 0 in the same 16-bit source.
            event.update(assumed=True, model="dgt_word_wrap")
            x |= x << 16
        return (values[1] & ~(mask << dst)) | (((x >> src) & mask) << dst)
    if m in ("F7", "F8"):
        return _join(values)
    if m == "F69":
        a, b, mask = values
        return (a & mask) | (b & ~mask)
    if m == "F89":
        return values[0]
    if m == "F91":
        return sum(SEGMENTS[(x >> (4 * i)) & 15] << (8 * i) for i in range(4))
    if m in ("F90", "F92"):
        n = control(args[1])
        mask = (1 << (n & 15)) - 1
        start = n >> 8
        if m == "F90":
            return 1 << ((x >> start) & mask)
        packed = _join(values) & ((1 << (mask + 1)) - 1)
        check(packed != 0, "F92 有效区域没有置位，未模拟错误标志")
        return (packed.bit_length() - 1) << start
    if m == "F93":
        return sum((v & 15) << (4 * i) for i, v in enumerate(values))
    check(m == "F94", f"{m} 未实现数据转换")
    return sum(((x >> (4 * i)) & 15) << (16 * i) for i in range(control(args[1])))


def execute(op, power, words):
    m, args = op["mnemonic"], op["operands"]
    _, sources, targets = op["layout"]
    event = dict(
        device=targets[0] if targets else m,
        operands=args,
        power=power,
        write=False,
        destinations=targets,
    )
    if targets:
        before = [words.get(k) for k in targets]
        event.update(before=before, after=before, bits=16 * len(targets))
    if not power:
        check(all(k in words for k in targets), f"{m} 缺少目标保持值")
        return event
    missing = next((k for k in sources if k not in words), None)
    check(not missing, f"{m} 缺少 {missing} 读取值")
    # Snapshot the entire range before any writes, including overlapping DT words.
    values = [words[k] for k in sources]
    if m in TESTS:
        return event | comparison(m, values)
    if m in ("F96", "F97"):
        if m == "F97":
            values = [_join(values[i : i + 2]) for i in range(0, len(values), 2)]
        hits = [i for i, v in enumerate(values[1:]) if v == values[0]]
        return event | dict(match_count=len(hits), first_offset=hits[0] if hits else None)
    event["write"] = True
    result = transform(m, args, values, event)
    if event["write"]:
        event["after"] = [signed(result >> (16 * i), 16) for i in range(len(targets))]
        words.update(zip(targets, event["after"], strict=True))
    return event
