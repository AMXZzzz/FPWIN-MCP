"""FP0R definitions checked against new Pro7 7.7.5 (16k) and 7.7.4 (32k) files."""

import struct

MODEL = "FP0R 16k C10,C14,C16"
C32 = "FP0R 32k C32"
T32 = "FP0R 32k T32"
F32 = "FP0R 32k F32"
MODELS = (MODEL, C32, T32, F32)
ALIASES = {"FP0R16": MODEL, "FP0R_C32": C32, "FP0R_T32": T32, "FP0R_F32": F32}
CPU_FLAGS = {MODEL: 4, C32: 8, T32: 16, F32: 32}
# DT hold start, dynamic split, allocation count in the native type record.
PARTITIONS = {
    MODEL: (12000, 10800, 281),
    C32: (32450, 29205, 281),
    T32: (32450, 29205, 281),
    F32: (24574, 22117, 7370),
}
DT_LAST = 12314
DT_LIMITS = {MODEL: DT_LAST, C32: 32764, T32: 32764, F32: 32764}
RECEIVE_BASE = {"TOOL": 319, "COM1": 339}
PORTS = {
    "TOOL": dict(station=310, protocol=311, baud_rate=318, data_bits=313, parity=314, stop_bits=315),
    "COM1": dict(station=330, protocol=331, baud_rate=338, data_bits=333, parity=334, stop_bits=335),
}
# System field order in a new application. The IDs are internal to the file.
_CODES = (
    104,
    107,
    139,
    121,
    123,
    147,
    144,
    145,
    *range(172, 178),
    *range(454, 458),
    *range(240, 248),
    *range(210, 218),
    *range(410, 418),
    311,
    310,
    318,
    313,
    314,
    315,
    317,
    316,
    319,
    320,
    312,
    331,
    330,
    338,
    333,
    334,
    335,
    337,
    336,
    339,
    340,
    332,
    158,
    159,
    152,
    154,
    155,
    153,
    156,
    157,
    166,
    160,
    162,
    163,
    161,
    164,
    165,
)
CODES = frozenset(_CODES)


def codes(model):
    if model == MODEL:
        return _CODES
    hold = (104, 105, 106, 107, *range(109, 114)) if model in (T32, F32) else (104, 107)
    tool = _CODES.index(311)
    return (*hold, *_CODES[2:tool], *range(418, 426), *_CODES[tool:])


def system(rows, model=MODEL):
    fields = {k: (name, value) for k, name, value, _ in rows}
    for code in codes(model):
        common = code + 20 if 310 <= code <= 320 else code
        name, value = fields[common]
        if code == 107:
            value = str(PARTITIONS[model][0])
        elif code == 106:
            value = "248"
        elif 410 <= code <= 425:
            value = "#3"
        elif common == 338:
            value = "#0"
        elif common == 339:
            value = "0"
        yield code, name, value, 0


def memory(base, model=MODEL):
    """Apply CPU capability words and WR / DT partitions to the common PLC record."""
    b = bytearray(base)
    struct.pack_into("<II", b, 34, CPU_FLAGS[model], 0)
    struct.pack_into("<II", b, 82, 248, 224)
    struct.pack_into("<III", b, 118, *PARTITIONS[model])
    return bytes(b)


def matches(raw, model=MODEL):
    return (
        model in MODELS
        and len(raw) in (726, 730)
        and struct.unpack_from("<I", raw, 22)[0] == (0xFFFFFFFE if len(raw) == 726 else 0xFFFFFFFD)
        and struct.unpack_from("<II", raw, 34) == (CPU_FLAGS[model], 0)
        and struct.unpack_from("<I", raw, 362)[0] == 0xC14
        and raw[-10:-8] == b";\0"
        and raw[-4:] == bytes(4)
    )


def allocation(model=MODEL):
    """Empty Used_Memory bitmaps. No application code or compiled memory."""
    b = bytearray(3514)
    b[:8] = b"\xff" * 8
    for offset, value in (
        (8, 110),
        (236, 110),
        (465, 1),
        (984, 128),
        (1248, 7),
        (1270, 7),
        (1292, 16),
        (1332, 8),
        (1356, 2),
        (1357, 3),
        (2912, 16),
        (2960, 63),
        (3094, 1),
        (3104, 63),
        (3238, 1),
        (3248, 16),
        (3288, 16),
        (3328, 16),
        (3368, 2),
        (3380, 63),
    ):
        b[offset] = value
    if model != MODEL:
        # The 32k record uses 0x800 entries instead of 0x302, two bytes each.
        b[1356:1358] = struct.pack("<H", 2048) + bytes(2556)
    return bytes(b)
