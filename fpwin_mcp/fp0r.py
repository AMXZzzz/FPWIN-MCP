"""FP0R record definitions verified against a fresh 7.7.5 C10/C14/C16 project."""

import struct

MODEL = "FP0R 16k C10,C14,C16"
DT_LAST = 12314
PORTS = {
    "TOOL": {"station": 310, "protocol": 311, "baud_rate": 318},
    "COM1": {"station": 330, "protocol": 331, "baud_rate": 338},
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


def system(rows):
    fields = {k: (name, value) for k, name, value, _ in rows}
    for code in _CODES:
        common = code + 20 if 310 <= code <= 320 else code
        name, value = fields[common]
        if code == 107:
            value = "12000"
        elif 410 <= code <= 417:
            value = "#3"
        elif common == 338:
            value = "#0"
        elif common == 339:
            value = "0"
        yield code, name, value, 0


def memory(base):
    """Apply CPU capability words and WR / DT partitions to the common PLC record."""
    b = bytearray(base)
    struct.pack_into("<II", b, 34, 4, 0)
    struct.pack_into("<II", b, 82, 248, 224)
    struct.pack_into("<II", b, 118, 12000, 10800)
    return bytes(b)


def matches(raw):
    return (
        len(raw) == 730
        and struct.unpack_from("<I", raw, 22)[0] == 0xFFFFFFFD
        and struct.unpack_from("<II", raw, 34) == (4, 0)
        and struct.unpack_from("<I", raw, 362)[0] == 0xC14
        and raw[-10:-8] == b";\0"
        and raw[-4:] == bytes(4)
    )


def allocation():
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
    return bytes(b)
