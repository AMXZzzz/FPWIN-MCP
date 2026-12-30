"""Ordinary GR7 2.21 project settings measured on empty, offline CPUs.

Only fixed numeric settings live here. No project image, user code, I/O table,
system comment corpus, saved pathname, or file codec is part of these defaults.
"""

import struct

MODELS = {
    "FP0R_C32CTT23": "00c8004a",
    "FP_XH_T": "006400a5",
    "FP0R16": "00c80046",
    "FP0R_C32": "00c80047",
    "FP0R_T32": "00c80048",
    "FP0R_F32": "00c80049",
}


def _fields(size, fields):
    result = bytearray(size)
    for start, text in fields.items():
        data = bytes.fromhex(text)
        result[start : start + len(data)] = data
    return bytes(result)


def _system(xh, capacity):
    return _fields(
        1024,
        {
            0: "000001f0",
            32: (
                "00200001 00000000 000103f0 03f001f8 7ec20000 00400080 00800100 0001"
                if xh
                else "00200000 00000000 000003f0 03f000f8 00000000 00000040 00000080 0001"
            ),
            33: f"{capacity:02x}",
            83: "01" if xh else "00",
            94: "0a280fa0",
            103: "01",
            127: "10",
            137: "40",
            141: "80",
            147: "10",
            842: "555505550001" if xh else "5555",
            852: "010101010000030303032222" if xh else "010100010000030300030222",
            866: "08000800080010000800180008" if xh else "080008000800100008",
            892: "" if xh else "33" * 8,
        },
    )


def _pmx():
    # Three subsections with relative starts, promoted to absolute pointers on write.
    header = struct.pack(">I", 3) + b"".join(
        struct.pack(">HHQ", i, 16, offset) for i, offset in enumerate((40, 104, 508), 1)
    )
    axis = _fields(
        60,
        {0: "00000064 000000ff 00000064 006403e8 00000064 00000001", 32: "03e80000 03e80000 00640064"},
    )
    point = _fields(20, {4: "0064006403e8"})
    return (
        header
        + struct.pack(">I60xI", 30, 200)
        + axis * 6
        + bytes(40)
        + struct.pack(">I", 1500)
        + (point * 20 + bytes(100)) * 6
    )


def defaults(profile):
    if profile not in MODELS.values():
        raise ValueError("没有该 GR7 机型的新建参数")
    xh = profile == MODELS["FP_XH_T"]
    data = {
        1: _system(xh, 16 if profile == MODELS["FP0R16"] else 32),
        4: b"",
        5: bytes(2),
        6: b"",
        56: b"",
        201: _fields(140, {3: "03", 7: "30", 11: "01", 55: "02", 99: "03"}),
        202: _fields(24, {0: "832b51c3d5ef4dd72ee2419f66218f48"}),
        203: (
            _fields(29, {0: "03", 5: "64", 13: "64", 17: "03e8", 22: "64", 26: "64"})
            + (b"\xff" * 4 + bytes(8)) * 16
            + (b"\xff" * 4 + bytes(12)) * 3
            + bytes(9)
        ),
        301: b"",
        40960: _fields(
            202, {0: "00c800010004000500000003000800010001", 135: "0b", 145: "14", 151: "01"}
        ),
    }
    if xh:
        data[501] = _pmx()
    return data
