"""Direct DT, 16-bit index registers and coherent WR/R and WY/Y virtual images."""

import re
from functools import lru_cache

from .fpx import addr, device_address
from .project import check

INDEX = re.compile(r"I[0-9A-D]")
INDEXED = re.compile(r"(I[0-9A-D])DT(0|[1-9][0-9]{0,4})")
INDEXED_R = re.compile(r"(I[6CD])(R[0-9]*[0-9A-F])")
WR = re.compile(r"WR(0|[1-9][0-9]{0,2})")
WY = re.compile(r"WY(0|[1-9][0-9]?)")
WORD_RELAYS = ("WR", "WY")


def dt(name):
    return (
        isinstance(name, str)
        and re.fullmatch(r"DT(?:0|[1-9][0-9]{0,4})", name)
        and int(name[2:]) <= 65535
    )


def dt_limit(profile):
    """Maximum DT word index for a known GR7 memory layout."""
    from .fpx_motion import PROFILES, PULSE_LIMITS

    return 32764 if profile in PROFILES else PULSE_LIMITS.get(profile)


def check_span(names, limit):
    if limit is not None:
        for name in names:
            check(int(name.partition("DT")[2]) <= limit, f"{name} 超出机型 DT0..DT{limit} 范围")


def direct(name):
    return isinstance(name, str) and bool(
        dt(name)
        or INDEX.fullmatch(name)
        or WY.fullmatch(name)
        or (WR.fullmatch(name) and int(name[2:]) <= 255)
    )


def signed(n, bits):
    n &= (1 << bits) - 1
    return n if n < 1 << (bits - 1) else n - (1 << bits)


class DTImage(dict):
    """Keep scan access word-addressable and return bulk fills as compact ranges."""

    def __init__(self, ranges):
        super().__init__()
        self.filled = {}
        if ranges is None:
            return
        check(isinstance(ranges, list) and len(ranges) <= 4096, "dt_ranges 最多 4096 个区间")
        for row in ranges:
            check(
                isinstance(row, dict)
                and row.keys() == {"start", "end", "value"}
                and dt(row["start"])
                and dt(row["end"])
                and type(row["value"]) is int
                and -32768 <= row["value"] <= 32767,
                "dt_ranges 需提供 DT 起止地址和有符号 16 位值",
            )
            lo, hi = int(row["start"][2:]), int(row["end"][2:])
            check(lo <= hi, "DT 区间起点不得大于终点")
            check(all(i not in self.filled for i in range(lo, hi + 1)), "dt_ranges 区间不能重叠")
            self.fill(range(lo, hi + 1), row["value"])

    def fill(self, indexes, value):
        for i in indexes:
            self[f"DT{i}"] = self.filled[i] = value

    def snapshot(self):
        if not self.filled:
            return dict(dt_values=dict(self))
        rows = []
        previous = -2
        for i in sorted(self.filled):
            value = self.filled[i]
            if i != previous + 1 or value != rows[-1]["value"]:
                rows.append(dict(start=f"DT{i}", value=value))
            rows[-1]["end"] = f"DT{i}"
            previous = i
        changes = {
            k: v for k, v in self.items() if not k.startswith("DT") or self.filled.get(int(k[2:])) != v
        }
        return dict(dt_values=changes, dt_ranges=rows)


def span(name, bits):
    if index := INDEXED.fullmatch(name):
        base = int(index[2])
        check(bits in (16, 32) and base + bits // 16 <= 65536, "变址 DT 超出范围")
        return [f"{index[1]}DT{base + j}" for j in range(bits // 16)]
    if INDEX.fullmatch(name):
        check(bits == 16, "仅支持单个 16 位变址寄存器")
        return [name]
    check(direct(name), f"不支持的目标地址 {name}")
    start = int(name[2:])
    end = start + bits // 16
    limit = {"WR": 256, "WY": 100}.get(name[:2], 65536)
    check(end <= limit, f"{name} 缺少高字地址")
    return [f"{name[:2]}{i}" for i in range(start, end)]


def resolve(name, words):
    if (index := INDEXED.fullmatch(name)) is None:
        return name
    check(words is not None and index[1] in words, f"缺少变址寄存器 {index[1]}")
    result = int(index[2]) + words[index[1]]
    check(0 <= result <= 65535, f"{name} 变址后超出 DT 范围")
    return f"DT{result}"


def resolve_relay(name, words):
    index = INDEXED_R.fullmatch(name)
    check(index and words is not None and index[1] in words, f"{name} 缺少变址寄存器")
    number = device_address(index[2])[1] + words[index[1]]
    check(0 <= number < 8192, f"{name} 变址后超出普通 R 范围")
    return addr(2, number)


def block_words(first, last=None, *, count=None):
    """Expand a contiguous DT span, retaining the common runtime index."""
    left = INDEXED.fullmatch(first)
    check(left or dt(first), "块操作需要 DT 地址")
    prefix = left[1] if left else ""
    start = int(left[2] if left else first[2:])
    if last is not None:
        right = INDEXED.fullmatch(last)
        check((right and right[1] == prefix) or (not prefix and dt(last)), "块两端变址寄存器必须一致")
        count = int(right[2] if right else last[2:]) - start + 1
    check(count and 0 < count <= 256 and start + count <= 65536, "DT 块范围超出 1..256 字或地址越界")
    return [f"{prefix}DT{start + i}" for i in range(count)]


@lru_cache(maxsize=356)
def relay_bits(name):
    # FP-XH Basic §5.1.1. The word index is decimal, the bit digit hexadecimal.
    check(direct(name) and name.startswith(WORD_RELAYS), "WR 或 WY 超出范围")
    dev = 2 if name.startswith("WR") else 1
    word = int(name[2:])
    return tuple(addr(dev, 16 * word + i) for i in range(16))


def aliases(name):
    if name.startswith(WORD_RELAYS):
        return relay_bits(name)
    if name.startswith(("R", "Y")):
        return (f"W{name[0]}{device_address(name)[1] // 16}",)
    return ()


def read_word(name, words, state):
    if name.startswith(WORD_RELAYS):
        result = 0
        for i, bit in enumerate(relay_bits(name)):
            if bit not in state:
                return None
            result |= int(state[bit]) << i
        return signed(result, 16)
    return words.get(name)


def put_word(name, value, words, state):
    if name.startswith(WORD_RELAYS):
        for i, bit in enumerate(relay_bits(name)):
            state[bit] = bool(value & (1 << i))
    else:
        words[name] = value


def read(name, bits, words, state):
    value = 0
    for i, where in enumerate(span(name, bits)):
        word = read_word(resolve(where, words), words, state)
        if word is None:
            return None
        value |= (word & 65535) << (16 * i)
    return signed(value, bits)
