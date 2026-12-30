"""Pro7 7.7.5 LD_GR pin order and geometry measured on FP0R16 and FP-XH imports."""

import re

from . import fpx_catalog as catalog
from .fpx_instructions import FUNCTIONS
from .project import check

# Width, native pin tokens. The left-side inputs precede the right-side outputs.
UNARY = "?DEN?D@'s'?AENO?Cd"
BINARY = "?DEN?D@'s1'?Ds2?AENO?Cd"
COUNT = "?DEN?D@'s'?Dn?AENO?Cd"
RANGE = "?AENO?Cd1_Start?Cd2_End"
PINS = {}
for _codes, _width, _pins in (
    ((5, 6), 6, COUNT),
    ((7, 8), 6, BINARY),
    ((60,), 6, "?DEN?D@'s1'?Ds2?AENO"),
    ((61, 345), 7, "?DEN?D@'s1'?Ds2?AENO"),
    ((62, 63, 346), 7, "?DEN?Ds1_In?Ds2_Min?Ds3_Max?AENO"),
    ((96, 97), 7, "?DEN?D@'s1'?Ds2_Start?Ds3_End?AENO"),
    ((69,), 7, "?DEN?D@'s1'?Ds2?Ds3_Mask?AENO?Cd"),
    ((347,), 7, "?DEN?Ds1_Min?Ds2_Max?Ds3_In?AENO?Cd"),
    ((89, 91, 309, 314, 315, 316, 320, 321, 322, 325, 327, 329, 330, 333, 337, 338), 6, UNARY),
    ((105, 106), 6, "?DEN?AENO?Cd"),
    ((90, 92), 7, COUNT),
    ((317, 318, 319, 324, 331, 334, 335, 336), 7, UNARY),
    ((93,), 8, "?DEN?Ds_Start?Dn_Number?AENO?Cd"),
    ((94,), 8, "?DEN?Ds?Dn_Number?AENO?Cd_Start"),
    ((100, 101), 6, "?DEN?Dn?AENO?Cd"),
    ((102, 103), 7, "?DEN?Dn?AENO?Cd"),
    ((108, 109), 7, "?DEN?Dn" + RANGE),
    ((110, 111, 112, 113), 7, "?DEN" + RANGE),
    ((323,), 7, BINARY),
):
    PINS.update(dict.fromkeys((f"F{n}" for n in _codes), (_width, _pins)))

COUNT_LAST = {"F100", "F101", "F102", "F103", "F108", "F109"}
ENDPOINTS = {"F96", "F97", "F108", "F109", "F110", "F111", "F112", "F113"}
EXTENDED_SPANS = ENDPOINTS | {"F8", "F90", "F92", "F93", "F94"}


def expand_ranges(out, spans):
    """Extend DT spans only after the complete network has round-tripped."""
    name, args = out["function"], out["operands"]
    keys = list(spans)
    if name in ENDPOINTS:
        first, end = (spans[k] for k in keys[-2:])
        first.update(
            last=end["last"], operand=first["operand"] + ".." + end["operand"], expanded_by=name
        )
        del spans[keys[-1]]
        return
    _, reads, writes = catalog.layout(name, args)
    incoming = name in ("F92", "F93")
    row = spans[keys[0 if incoming else -1]]
    size = len(reads if incoming else writes)
    if size > 1:
        row.update(last=row["start"] + size - 1, expanded_by=name)


def from_pins(name, args):
    """Convert displayed pins to native GR7 operand order. Re-render checks address widths."""
    if name in COUNT_LAST:
        check(args, "移位框缺少移位次数")
        return [*args[1:], args[0]]
    if name == "F89":
        check(len(args) == 2 and args[0] == args[1], "F89 仅支持从低字原地扩展")
        return args[:1]
    if name == "F309":
        check(len(args) == 2, "F309 参数数量不符")
        raw = catalog.literal_token("REAL#" + args[0])
        value = catalog.decimal_value(int(raw[11:], 16))
        return ["REAL#" + format(value, "f"), args[1]]
    return args


def _operand(code, pos, kind, token):
    if kind == "n":
        return "16#" + token[1:] if token.startswith("H") else token[1:]
    if kind == "f":
        raw = catalog.literal_token(token)
        value = catalog.decimal_value(int(raw[11:], 16))
        check("REAL#" + format(value, "f") == token, "请用规范十进制 REAL# 常量")
        return format(value, f".{max(1, 6 - value.adjusted())}f") if value else "0.0"
    check(re.fullmatch(r"DT(?:0|[1-9][0-9]{0,4})", token), "需要直接 DT 地址")
    if kind == "w":
        return token
    if code < 309 or (code == 330 and pos == 1):
        return "D" + token
    return "R" + token


def box(name, args, x, y):
    code = int(name[1:])
    width, flags = PINS[name]
    catalog.validate(code, args)
    tokens = [
        _operand(code, pos, k, a)
        for pos, (k, a) in enumerate(zip(catalog.FORMATS[code][1], args, strict=True))
    ]
    if name in COUNT_LAST:
        tokens.insert(0, tokens.pop())
    elif name == "F89":
        tokens.insert(0, args[0])
    inputs = flags.count("?D") - 1
    outputs = flags.count("?C")
    check(len(tokens) == inputs + outputs, "LD_GR 引脚数量与操作数不符")
    height = 3 + max(inputs, outputs)
    right = x + width
    title = name + "_" + FUNCTIONS[code][0]
    rows = [f"B(B_F,{title}!,,{x},{y},{right},{y + height},,{flags});"]
    for i, value in enumerate(tokens):
        kind, left, pos = ("B_VARIN", x - 2, i) if i < inputs else ("B_VAROUT", right, i - inputs)
        top = y + 2 + pos
        rows.append(f"B({kind},,{value},{left},{top},{left + 2},{top + 2},);")
    return height, rows
