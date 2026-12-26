"""Static F385 call sites. Dynamic operands remain expressions, never evaluated."""

from __future__ import annotations

import re
from bisect import bisect_right

from .analysis import word_count
from .asc import clean
from .pmx import AXIS, CHANNELS, TABLE
from .project import LADDERS, sections

INSTRUCTION = r"(?P<instruction>(?:E_)?F385_(?:Positioning_WriteData(?:_Backup)?|POS_WRITE_DATA))"
CALL = re.compile(r"(?<![\w.])" + INSTRUCTION + r"\s*\(", re.I)
BLOCK = re.compile(r"^\s*B\(B_F(?:B)?,@?" + INSTRUCTION + r"(?:-\d+)?!?,", re.I | re.M)
AREAS = ("COMMON_DATA", "AXIS_INFORMATION", "AXIS_SETTING", "TABLE_DATA")
PORTS = ("s1_channel", "s2_start", "n_number", "s1_area", "d_offset", "s1_writetopersistentmemory")
SCOPE = "扫描独立及内嵌 ST、LD、FBD、LD_GR 指令。ST 按 FP-XH PMX 和声明估算数据区和字段。动态通道、表号和执行条件需另行核对。"
VARIABLE = r"\(\s*(\w+(?:\s*\.\s*\w+)*)\s*\)"
SIZE = re.compile(r"size_of_var\s*" + VARIABLE, re.I)
ADDRESS = re.compile(r"adr_of_var\s*" + VARIABLE, re.I)
TABLE_INDEX = re.compile(r"\(\s*(\w+)\s*-\s*1\s*\)\s*\*\s*10")
SEPARATOR = re.compile(r"[\[\](),;]")


def arguments(text, start):
    values = {}
    depth = 0
    index = 0
    for match in SEPARATOR.finditer(text, start):
        token = match[0]
        if token == ";":
            break
        if token in "([":
            depth += 1
        elif token in ")]" and depth:
            depth -= 1
        elif not depth and token in ",)":
            arg = " ".join(text[start : match.start()].split())
            name, sep, expr = arg.partition(":=")
            if sep:
                values[name.strip().casefold()] = expr.strip()
            elif index < len(PORTS):
                values[PORTS[index]] = arg
            index += 1
            start = match.end()
            if token == ")":
                return values
    return {}


def number(expr):
    if re.fullmatch(r"\d{1,9}", expr):
        return int(expr)
    return None


def variable_type(path, obj, duts):
    fields = obj["variables"]
    for name in path.split("."):
        matches = [v["type"] for v in fields if v["name"].casefold() == name.strip().casefold()]
        if len(matches) != 1:
            return None
        typ = matches[0]
        fields = duts.get(typ.upper(), ())
    return typ.upper()


def words(expr, obj, duts):
    if size := SIZE.fullmatch(expr):
        typ = variable_type(size[1], obj, duts)
        return word_count(typ, duts) if typ else None
    return number(expr)


def layout(obj, duts, src, area_id, start, count):
    """Only label members that match a complete PMX field in both offset and width."""
    addr = ADDRESS.fullmatch(src)
    if not addr or not count or area_id not in (0, 2, 3):
        return {}
    typ = variable_type(addr[1], obj, duts)
    if not duts.get(typ):
        return {}
    offset = number(start)
    info = {"source_type": typ}
    if area_id == 3 and (index := TABLE_INDEX.fullmatch(start)):
        info["table_expression"] = index[1]
        offset = 0
    if offset is None:
        return info
    if area_id == 0:
        by_word = {(0, 1): "channel_mask"}
        by_word.update({(ch + 1, 1): f"CH{ch}.axis.repeat_count" for ch in CHANNELS})
    else:
        schema = AXIS if area_id == 2 else TABLE
        by_word = {
            (spec.word, spec.words): key
            for key, spec in schema.items()
            if spec.bit is None and not spec.common
        }
    members = []
    word = 0
    for var in duts[typ]:
        size = word_count(var["type"], duts)
        if not size or word + size > count:
            break
        dest = offset + word
        if area_id == 3:
            if dest >= 200 or ("table_expression" in info and dest >= 10):
                break
            dest %= 10
        field = by_word.get((dest, size))
        if field:
            members.append(
                dict(source_member=var["name"], source_word=word, words=size, pmx_field=field)
            )
        word += size
    return info | dict(source_fields=members)


def site(obj, args, duts, instruction, **where):
    channel, src, n, area, start, persistence = (args.get(port, "") for port in PORTS)
    if instruction.lower().endswith("_backup"):
        # Pro7 t-0000034693. The sixth operand affects persistence, not the write itself.
        where["backup_expression"] = persistence
        where["backup_requested"] = {"TRUE": True, "FALSE": False, "1": True, "0": False}.get(
            persistence.upper()
        )
    name = area.upper().removeprefix("SYS_POSITIONING_AREA_")
    area_id = (
        AREAS.index(name)
        if area.upper().startswith("SYS_POSITIONING_AREA_") and name in AREAS
        else number(area)
    )
    ch = re.fullmatch(r"SYS_PMX_CHANNEL_([0-5])", channel, re.I)
    count = words(n, obj, duts)
    return dict(
        pou=obj["name"],
        object_id=obj["id"],
        language=obj["language"],
        instruction=instruction,
        **where,
        area=AREAS[area_id] if area_id is not None and area_id < len(AREAS) else None,
        area_expression=area,
        channel=int(ch[1]) if ch else number(channel),
        channel_expression=channel,
        source_expression=src,
        word_count=count,
        **layout(obj, duts, src, area_id, start, count),
        count_expression=n,
        offset=number(start),
        offset_expression=start,
        possible_override=area_id in (0, 2, 3) if area_id is not None else None,
    )


def runtime_writes(project):
    duts = {}
    for obj in project.entries.values():
        if obj["kind"] == "DUT":
            name = obj["name"].upper()
            duts[name] = obj["variables"] if name not in duts else ()
    result = []
    for k, text in project.sources.items():
        if "f385_" not in text.casefold():
            continue
        obj = project.entries[k]
        for kind, part, where in sections(obj["language"], text):
            if kind in LADDERS:
                for match in BLOCK.finditer(part):
                    result.append(site(obj, {}, duts, match["instruction"], **where))
            elif kind == "ST":
                code = clean(part, True)
                lines = [i.start() for i in re.finditer("\n", code)]
                for call in CALL.finditer(code):
                    result.append(
                        site(
                            obj,
                            arguments(code, call.end()),
                            duts,
                            call["instruction"],
                            **where,
                            line=1 + bisect_right(lines, call.start()),
                        )
                    )
    return result


def overlaps(call, region):
    area, channel, start, end = region
    if (
        call["possible_override"] is False
        or call["area"] not in (None, area)
        or (channel is not None and call["channel"] not in (None, channel))
    ):
        return False
    offset = call["offset"]
    count = call["word_count"]
    return offset is None or (offset < end and (count is None or offset + count > start))


def runtime_impact(project, settings):
    keys = [key for key in settings if key.startswith("pmx:")]
    if not keys:
        return None
    regions = {key: project.config.pmx.region(key[4:]) for key in keys}
    hits = []
    for call in runtime_writes(project):
        affected = [key for key, region in regions.items() if overlaps(call, region)]
        if affected:
            targets = set()
            offset = call["offset"]
            for key in affected:
                _, spec = project.config.pmx.offsets[key[4:]]
                if spec.common:
                    name = key[4:]
                else:
                    name = "control_code" if spec.bit is not None else key.rsplit(".", 1)[1]
                # The same field can occur in several tables within one F385 write.
                # A dynamic table expression only identifies a field within a row.
                targets.add((name, regions[key][2] - offset if offset is not None else None))
            members = [
                m
                for m in call.get("source_fields", [])
                if (m["pmx_field"], m["source_word"] if offset is not None else None) in targets
            ]
            hits.append(call | dict(fields=affected, source_fields=members))
    return dict(possible_overrides=hits[:20], total=len(hits), note=SCOPE)
