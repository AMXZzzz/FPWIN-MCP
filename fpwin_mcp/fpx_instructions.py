"""Group linked GR7 cells and executable words into ordered instruction records.

Unknown encodings are retained verbatim. A hit on an opcode alone never grants
write access. The grid layout, operand encodings and exact span must agree.
"""

from __future__ import annotations

import re
import struct
from collections import Counter

from . import fpx_catalog
from .fpx import BASES, CELL, STACK_HINTS, addr
from .fpx_data import DT_STEPS, direct_layout, indexed_end
from .fpx_runtime import TIMED
from .project import check

# (name, argument count, total words) from observed FP-XH 16-bit program blocks.
# FP0R SPDH/PLSH/PWMH: WUME-FP0RPGR-01 §1.2, only the direct DT,K layout below.
PULSE_CODES = {171: ("SPDH", 2, 5), 172: ("PLSH", 2, 5), 173: ("PWMH", 2, 5)}
FUNCTIONS = {
    0: ("MV", 2, 5),
    1: ("DMV", 2, 7),
    11: ("COPY", 3, 7),
    20: ("ADD", 2, 5),
    22: ("ADD2", 3, 7),
    23: ("DADD2", 3, 11),
    25: ("SUB", 2, 5),
    27: ("SUB2", 3, 7),
    28: ("DSUB2", 3, 11),
    30: ("MUL", 3, 7),
    31: ("DMUL", 3, 11),
    33: ("DDIV", 3, 11),
    35: ("INC", 1, 3),
    36: ("DINC", 1, 3),
    39: ("DMULD", 3, 11),
    64: ("BCMP", 3, 7),
    73: ("BCDA", 3, 7),
    74: ("ABCD", 3, 7),
    95: ("ASC", 2, 15),
    159: ("MTRN", 3, 7),
    **PULSE_CODES,
    311: ("FSUB", 3, 14),
    312: ("FMUL", 3, 14),
    313: ("FDIV", 3, 14),
    326: ("DFLT", 2, 8),
    328: ("DINT", 2, 8),
    332: ("DROFF", 2, 8),
    380: ("Positioning_Start", 3, 8),
    381: ("Positioning_Jog", 2, 6),
    382: ("Positioning_Home", 1, 4),
    384: ("POS_READ_DATA", 4, 10),
    385: ("POS_WRITE_DATA", 4, 10),
}
# Pro7 help t-0000023258 and its individual parameter tables. These are
# name/arity checks only. The Pro7 table does not specify FPX binary layouts.
READ_FUNCTIONS = {
    2: ("MVN", 2),
    3: ("DMVN", 2),
    5: ("BTM", 3),
    6: ("DGT", 3),
    7: ("MV2", 3),
    8: ("DMV2", 3),
    10: ("BKMV", 3),
    15: ("XCH", 2),
    16: ("DXCH", 2),
    17: ("SWAP", 1),
    18: ("BXCH", 3),
    21: ("DADD", 2),
    26: ("DSUB", 2),
    32: ("DIV", 3),
    34: ("MULW", 3),
    37: ("DEC", 1),
    38: ("DDEC", 1),
    40: ("BADD", 2),
    41: ("DBADD", 2),
    42: ("BADD2", 3),
    43: ("DBADD2", 3),
    45: ("BSUB", 2),
    46: ("DBSUB", 2),
    47: ("BSUB2", 3),
    48: ("DBSUB2", 3),
    50: ("BMUL", 3),
    51: ("DBMUL", 3),
    52: ("BDIV", 3),
    53: ("DBDIV", 3),
    55: ("BINC", 1),
    56: ("DBINC", 1),
    57: ("BDEC", 1),
    58: ("DBDEC", 1),
    60: ("CMP", 2),
    61: ("DCMP", 2),
    62: ("WIN", 3),
    63: ("DWIN", 3),
    65: ("WAN", 3),
    66: ("WOR", 3),
    67: ("XOR", 3),
    68: ("XNR", 3),
    69: ("WUNI", 4),
    80: ("BCD", 2),
    81: ("BIN", 2),
    82: ("DBCD", 2),
    83: ("DBIN", 2),
    84: ("INV", 1),
    85: ("NEG", 1),
    86: ("DNEG", 1),
    87: ("ABS", 1),
    88: ("DABS", 1),
    89: ("EXT", 2),
    90: ("DECO", 3),
    91: ("SEGT", 2),
    92: ("ENCO", 3),
    93: ("UNIT", 3),
    94: ("DIST", 3),
    96: ("SRC", 3),
    97: ("DSRC", 3),
    100: ("SHR", 2),
    101: ("SHL", 2),
    102: ("DSHR", 2),
    103: ("DSHL", 2),
    105: ("BSR", 1),
    106: ("BSL", 1),
    108: ("BITR", 3),
    109: ("BITL", 3),
    110: ("WSHR", 2),
    111: ("WSHL", 2),
    112: ("WBSR", 2),
    113: ("WBSL", 2),
    309: ("FMV", 2),
    310: ("FADD", 3),
    314: ("SIN", 2),
    315: ("COS", 2),
    316: ("TAN", 2),
    317: ("ASIN", 2),
    318: ("ACOS", 2),
    319: ("ATAN", 2),
    320: ("LN", 2),
    321: ("EXP", 2),
    322: ("LOG", 2),
    323: ("PWR", 3),
    324: ("FSQR", 2),
    325: ("FLT", 2),
    327: ("INT", 2),
    329: ("FIX", 2),
    330: ("DFIX", 2),
    331: ("ROFF", 2),
    333: ("FINT", 2),
    334: ("FRINT", 2),
    335: ("FSIGN", 2),
    336: ("FABS", 2),
    337: ("RAD", 2),
    338: ("DEG", 2),
    345: ("FCMP", 2),
    346: ("FWIN", 3),
    347: ("FLIMT", 4),
}
# FP0R command manual, chapters 10, 11, 14 and 15. Step counts are
# independent of the number of words occupied by a DT destination.
EXTENDED = {
    2: 5,
    3: 7,
    17: 3,
    21: 7,
    26: 7,
    32: 7,
    34: 7,
    37: 3,
    38: 3,
    65: 7,
    66: 7,
    67: 7,
    68: 7,
    84: 3,
    85: 3,
    86: 3,
    87: 3,
    88: 3,
}
STRUCTURAL = READ_FUNCTIONS.copy()
FUNCTIONS.update({code: (*READ_FUNCTIONS.pop(code), size) for code, size in DT_STEPS.items()})
FUNCTIONS.update({code: (*READ_FUNCTIONS.pop(code), size) for code, size in EXTENDED.items()})
# FP-XH programming manual §28, F310 (F+). Measured 14-word DT,DT,DT form.
FUNCTIONS[310] = (*READ_FUNCTIONS.pop(310), 14)
# The Pro7 EXT wrapper has two parameters. GR7 F89 operates on D in place.
for _code, (_steps, _signature) in fpx_catalog.FORMATS.items():
    FUNCTIONS[_code] = (READ_FUNCTIONS.pop(_code)[0], len(_signature), _steps)
TIMERS = {2: ("TMX", 100), 3: ("TMY", 1000), 4: ("TMR", 10)}
COMPARE = ("=", "<>", ">", "<", ">=", "<=")
CONTROL = {
    (17, 0): ("DF", 0xFFB0, False),
    (17, 1): ("DF/", 0xFFB8, False),
    (19, 0): ("MC", 0xF8F0, True),
    (20, 0): ("MCE", 0xF8F1, True),
    (24, 0): ("CALL", 0xF8F6, True),
    (27, 0): ("ED", 0xF8FA, False),
    (11, 0): ("SUB", 0xFF00, True),
    (10, 0): ("LBL", 0xFE00, True),
    (30, 0): ("RET", 0xF8FD, False),
}


PREFIXES = {17: "WY", 18: "WR", 29: "I", 40: "K", 42: "H", 45: "float_bits:"}
# Indexed DT selector bits and the two corresponding word prefixes. Only
# pairs checked against both the drawing and the word stream are included.
DT_PAIRS = {
    0: (0xFA00, 0xFB00),
    0x100: (0xFB00, 0xFB00),
    0x110: (0xFC00, 0xFB00),
    0x120: (0xFA00, 0xD900),
    0x130: (0xFB00, 0xD900),
    0x140: (0xFC00, 0xD900),
    0x150: (0xFD00, 0xD900),
    0x160: (0xD800, 0xFB00),
    0x170: (0xD800, 0xD900),
    0x180: (0xD900, 0xFB00),
    0x190: (0xD900, 0xD900),
    0x1A0: (0xDA00, 0xFB00),
    0x1B0: (0xDA00, 0xD900),
    0x1C0: (0xDB00, 0xFB00),
    0x1D0: (0xDB00, 0xD900),
}
DT_PREFIXES = {f: f"I{(f - 0x100) >> 4:X}DT" if f else "DT" for f in DT_PAIRS}


def field(value, device, flags):
    if not operand_code(value, device, flags):
        return ""
    if _signed_k16(value, device, flags) or _signed_k32(value, device, flags):
        return f"K{value - (1 << 64)}"
    prefix = DT_PREFIXES[flags] if device == 21 else PREFIXES[device]
    return prefix + (f"{value:X}" if device in (29, 42, 45) else str(value))


def _signed_k32(value, device, flags):
    return device == 40 and flags == 0x4000 and (1 << 64) - (1 << 31) <= value < (1 << 64)


def _signed_k16(value, device, flags):
    # Negative 16-bit decimal constants may be sign-extended in the 64-bit cell.
    return device == 40 and flags == 0x2000 and (1 << 64) - 32768 <= value < (1 << 64)


def operand_code(v, d, f):
    """The common low-byte/high-byte word pairs and the observed extended forms."""
    lo, hi = v & 255, (v >> 8) & 255
    if d in (40, 42, 45) and f in (0x2000, 0x4000):
        size = 2 if f == 0x2000 else 4
        if _signed_k16(v, d, f):
            v &= 0xFFFF
        if _signed_k32(v, d, f):
            v &= 0xFFFFFFFF
        if not 0 <= v < 1 << (size * 8):
            return None
        a, b = {40: (0xFA00, 0xFC00), 42: (0xFA00, 0xFD00), 45: (0xFD00, 0xFB00)}[d]
        return [(a if not j % 2 else b) | ((v >> (j * 8)) & 255) for j in range(size)]
    if d == 21 and v <= 65535:
        pair = DT_PAIRS.get(f)
        if pair:
            return [pair[0] | lo, pair[1] | hi]
    if not f and d in (17, 18) and v <= 255:
        return [0xFA00 | lo, 0xFA02 if d == 17 else 0xFA01]
    if d == 29 and 0 <= v <= 13 and not f:
        return [0xFA00, 0xFA0F | (v << 4)]
    return None


def _timer_prefix(v, device):
    if not 0 <= v < 1024:
        return None
    # FP-XH §3.1. The page selector precedes the whole instruction, including
    # the two-word TMY form. Its FA operand carries only the low byte.
    page = [0xFFFF - (v >> 8)] if v > 255 else []
    if device == 3:
        return page + [0xF8F9, 0xFA00 + (v & 255)]
    return page + [(0xDD00 if device == 2 else 0xDC00) + (v & 255)]


def _data_variant(code, cells):
    """Observed extended block layouts. Never infer writable fields from an opcode alone."""
    if code == 10:
        left, end, target = cells
        if not all(c[3] == 21 and c[5] in DT_PAIRS for c in cells) or left[5] != end[5]:
            return False
        distance = end[0] - left[0]
        return 0 <= distance <= 65535 - target[0] and (
            any(c[5] for c in cells) or abs(left[0] - target[0]) <= distance
        )
    if code in (80, 81):
        return {(c[3], c[5]) for c in cells} == {(21, 0), (29, 0)}
    return False


def _text_form(code, cells):
    kinds = [(c[3], c[5]) for c in cells]
    if code == 64:
        return kinds[0] == (42, 0x2000) and all(d == 21 and f in DT_PAIRS for d, f in kinds[1:])
    if code in (73, 74):
        return kinds[1] == (42, 0x2000) and all(d == 21 and f in DT_PAIRS for d, f in kinds[::2])
    if code == 159:
        return (
            kinds[0] == (21, 0)
            and kinds[1] in ((21, 0), (40, 0x2000))
            and kinds[2] == (40, 0x2000)
            and cells[2][0] in (0, 1, 2, 3)
            and (kinds[1][0] == 21 or not cells[1][0])
        )
    return False


def _describe(group):
    """Return mnemonic, metadata, opcode prefix, operand indices, and bounded word count."""
    v, k, m, d, _, flags, _, size, _ = group[0]
    if k == 10 and not flags and len(group) == 1 and (d, m) in CONTROL:
        label, opcode, has_arg = CONTROL[d, m]
        if v > 255 or (not has_arg and v):
            return None
        code = [opcode]
        if d in (10, 11):
            code = [opcode + v]
        elif has_arg:
            code.append(0xFA00 + v)
        return label, {"operands": [str(v)] if has_arg else []}, code, [], len(code)
    if k == 9 and d == 31 and m == 32 and v in FUNCTIONS:
        alias, argc, length = FUNCTIONS[v]
        if flags or len(group) != argc + 1 or any(c[2] != 32 for c in group[1:]):
            return None
        if v in (64, 73, 74, 95, 159) and not _text_form(v, group[1:]):
            return None
        if v == 310 and any(c[3] != 21 or c[5] or c[0] >= 65535 for c in group[1:]):
            return None
        if v in fpx_catalog.FORMATS:
            args = []
            for kind, c in zip(fpx_catalog.FORMATS[v][1], group[1:], strict=True):
                expected = 0x2000 if kind == "n" else 0x4000 if kind == "f" else 0
                if c[5] != expected:
                    return None
                args.append(field(c[0], c[3], c[5]))
            try:
                fpx_catalog.validate(v, args)
            except ValueError:
                # The measured DGT H22 form crosses the source word. Preserve
                # the exact encoding but never infer CPU wrap behaviour.
                if v != 6 or args[1] != "H22" or any(c[3] != 21 for c in (group[1], group[-1])):
                    return None
        if v in DT_STEPS and not _data_variant(v, group[1:]):
            if any(c[3] != 21 or c[5] for c in group[1:]):
                return None
            try:
                direct_layout(v, [c[0] for c in group[1:]])
            except ValueError:
                return None
        if v in PULSE_CODES:
            source, channel = group[1:]
            if (
                (source[3], source[5]) != (21, 0)
                or (channel[3], channel[5]) != (40, 0x2000)
                or channel[0] > 3
            ):
                return None
        if v in EXTENDED:
            width = 0x4000 if v in (3, 21, 26, 38, 86, 88) else 0x2000
            if (
                group[-1][3] != 21
                or group[-1][5]
                or any((c[3], c[5]) not in ((21, 0), (40, width), (42, width)) for c in group[1:-1])
            ):
                return None
        prefix = [0xF800 + v] if v < 200 else [0xF8FF, 0xFA42 + v]
        return f"F{v}", {"function": f"F{v}_{alias}"}, prefix, list(range(1, len(group))), length
    if k == 9 and d == 25 and not m and not flags and len(group) == 2 and not group[1][2] and v < 256:
        return "LOOP", {"operands": [str(v)]}, [0xF8F7, 0xFA00 + v], [1], 4
    if k == 11 and d in TIMERS and len(group) == 2 and flags == 3 and v < 1024:
        if m or group[1][2] or group[1][3] not in (21, 40):
            return None
        label, unit = TIMERS[d]
        prefix = _timer_prefix(v, d)
        return label, {"operands": ["T" + str(v)], "time_base_ms": unit}, prefix, [1], len(prefix) + 2
    if k == 12 and len(group) == 3:
        op = group[1]
        if m or group[2][2] or op[0] or op[5] or op[2] not in (16, 20) or op[3] >= 6:
            return None
        bits = 16 if op[2] == 16 else 32
        return "CMP", {"operator": COMPARE[op[3]], "bits": bits}, [], [0, 2], 5 if bits == 16 else 9
    return None


STEP_OPS = frozenset(("SSTP", "NSTL", "SCLR", "STPE"))
FIXED_OPS = STEP_OPS | {"ALT", "NOT"}


def fixed_structure(group):
    """Reconstruct observed fixed-size records, independently of their placement."""
    v, kind, mode, dev, links, flags, layout, *_ = group[0]
    if flags:
        return None
    if len(group) == 1 and links == 1 and layout == 0x1111:
        shape = kind, mode, dev
        if shape in ((16, 0, 22), (17, 0, 41)) and v < 1000:
            # Verified against GR7's rendered FP-XH test project, not inferred from the number.
            name, code = ("SSTP", 0xF8F3) if kind == 16 else ("NSTL", 0xF8F4)
            return name, [str(v)], [code, 0xFA00 | (v & 255), 0xFC00 | (v >> 8)]
        if shape == (9, 0, 29) and not v:
            return "STPE", [], [0xF8FC]
        if shape == (7, 0, 127) and not v:
            return "NOT", [], [0xFFA8]
        if shape == (2, 8, 2) and v < 8192:
            return "ALT", [addr(dev, v)], [0xF8ED, 0xFD00 | (v & 255), 0xFA40 | (v >> 8)]
    if len(group) == 3 and group[0][:7] == (0, 9, 0, 24, 0, 0, 0x1311):
        low, high = group[1:]
        if (
            low[1:7] == (9, 0, 40, 0, 0x2000, 0x2311)
            and high[1:7] == (9, 0, 40, 1, 0x2000, 0x3311)
            and low[0] <= high[0] < 1000
        ):
            words = [0xF8C0]
            for cell in (low, high):
                words.extend(operand_code(cell[0], cell[3], cell[5]))
            return "SCLR", [f"K{low[0]}", f"K{high[0]}"], words
    return None


def structural_parts(group):
    """Recognize the structure alone, including noncanonical extended records."""
    value, kind, mode, dev, _, flags, *_ = group[0]
    if (
        (kind, mode, dev, flags) != (9, 32, 31, 0)
        or (value in FUNCTIONS and value not in STRUCTURAL and value not in PULSE_CODES)
        or not 0 <= value <= 999
    ):
        return None
    if len(group) < 2 or any(c[2] != 32 for c in group[1:]):
        return None
    code = [0xF800 + value] if value < 200 else [0xF8FF, 0xFA42 + value]
    operands = []
    for v, _, _, d, _, f, *_ in group[1:]:
        part = operand_code(v, d, f)
        label = field(v, d, f)
        if not part or not label:
            return None
        code.extend(part)
        operands.append(label)
    if value in STRUCTURAL and len(operands) not in {89: (1, 2), 97: (3, 4)}.get(
        value, (STRUCTURAL[value][1],)
    ):
        return None
    return code, operands


def _structural_function(group, words):
    """Check a read-only F record without inferring a destination or executable flow."""
    parts = structural_parts(group)
    if parts is None:
        return None
    value = group[0][0]
    code, operands = parts
    padding = len(words) - len(code)
    if padding < 0 or words != code + [0xFD00] * padding:
        return None
    item = dict(mnemonic=f"F{value}", operands=operands, structural_only=True)
    if value in STRUCTURAL:
        alias, _ = STRUCTURAL[value]
        item["function"] = f"F{value}_{alias}"
        item["padding_count"] = padding
    return item


def _ascii_record(group, words, literal):
    # F95 stores the text in twelve FDxx words. The grid contains a separate
    # string-table number, never the text. Preserve embedded and trailing spaces.
    if (
        len(group) != 3
        or [c[1:4] for c in group] != [(9, 32, 31), (9, 32, 11), (9, 32, 21)]
        or any(c[5] for c in group)
    ):
        return None
    dst = group[2][0]
    if dst > 65530:
        return None
    if words is not None:
        if len(words) != 15 or any(not 0xFD20 <= x <= 0xFD7E for x in words[1:13]):
            return None
        literal = "".join(chr(v & 255) for v in words[1:13])
    if not isinstance(literal, str) or not re.fullmatch(r"[ -~]{12}", literal):
        return None
    data = [0xF85F, *(0xFD00 | ord(c) for c in literal), *operand_code(dst, 21, 0)]
    if words is None:
        return data
    if data == words:
        return dict(
            mnemonic="F95",
            function="F95_ASC",
            operands=["M" + literal, f"DT{dst}"],
            ascii_literal=literal,
            string_index=group[1][0],
            fields=[dict(index=2, cell=2, start=13, size=2)],
        )


def _record(group, words=None, *, logic=None, literal=None):
    if group[0][:4] == (95, 9, 32, 31):
        return _ascii_record(group, words, literal)
    spec = _describe(group)
    if not spec:
        return None
    name, meta, prefix, args, expected = spec
    if words is not None and len(words) != expected:
        return None
    if name == "CMP":
        operand = meta["operator"]
        op = ("=", "<>", ">", ">=", "<", "<=").index(operand)
        base = 0xF8C9 + op + (6 if meta["bits"] == 32 else 0)
        codes = {"ST": base, "AN": base + 12, "OR": base + 24}
        if words is not None:
            logic = {v: k for k, v in codes.items()}.get(words[0])
        if not logic:
            return None
        meta["logic"] = logic
        prefix = [codes[logic]]
    operands = meta.setdefault("operands", [])
    data = list(prefix)
    spans = []
    if group[0][1] == 11:
        spans.append(dict(index=1, cell=0, start=0, size=len(prefix)))
    for index in args:
        v, _, _, d, _, flags, *_ = group[index]
        text = field(v, d, flags)
        block = operand_code(v, d, flags)
        if not text or block is None:
            return None
        read_only = (
            (
                d == 21
                and flags not in (0, 0x100, 0x150)
                and (
                    name not in ("F0", "CMP", "F10", "F11", "F64", "F73", "F74")
                    or any(_signed_k16(c[0], c[3], c[5]) for c in group)
                )
            )
            or (_signed_k16(v, d, flags) and not signed_operand_allowed(name, group))
            or _signed_k32(v, d, flags)
        )
        if name != "LOOP" and not read_only and (d != 45 or flags == 0x4000):
            spans.append(dict(index=len(operands) + 1, cell=index, start=len(data), size=len(block)))
        operands.append(text)
        data.extend(block)
    if len(data) > expected:
        return None
    if name in ("F10", "F11") and any(c[3] == 21 and c[5] for c in group[1:]):
        try:
            indexed_end(group[0][0], [(c[0], c[2], c[3], c[5]) for c in group[1:]])
        except ValueError:
            spans = []
    elif name == "F10" and _data_variant(10, group[1:]):
        # Retain existing direct overlapping copies verbatim.
        spans = []
    if name in ("F64", "F73", "F74"):
        from . import fpx_text

        # Unsupported control words can still round-trip verbatim.
        try:
            fpx_text.layout(dict(mnemonic=name, operands=operands))
        except ValueError:
            spans = []
    if name == "F6" and operands[1] == "H22":
        spans = []
    if name == "F159":
        if operands[1] == "K0":
            spans = [span for span in spans if span["index"] != 2]
        meta.update(port=int(operands[-1][1:]), communication_boundary=True)
    if name == "F6" and operands[1] == "H22":
        meta["execution_limit"] = "源数位超出单字。仅 offline_model=fp_xh 按源字内回绕假设执行"
    data.extend([0xFD00] * (expected - len(data)))
    if words is None:
        return data
    if words != data:
        return None
    return dict(mnemonic=name, fields=spans, **meta)


def signed_operand_allowed(name, cells):
    return name in ("CMP", "F0", "F11", "F20", "F22", "F25", "F27", "F30", "F35") and not any(
        c[3] == 21 and c[5] for c in cells
    )


def instruction_cells(kind, parts, offset, logic=None):
    """Build a single measured horizontal field group, anchored in its first cell."""
    width = len(parts)
    group = [
        (v, kind, m, d, int(i == width), f, i << 12 | width << 8 | 0x11, 65535, 65535)
        for i, (v, m, d, f) in enumerate(parts, 1)
    ]
    block = _record(group, logic=logic)
    check(block, "指令参数或长度与已验证的格式不符")
    group[0] = (*group[0][:7], len(block), offset)
    return group, block


def basic(cell, mnemonic):
    """Validate the encoded bank, device, bit and mode against the grid."""
    value, kind, mode, dev, *_ = cell
    flags = cell[5] if len(cell) > 5 else 0
    if flags:
        if dev == 2 and kind == 2 and mode == 0 and flags == 0x160 and value < 8192:
            return [0xF8EE, 0xD800 | (value & 255), 0xFC40 + (value >> 8)]
        if kind != 1 or mode or dev != 2 or flags not in (0x1C0, 0x1D0) or value >= 0x700:
            return None
    if kind == 2:
        if mode == 8 and mnemonic == "ALT":
            fixed = fixed_structure([(*cell, 1, 0, 0x1111) if len(cell) == 4 else cell])
            return fixed[2] if fixed else None
        if dev not in (1, 2) or mode not in (0, 4) or value > 8191:
            return None
        return [
            0xF8EE if mode == 0 else 0xF8EF,
            0xFD00 + (value & 255),
            (0xFA60 if dev == 1 else 0xFA40) + (value >> 8),
        ]
    if dev not in range(5):
        return None
    base, width = ((0x1800, 0x800), (0x1000, 0x800), (0x900, 0x700), (0, 0x800), (0x800, 0x100))[dev]
    bank, v = divmod(value, width)
    if bank > 15:
        return None
    prefix = [0xFFFF - bank] if bank else []
    if flags:
        prefix = [0xE80F | (flags - 0x100)]
    if mode in (2, 3):
        prefix = [(0xE8EF if mode == 2 else 0xE8FF) - bank]
    if kind == 3:
        high = 0xC000
    else:
        high = {"ST": 0x8000, "AN": 0x4000, "OR": 0}[mnemonic[:2]] | (0 if mode == 1 else 0x2000)
    return [*prefix, high + base + v]


def writable_basic(cell, mnemonic):
    """Use the same set of measured address and mode combinations in both editors."""
    value, kind, mode, device, *_ = cell
    if device not in range(5) or value >= (1600, 1600, 16000, 1600, 1024)[device]:
        return None
    if kind == 1:
        if device == 4 and mode and not (mode == 1 and mnemonic.startswith("AN")):
            return None
        if device == 3 and (mode or mnemonic != "ST"):
            return None
    elif kind in (2, 3):
        if device not in (1, 2) and not (device == 3 and kind == 3):
            return None
        if device == 2 and value >= 8192:
            return None
    else:
        return None
    block = basic(cell, mnemonic)
    if device in (0, 1) and kind == 1 and block[-1] - value not in BASES.get((kind, mode, device), ()):
        return None
    return block


def decode(net):
    """Each program word is consumed exactly once. Overlapping anchor spans are opaque."""
    cells = list(CELL.iter_unpack(net.image[12:]))
    anchors = sorted(
        (r[-1], r[-2], i) for i, r in enumerate(cells) if r[-1] != 65535 and r[-2] and r[-2] != 65535
    )
    if not net.count:
        return []
    rows = list(net.rows())
    values = list(struct.unpack(f">{net.count}H", net.words))
    result = []
    cursor = 0
    a = 0
    while cursor < net.count:
        start = cursor
        details = None
        pos = {}
        evidence = "grid"
        if a < len(anchors) and anchors[a][0] == start:
            _, size, i = anchors[a]
            a += 1
            cursor += size
            overlap = False
            while a < len(anchors) and anchors[a][0] < cursor:
                overlap = True
                cursor = max(cursor, anchors[a][0] + anchors[a][1])
                a += 1
            v, k, m, d, links, flags, layout, _, _ = cells[i]
            pos = dict(row=i // 10 + 1, column=i % 10 + 1)
            row = rows[i]
            width = (layout >> 8) & 15
            if (
                not overlap
                and layout == 0x1111
                and k in (1, 2, 3)
                and not (k == 2 and m == 8)
                and row.get("mnemonic")
                and row.get("operand")
                and basic(cells[i], row["mnemonic"]) == values[start:cursor]
            ):
                details = dict(mnemonic=row["mnemonic"], operands=[row["operand"]])
            elif not overlap and width and i % 10 + width <= 10 and (k >= 9 or k in (2, 7)):
                group = cells[i : i + width]
                if all(
                    c[1] == k
                    and c[6] == ((j + 1) << 12 | width << 8 | 0x11)
                    and (not j or c[7:] == (65535, 65535))
                    for j, c in enumerate(group)
                ):
                    details = _record(group, values[start:cursor])
                    if not details:
                        fixed = fixed_structure(group)
                        if fixed and fixed[2] == values[start:cursor]:
                            details = dict(mnemonic=fixed[0], operands=fixed[1], structural_only=True)
                        else:
                            details = _structural_function(group, values[start:cursor])
                        if details:
                            evidence = "structural"
        else:
            cursor += 1
            mnemonic = STACK_HINTS.get(f"{values[start]:04X}")
            if mnemonic:
                details = dict(mnemonic=mnemonic, operands=[])
                evidence = "inferred_stack"
        if not details:
            evidence = "raw"
            details = dict(mnemonic=None, operands=[])
        result.append(
            dict(
                step=net.start + start,
                offset=start,
                source=evidence,
                words=[f"{v:04X}" for v in values[start:cursor]],
                **pos,
                **details,
            )
        )
    # A bare NOT or ALT field is only a drawing. Promote an anchored instruction
    # when its left condition actually exists and the complete expression closes.
    if any(row["mnemonic"] in ("NOT", "ALT") for row in result):
        candidates = [op.copy() for op in result]
        for op in candidates:
            if op["mnemonic"] in ("NOT", "ALT"):
                op.pop("structural_only", None)
                op["source"] = "grid"
        try:
            graph = flow(candidates, step_ladder=True)
        except ValueError:
            return result
        if graph["outputs"]:
            return candidates
    return result


def flow(ops, *, step_ladder=False):
    """Return an acyclic graph of incoming conditions. Nodes refer to network word offsets."""
    nodes = []
    sinks = []
    expr = []
    saved = []
    for index, item in enumerate(ops):
        op = item.get("logic", item["mnemonic"])
        check(
            op and (not item.get("structural_only") or (step_ladder and op in STEP_OPS)),
            "存在未验证指令，无法恢复条件关系",
        )
        pos = item["offset"]
        if op == "STPE":
            check(len(ops) == 1 and item["column"] == 10, "STPE 应独占网络末列")
            sinks.append(dict(offset=pos, condition=None))
        elif op == "SSTP":
            check(not pos and (item["row"], item["column"]) == (1, 1), "SSTP 应在网络起点")
            nodes.append(dict(offset=pos, join="PROCESS", inputs=[]))
            expr.append(pos)
        elif op in ("ANS", "ORS"):
            check(len(expr) >= 2, "串并联条件不足")
            right = expr.pop()
            left = expr.pop()
            nodes.append(dict(offset=pos, join="AND" if op == "ANS" else "OR", inputs=[left, right]))
            expr.append(pos)
        elif op == "PSHS":
            check(expr, "分支前没有条件")
            saved.append(expr.copy())
        elif op in ("RDS", "POPS"):
            check(saved and len(saved[-1]) == len(expr), "分支栈下溢或条件未合并")
            expr = saved[-1].copy()
            if op == "POPS":
                saved.pop()
        elif op in TIMED and index + 1 < len(ops) and item["column"] < 9:
            # The timer occupies two columns. A timer upstream of the right
            # rail passes its done contact to the next element (FP-XH §3.1).
            # A terminal timer leaves the common input of parallel outputs intact.
            check(expr, "串联定时器缺少左侧条件")
            incoming = expr.pop()
            sinks.append(dict(offset=pos, condition=incoming))
            nodes.append(dict(offset=pos, join="TIMER_DONE", inputs=[incoming]))
            expr.append(pos)
        elif op.startswith("ST"):
            nodes.append(dict(offset=pos, join="START", inputs=[]))
            expr.append(pos)
        elif op.startswith(("AN", "OR")) or op in ("DF", "DF/", "NOT"):
            check(expr, "缺少左侧条件")
            join = {"AN": "AND", "OR": "OR", "DF": "EDGE", "NO": "NOT"}[op[:2]]
            if op == "NOT":
                check(1 < item["column"] < 10, "NOT 必须连接在条件和输出之间")
            nodes.append(dict(offset=pos, join=join, inputs=[expr.pop()]))
            expr.append(pos)
        else:
            if op in ("ALT", "NSTL", "SCLR"):
                check(
                    expr and item["column"] == (8 if op == "SCLR" else 10), "输出需要左侧条件及正确列号"
                )
            sinks.append(dict(offset=pos, condition=expr[-1] if expr else None))
    check(not saved and len(expr) <= 1, "程序条件栈未闭合")
    return dict(nodes=nodes, outputs=sinks)


def assemble(image, ops, *, step_ladder=False):
    """Rebuild words from the drawing, ordered mnemonics and comparison modes, without raw instruction words."""
    cells = list(CELL.iter_unpack(image[12:]))
    code = []
    flow(ops, step_ladder=step_ladder)
    stack = {m: int(w, 16) for w, m in STACK_HINTS.items()}
    for item in ops:
        name = item["mnemonic"]
        check(name and len(code) == item["offset"], "未识别的指令或不连续的程序步")
        if item["source"] == "inferred_stack":
            code.append(stack[name])
            continue
        start = (item["row"] - 1) * 10 + item["column"] - 1
        cell = cells[start]
        width = (cell[6] >> 8) & 15
        if name in FIXED_OPS:
            fixed = fixed_structure(cells[start : start + width])
            check(fixed and (name, item["operands"]) == fixed[:2], "指令与固定图元不符")
            block = fixed[2]
        elif cell[1] in (1, 2, 3):
            block = basic(cell, name)
        else:
            block = _record(
                cells[start : start + width], logic=item.get("logic"), literal=item.get("ascii_literal")
            )
        check(block and len(block) == cell[7] and cell[8] == len(code), "程序步与网格边界不一致")
        code.extend(block)
    return struct.pack(f">{len(code)}H", *code)


def matches(net, ops, *, step_ladder=False):
    if not net.count:
        return False
    try:
        return assemble(net.image, ops, step_ladder=step_ladder) == net.words
    except ValueError:
        return False


def instruction_page(net, offset, limit, *, include_flow=False, editable=False):
    """Use the same evidence levels for an isolated PB and an opened GR7 file."""
    from .manual import page

    ops = decode(net)
    rebuilt = matches(net, ops)
    writable = editable and net.image[:2] == b"\x02\x00" and rebuilt
    for op in ops:
        fields = op.pop("fields", [])
        op["editable_operands"] = [f["index"] for f in fields] if writable else []
        for index, token in enumerate(op.get("operands", []), 1):
            if token.startswith("float_bits:"):
                try:
                    value = format(fpx_catalog.decimal_value(int(token[11:], 16)), "f")
                except ValueError:
                    value = None
                op.setdefault("real_constants", []).append(dict(index=index, raw=token, decimal=value))
    result = page(ops, offset, limit) | dict(reassembled=rebuilt)
    if include_flow:
        result["flow"] = flow(ops) if rebuilt else None
        if not rebuilt and matches(net, ops, step_ladder=True):
            result["step_flow"] = flow(ops, step_ladder=True)
    return result


def copy_network(native, name, source_number, number):
    source = native.select(name, source_number)
    target = native.select(name, number)
    check(target.series() == dict(contacts=[], coil=""), "目标必须是普通空行")
    check(source.image[:2] == b"\x02\x00" and source.count, "仅复制带程序步的普通网络")
    ops = decode(source)
    check(
        not any(
            op["mnemonic"] in ("MC", "MCE", "ED", "SUB", "CALL", "LBL", "LOOP", "RET") for op in ops
        ),
        "含跨网络控制指令，不支持单网复制",
    )
    words = assemble(source.image, ops)
    check(words == source.words, "源网络未通过程序字重建")
    raw, new = native.edit_network(name, number, words, source.image[12:])
    saved = new.select(name, number)
    check(matches(saved, decode(saved)), "复制网络重建复核失败")
    return (
        raw,
        new,
        dict(
            pb=name,
            source_number=source_number,
            network=number,
            steps=saved.count,
            source_sha256=source.sha,
            note="保留原地址。请复核重复线圈、定时器和写入目标。",
        ),
    )


def summary(networks):
    counts = Counter()
    rebuilt = with_steps = 0
    structural = unknown = 0
    words = Counter(grid=0, inferred_stack=0, raw=0)
    for nets in networks:
        for net in nets:
            ops = decode(net)
            verified = matches(net, ops)
            rebuilt += verified
            with_steps += verified or matches(net, ops, step_ladder=True)
            structural += any(op.get("structural_only") for op in ops)
            unknown += any(op["source"] == "raw" for op in ops)
            for op in ops:
                counts[op["mnemonic"] or "raw"] += 1
                words[op["source"]] += len(op["words"])
    return dict(
        instruction_count=counts.total(),
        instruction_counts=dict(counts),
        instruction_words=dict(words),
        reassembled_networks=rebuilt,
        reassembled_including_processes=with_steps,
        structural_networks=structural,
        unknown_instruction_networks=unknown,
    )


def set_operand(native, name, number, offset, index, operand):
    net = native.select(name, number)
    rows = decode(net)
    check(matches(net, rows), "网络有未验证的指令，拒绝局部改写")
    item = next((op for op in rows if op["offset"] == offset), None)
    check(item, "需指定网络内一条指令的首字偏移")
    part = next((p for p in item.get("fields", []) if p["index"] == index), None)
    check(part, "操作数只读或编号不符")
    before = item["operands"][index - 1]
    pos = (item["row"] - 1) * 10 + item["column"] - 1 + part["cell"]
    origin = CELL.unpack_from(net.image, 12 + 20 * pos)
    dev, flags = origin[3], origin[5]
    if dev == 45 and isinstance(operand, str) and operand.upper().startswith("REAL#"):
        operand = fpx_catalog.literal_token(operand)
    timer = origin[1] == 11 and part["cell"] == 0
    prefix = "T" if timer else DT_PREFIXES[flags] if dev == 21 else PREFIXES[dev]
    hexadecimal = dev in (29, 42, 45)
    negative = (
        dev == 40
        and flags == 0x2000
        and isinstance(operand, str)
        and re.fullmatch(r"[Kk]-[1-9][0-9]{0,4}", operand)
    )
    if negative:
        start = pos - part["cell"]
        width = (CELL.unpack_from(net.image, 12 + 20 * start)[6] >> 8) & 15
        group = list(CELL.iter_unpack(net.image[12 + 20 * start : 12 + 20 * (start + width)]))
        check(signed_operand_allowed(item["mnemonic"], group), "该指令不支持写入负 K 值")
    check(
        isinstance(operand, str)
        and (
            negative
            or re.fullmatch(
                prefix.upper()
                + (r"[0-9A-D]" if dev == 29 else r"[0-9A-F]{1,8}" if hexadecimal else r"[0-9]{1,10}"),
                operand.upper(),
            )
        ),
        f"仅替换同类同宽的 {prefix} 操作数",
    )
    value = int(operand[len(prefix) :], 16 if hexadecimal else 10)
    if negative:
        value %= 1 << 64
    block = _timer_prefix(value, dev) if timer else operand_code(value, dev, flags)
    check(block and len(block) == part["size"] and value != origin[0], "超出原位宽或操作数没有变化")
    grid, words = bytearray(net.image[12:]), bytearray(net.words)
    struct.pack_into(">Q", grid, pos * 20, value)
    if item["mnemonic"] == "F10":
        first = pos - part["cell"]
        fields = [CELL.unpack_from(grid, 20 * (first + k)) for k in (1, 2, 3)]
        if not any(c[5] for c in fields):
            direct_layout(10, [c[0] for c in fields])
    if item["mnemonic"] == "F11":
        first = pos - part["cell"]
        start, end = (CELL.unpack_from(grid, 20 * (first + k)) for k in (2, 3))
        check(
            (start[3], start[5]) == (end[3], end[5]) and start[0] <= end[0],
            "F11 目标应为同类且起点不大于终点",
        )
    if item["mnemonic"] in ("F32", "F33") and index == 2:
        check(dev not in (40, 42) or value, "F32/F33 常量除数不能为零")
    if item["mnemonic"] in ("F64", "F73", "F74"):
        from . import fpx_text

        args = item["operands"].copy()
        args[index - 1] = field(value, dev, flags)
        fpx_text.check_layout(dict(mnemonic=item["mnemonic"], operands=args), native.profile)
    if item["mnemonic"] == "F95":
        from .fpx_words import dt_limit

        last = dt_limit(native.profile)
        check(last is not None and value + 5 <= last, "F95 目标需要机型支持的六个连续 DT 字")
    if item["mnemonic"] == "F159" and index == 3:
        check(0 <= value <= 3, "F159 端口仅允许 K0..K3")
        item["port"] = value
    if item["mnemonic"] in fpx_catalog.SPECIAL | fpx_catalog.FLOATS:
        args = item["operands"].copy()
        args[index - 1] = field(value, dev, flags)
        fpx_catalog.validate(int(item["mnemonic"][1:]), args)
    from . import fpx_motion

    if item["mnemonic"] in fpx_motion.MOTION:
        args = item["operands"].copy()
        args[index - 1] = field(value, dev, flags)
        fpx_motion.layout(item["mnemonic"], args, native.profile)
    if dev == 18 and (item["mnemonic"] == "F1" or item.get("bits") == 32):
        check(value < 255, "双字 WR 需要连续两个已核实的字")
    struct.pack_into(f">{len(block)}H", words, 2 * (offset + part["start"]), *block)
    raw, new = native.edit_network(name, number, bytes(words), bytes(grid))
    item["operands"][index - 1] = f"T{value}" if timer else field(value, dev, flags)
    item["words"][part["start"] : part["start"] + part["size"]] = [f"{v:04X}" for v in block]
    saved = new.select(name, number)
    check(decode(saved) == rows and matches(saved, rows), "操作数回读与指令边界不一致")
    return (
        raw,
        new,
        dict(
            pb=name,
            network=number,
            offset=offset,
            mnemonic=item["mnemonic"],
            index=index,
            before=before,
            after=item["operands"][index - 1],
        ),
    )
