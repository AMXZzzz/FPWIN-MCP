"""Loss-aware 7.7.5 -> 7.7.4 copy planning. Never patch an input file on disk."""

from __future__ import annotations

import re
import struct

from .analysis import hash_json
from .asc import clean
from .project import (
    LADDERS,
    PRO775,
    VERSION,
    Project,
    body_span,
    check,
    digest,
    network_title,
    network_type,
    networks,
    records,
    sections,
    st_code,
    string,
    uint,
)
from .sul import SulLibrary
from .sul_codec import HEADERS

# Panasonic's 7.7.5 release notes. Match calls or graphic instruction types, not text in comments.
NEW_CALLS = re.compile(
    r"(?i)\b(?:E_)?(EQ_REAL|EQ_EPSILON|IS_VALID_(?:BCD|REAL|STRING)|"
    r"(?:FROM|TO)_(?:BIG|LITTLE)_ENDIAN|IsPLCType(?:16|32)Bit|IsIndexRegisterSize16Bit)\b"
)
LITERAL = re.compile(r"'(?:\$[^\r\n]|[^'\r\n$])*'")
LABEL = re.compile(r"(?m)^[ \t]*NETWORK_LABEL[ \t]*:=[ \t]*(.*?)[ \t]*;[ \t]*\r?$")
REFERENCE = r"[^\W\d]\w*(?:(?:\.[^\W\d]\w*)|(?:\[(?:[0-9]+|[^\W\d]\w*)\]))*"
ASSIGN = re.compile(rf"({REFERENCE})\s*:=\s*(.+)", re.S)
# Preserve typed expressions except for a standalone signed INT literal,
# which the legacy LD E_MOVE input rejects in its typed decimal spelling.
DIGITS = r"[0-9](?:_?[0-9])*"
DECIMAL_INT = re.compile(rf"INT#([+-]?{DIGITS})", re.I)
NUMBER = rf"{DIGITS}(?:\.{DIGITS})?(?:[Ee][+-]?{DIGITS})?"
BASED = r"(?:2#[01](?:_?[01])*|8#[0-7](?:_?[0-7])*|16#[a-f0-9](?:_?[a-f0-9])*)"
ATOM = re.compile(
    rf"(?:BOOL#(?:TRUE|FALSE|[01])|REAL#[+-]?{NUMBER}|"
    rf"(?:INT|DINT)#(?:{BASED}|[+-]?{DIGITS})|"
    rf"(?:UINT|UDINT|BYTE|WORD|DWORD)#(?:{BASED}|{DIGITS})|"
    rf"{BASED}|{NUMBER}|{REFERENCE})",
    re.I,
)
BINARY = re.compile(r"(?:<>|>=|<=|[=<>+*/-]|\b(?:AND|OR|XOR|MOD)\b)", re.I)
UNARY = re.compile(r"(?:[+-]|NOT\b)", re.I)
RESERVED = re.compile(
    r"(?:NOT|AND|OR|XOR|MOD|IF|THEN|ELSIF|ELSE|END_IF|RETURN|WHILE|DO|END_WHILE|"
    r"FOR|TO|BY|END_FOR|CASE|OF|END_CASE|REPEAT|UNTIL|END_REPEAT|EXIT)",
    re.I,
)


def _indices(text, indices):
    return all(n.casefold() in indices for n in re.findall(r"\[([^\W\d]\w*)\]", text))


def _compact_references(text):
    # Whitespace may surround a subscript or a field selector, including after
    # comment removal. Keep token boundaries elsewhere (e.g. "a b", "1 . 2").
    text = re.sub(r"(?<=[\w\]])\s*\[\s*", "[", text)
    text = re.sub(r"(?<!\s)\s+\]", "]", text)
    return re.sub(r"(?<=[\w\]])\s*\.\s*(?=[^\W\d])", ".", text)


def _expression(text, indices=()):
    """Validate a side-effect-free expression, retaining the original evaluation order.

    A ladder operand has no escaping for comma-separated function arguments.
    Dynamic subscripts must be simple integer names from this POU.
    """
    if len(text) > 128:
        return False
    depth = pos = 0
    needs_value = True
    sign = False
    while pos < len(text):
        ch = text[pos]
        if ch.isspace():
            pos += 1
            continue
        if needs_value:
            if ch == "(":
                depth += 1
                sign = False
            elif not sign and (unary := UNARY.match(text, pos)):
                sign = True
                pos = unary.end()
                continue
            elif atom := ATOM.match(text, pos):
                if RESERVED.fullmatch(atom[0]) or not _indices(atom[0], indices):
                    return False
                if (literal := DECIMAL_INT.fullmatch(atom[0])) and not -32768 <= int(
                    literal[1]
                ) <= 32767:
                    return False
                needs_value = sign = False
                pos = atom.end()
                continue
            else:
                return False
        elif ch == ")" and depth:
            depth -= 1
        elif binary := BINARY.match(text, pos):
            needs_value = True
            pos = binary.end()
            continue
        else:
            return False
        pos += 1
    return depth == 0 and not needs_value


def incompatible(text, graphic=False):
    """Find compiler features which cannot be silently ported to the older IDE."""
    if graphic:
        a, b = body_span(text)
        text = "\n".join(x for x in text[a:b].splitlines() if not x.lstrip().startswith("B(B_COMMENT,"))
    literal_text = clean(text)
    if any(
        not m[0].isascii() or re.search(r"(?i)\$[89a-f][0-9a-f]", m[0])
        for m in LITERAL.finditer(literal_text)
    ):
        yield "non_ascii_literal", "字符串含非 ASCII 字符或高位转义，需核对 UTF-8 与 Latin-1"
    body = clean(text, True)
    for m in NEW_CALLS.finditer(body):
        if re.match(r"\s*(?:\(|(?:-\d+)?!)", body[m.end() :]) or (
            graphic and re.search(r"B\(B_F(?:B)?,@?$", body[max(0, m.start() - 10) : m.start()])
        ):
            yield "new_instruction", m[1]


def _empty(block):
    a, b = body_span(block)
    rows = [x.strip() for x in block[a:b].splitlines() if x.strip()]
    return all(re.fullmatch(r"L\(1,0,1,\d+\);", line) for line in rows)


def _statements(code, bools, local_names=()):
    """Repeat a guard only when its unaddressed local inputs stay constant in the branch."""
    if re.search(
        r"(?i)\bELSIF\b|\bIF\b(?:(?!\bEND_IF\b).)*?\bIF\b|\bIF\b(?:(?!\bTHEN\b)[^;])*(?:\bOR\b|\bXOR\b|\(|=|<>)",
        code,
        re.S,
    ):
        from .st_conditions import structured_moves

        yield from structured_moves(code, bools, local_names, ASSIGN)
        return
    statements = iter(code[:-1].split(";"))
    for raw in statements:
        statement = raw.strip()
        guard = []
        if re.match(r"(?i)^IF\b", statement):
            branch = re.fullmatch(r"IF\s+(.+?)\s+THEN\s+(.+)", statement, re.I | re.S)
            check(branch, "IF 需要条件和赋值")
            terms = re.split(r"\s+AND\s+", branch[1], flags=re.I)
            check(len(terms) <= 4, "条件赋值最多串联四个触点")
            for t in terms:
                term = re.fullmatch(r"(NOT\s+)?([^\W\d]\w*)", t, re.I)
                check(
                    term
                    and len(term[2]) <= 64
                    and (term[2].casefold() in bools or re.fullmatch(r"[XYR][0-9A-F]", term[2], re.I)),
                    "条件仅支持本 POU 的 BOOL 或直接 X0..XF、Y0..YF、R0..RF",
                )
                guard.append((term[2], "N" if term[1] else ""))
            if len(guard) == 4:
                check(
                    all(key.casefold() in local_names for key, _ in guard),
                    "四触点条件仅支持未绑定地址的局部 BOOL",
                )
            statement = branch[2].strip()
            true_arm = [statement]
            false_arm = []
            for part in statements:
                part = part.strip()
                if part.upper() == "END_IF":
                    break
                other = re.fullmatch(r"ELSE\s+(.+)", part, re.I | re.S)
                if other:
                    check(not false_arm, "IF 包含重复 ELSE")
                    false_arm.append(other[1].strip())
                else:
                    (false_arm if false_arm else true_arm).append(part)
                check(len(true_arm) + len(false_arm) <= 16, "单个 IF 最多转换 16 条赋值")
            else:
                raise ValueError("IF 缺少 END_IF")
            if false_arm or len(true_arm) > 1:
                controls = {k.casefold() for k, _ in guard}
                check(controls <= set(local_names), "多赋值与 ELSE 的条件仅支持未绑定地址的本地 BOOL")
                for arm in true_arm + false_arm:
                    match = ASSIGN.fullmatch(arm)
                    check(
                        match
                        and match[1].casefold() in local_names
                        and match[1].casefold() not in controls,
                        "分支只允许写独立本地变量，不能改变条件或别名",
                    )
                for arm in true_arm:
                    yield guard, arm
                # For A AND B, use disjoint paths (NOT A), (A AND NOT B).
                # A downstream read/modify/write in ELSE must run at most once.
                for j, (name, flag) in enumerate(guard):
                    inverse = guard[:j] + [(name, "" if flag else "N")]
                    for arm in false_arm:
                        yield inverse, arm
                continue
        yield guard, statement


def _moves(block, number, indices=(), bools=(), local_names=()):
    """Use series contacts on EN for supported assignment guards."""
    code = clean(st_code(block)).strip()
    check(code.endswith(";"), "ST 语句缺少结束符")
    out = []
    for guard, statement in _statements(code, bools, local_names):
        m = ASSIGN.fullmatch(_compact_references(statement.strip()))
        check(
            m
            and len(m[1]) <= 128
            and not RESERVED.fullmatch(m[1])
            and m[1].upper() not in ("TRUE", "FALSE")
            and _indices(m[1], indices)
            and _expression(m[2], indices),
            f"第 {number} 网含非简单赋值，不能等价转换为 E_MOVE",
        )
        target, expr = m[1], " ".join(m[2].split())
        # EN does not guarantee lazy evaluation of a ladder input expression.
        if guard:
            check(
                ATOM.fullmatch(expr) and "[" not in expr + target,
                "条件赋值只接受无下标的简单变量或常量，不提前求值表达式",
            )
        if literal := DECIMAL_INT.fullmatch(expr):
            expr = str(int(literal[1]))
        contacts = []
        lines = ["L(1,0,1,5);"]
        end = 1
        for j, (operand, flag) in enumerate(guard):
            start = 3 + 4 * j
            contacts.append(f"B(B_CONTACT,,{operand},{start},2,{start + 2},4,{flag});")
            lines.append(f"L({end},3,{start},3);")
            end = start + 2
        # Leave a full slot between the last contact and the data input.
        x = max(19, end + 6)
        lines.append(f"L({end},3,{x},3);")
        drawing = "".join(s + "\r\n" for s in contacts)
        wires = "".join(s + "\r\n" for s in lines)
        # Pro7 canonicalises generated titles like "ST 2" to "ST2" on save.
        title = network_title(block) or f"ST{number}"
        check(not re.search(r"[;\r\n]", title), "网络标题含分隔符")
        out.append(
            "    NET_WORK\r\n"
            "        NETWORK_TYPE := NWTYPELD ;\r\n"
            "        NETWORK_LABEL :=  ;\r\n"
            f"        NETWORK_TITLE := {title} ;\r\n"
            "        NETWORK_HEIGHT := 5 ;\r\n"
            "        NETWORK_BODY\r\n"
            f"{drawing}"
            f"B(B_F,E_MOVE!,,{x},1,{x + 6},5,,?DEN?D?AENO?C);\r\n"
            f"B(B_VARIN,,{expr},{x - 2},3,{x},5,);\r\n"
            f"B(B_VAROUT,,{target},{x + 6},3,{x + 8},5,);\r\n"
            f"{wires}"
            "        END_NETWORK_BODY\r\n    END_NET_WORK"
        )
    return "\r\n".join(out)


def lower(source, language, indices=(), bools=(), local_names=()):
    """Keep real LD networks. When graphics are just placeholders, retain all ST as one POU."""
    nets = networks(source)
    inline = [i for i, n in enumerate(nets, 1) if network_type(n[0]) == "ST"]
    if not inline:
        return language, source, []
    check(language in ("LD", "FBD"), "带 ST 的 LD_GR 需要人工转换")
    check(
        not any(label.strip() for label in LABEL.findall(source)) and "B(B_JUMP," not in source,
        "含跳转或标签，不能确认同等执行顺序",
    )
    for i in inline:
        block = nets[i - 1][0]
        head = block[: body_span(block)[0]]
        check(
            all(
                re.fullmatch(
                    r"(?:NET_WORK|NETWORK_BODY|NETWORK_(?:TYPE|LABEL|TITLE)\s*:=.*;)", line.strip()
                )
                for line in head.splitlines()
                if line.strip()
            ),
            f"第 {i} 网含未知的 ST 网络属性",
        )
    if all(_empty(n[0]) for n in nets if network_type(n[0]) != "ST"):
        parts = []
        for i, n in enumerate(nets, 1):
            title = network_title(n[0])
            if title:
                check("(*" not in title and "*)" not in title, "标题不能安全转换为注释")
                parts.append(f"(* {i} {title} *)\r\n")
            if network_type(n[0]) == "ST":
                code = st_code(n[0])
                check(
                    not re.search(r"(?i)\b(?:JMP|GOTO|RETURN)\b", clean(code, True)),
                    "ST 含跳转或提前返回，需人工确认",
                )
                parts.append(code)
        body = "".join(parts)
        check(body.strip(), "没有可保留的 ST 正文")
        return "ST", body, inline
    check(language == "LD", "混合 FBD 的图形逻辑无法自动转换")
    for i in reversed(inline):
        n = nets[i - 1]
        source = source[: n.start()] + _moves(n[0], i, indices, bools, local_names) + source[n.end() :]
    return "LD", source, inline


def inspect_sources(project, report, origin):
    changes = {}
    for key, obj in project.entries.items():
        where = dict(file=origin, object=obj["name"], id=key)
        for var in obj["variables"]:
            for code, detail in incompatible(var["initial"]):
                report["blockers"].append(where | dict(code=code, detail=detail, variable=var["name"]))
        if key not in project.sources:
            continue
        src, lang = project.sources[key], obj["language"]
        for kind, part, loc in sections(lang, src):
            try:
                for code, detail in incompatible(part, kind in LADDERS):
                    report["blockers"].append(where | loc | dict(code=code, detail=detail))
            except ValueError as exc:
                report["blockers"].append(where | loc | dict(code="invalid_source", detail=str(exc)))
        if lang not in LADDERS:
            continue
        try:
            indices = {
                v["name"].casefold()
                for v in obj["variables"]
                if v["type"].upper() in ("INT", "UINT", "DINT", "UDINT")
            }
            bools = {v["name"].casefold() for v in obj["variables"] if v["type"].upper() == "BOOL"}
            local_names = {
                v["name"].casefold()
                for v in obj["variables"]
                if v["scope"] == "VAR" and not v["address"]
            }
            new_lang, new_src, inline = lower(src, lang, indices, bools, local_names)
            if inline:
                check(not obj["library"], "请先用兼容库重新生成工程缓存，不能单独转换外部库缓存")
                changes[key] = (new_lang, new_src)
                report["conversions"].append(
                    where
                    | dict(
                        networks=inline,
                        before_networks=obj["networks"],
                        after_networks=len(networks(new_src)) if new_lang != "ST" else 0,
                        method="standalone_st" if new_lang == "ST" else "ld_e_move",
                        guarded_contacts=(
                            new_src.count("B(B_CONTACT,,") - src.count("B(B_CONTACT,,")
                            if new_lang == "LD"
                            else 0
                        ),
                        before_sha256=digest(src.encode()),
                        after_sha256=digest(new_src.encode()),
                    )
                )
        except ValueError as exc:
            report["blockers"].append(where | dict(code="manual_conversion", detail=str(exc)))
    return changes


def _inspect_charts(project, report):
    """Retain the known SFC layout only if every ST child and link is reviewable."""
    from . import sfc
    from .sfc_edit import _check_action_reuse, _check_graph

    for key in project.charts:
        e = project.entries[key]
        where = dict(file="project", object=e["name"], id=key)
        try:
            body = e["body_id"]
            nodes, step_dir = sfc.decode(project.content(body))
            check(not e["library"] and step_dir is not None, "仅支持带步目录的本地 SFC")
            _check_graph(nodes)
            _check_action_reuse(project, body, nodes)
            view = sfc.read_chart(project, e, limit=500)
            check(
                view["next_offset"] is None and not view["unresolved_conditions"],
                "SFC 超过 500 个元素或含未解析的转移条件",
            )
            check(
                all(a["body_id"] is not None for n in view["items"] for a in n.get("actions", [])),
                "SFC 动作引用无法解析",
            )
            check(
                all(n.get("body_language", "ST") == "ST" for n in nodes.values()), "仅支持 ST 转移正文"
            )
            children = sfc._sections(project, body, 9) | sfc._sections(project, body, 10)
            for child, name in children.items():
                check(project.objects[child][2] == 26, f"{name} 需要手动转换为 ST")
                raw = project.content(child)
                text, end = string(raw)
                check(raw[end:] in (b"", b"\0", b"\1") and "\0" not in text, "未知 SFC ST 布局")
                for code, detail in incompatible(text):
                    report["blockers"].append(where | dict(child=name, code=code, detail=detail))
            report["sfc_charts"].append(
                where | dict(transitions=view["transitions"], st_bodies=len(children))
            )
        except ValueError as exc:
            report["blockers"].append(where | dict(code="sfc_layout", detail=str(exc)))
    if any(e.get("language") == "IL" for e in project.entries.values()):
        report["blockers"].append(dict(code="il_body", detail="需人工检查 IL 与目标版本兼容性"))


def _native(project, changes):
    out = bytearray(project.binary)
    for marker in (b"SC!VERS\0\0\0", b"Pro!Vers:\0"):
        offsets = [m.end() for m in re.finditer(re.escape(marker), project.binary)]
        if not offsets and marker.startswith(b"SC!"):
            continue
        check(len(offsets) == 1 and offsets[0] <= 4096, "版本字段不唯一或不在原生文件头")
        at = offsets[0]
        check(out[at : at + 8] == PRO775.encode() + b"\0", "原生版本记录不一致")
        out[at : at + 7] = VERSION.encode()
    sources = project.sources.copy()
    entries = project.entries.copy()
    objects = project.objects.copy()
    for key in project.body_order(changes.keys() | project.ladder_suffixes.keys()):
        obj = project.entries[key]
        check(
            project.ladder_suffixes.get(key, b"\0") == b"\0",
            f"{obj['name']} 的非零图形尾标记无法安全降版",
        )
        body_id = obj["body_id"]
        lang, src = changes.get(key, (obj["language"], sources[key]))
        raw = src.encode("utf-16le")
        if lang == "ST":
            # The native body object's type and payload both change. Keep its ID, header and task.
            (row,) = [r for t, r in records(project.binary) if t == 2 and uint(r.data) == body_id]
            struct.pack_into("<I", out, row.offset + 18 + 8, 26)
            objects[body_id] = (*objects[body_id][:2], 26)
            raw = struct.pack("<I", len(raw) // 2) + raw + b"\x01"
            entries[key] = {k: v for k, v in obj.items() if k != "networks"} | dict(language="ST")
        else:
            entries[key] = obj | dict(networks=len(networks(src)))
        sources[key] = src
        project.write_body(out, obj, raw)
    from .sfc_edit import read_project

    other = read_project(bytes(out))
    project.config.verify(other.config, {})
    check(
        other.version == VERSION
        and not other.ladder_suffixes
        and other.sources == sources
        and other.entries == entries
        and getattr(other, "charts", {}) == getattr(project, "charts", {})
        and other.objects == objects
        and other.tasks == project.tasks
        and other.libraries == project.libraries
        and other.address_comments == project.address_comments
        and other.plc == project.plc,
        "降版后回读与转换计划不一致",
    )
    return other


def plan(project, libs, read_library):
    """Bind a deterministic conversion to the original file, companion hashes and exact candidate."""
    check(isinstance(project, Project) and project.version == PRO775, "请打开已保存的 7.7.5.0 .pro 工程")
    report = dict(
        source_version=project.version,
        target_version=VERSION,
        source_sha256=project.sha256,
        source_cached_steps=project.cached_steps(),
        source_libraries=libs,
        blockers=[],
        conversions=[],
        converted_libraries=[],
        sfc_charts=[],
        normalized_graphic_records=len(project.ladder_suffixes),
        requires_full_compile=True,
        verified_in_target_ide=False,
        note="离线兼容副本沿用旧的编译缓存。E_MOVE 只保留赋值和标题，可能增加程序步数，原 ST 注释保留在源工程。请用 7.7.4 编译全部，核对容量和执行结果。",
    )
    changes = inspect_sources(project, report, "project")
    if getattr(project, "charts", {}):
        _inspect_charts(project, report)
    converted = {}
    for ref, sha in libs.items():
        try:
            check(sha, "配套库缺失或路径不受支持")
            library = SulLibrary(read_library(ref))
            check(library.sha256 == sha, "配套库已变化")
            if library.version != VERSION:
                edits = inspect_sources(library, report, ref)
                check(not edits, "配套库内嵌 ST 需要与工程缓存同步转换")
                text = HEADERS[VERSION] + library.text[len(HEADERS[library.version]) :]
                target = SulLibrary.from_text(library.format_code, text)
                check(
                    target.sources == library.sources and target.entries == library.entries,
                    "降版库回读不一致",
                )
                converted[ref] = target.binary
                report["converted_libraries"].append(ref)
        except (ValueError, OSError) as exc:
            report["blockers"].append(dict(code="library", file=ref, detail=str(exc)))
    candidate = None
    if not report["blockers"]:
        try:
            candidate = _native(project, changes)
        except ValueError as exc:
            report["blockers"].append(dict(code="layout", detail=str(exc)))
    report["libraries"] = libs | {ref: digest(data) for ref, data in converted.items()}
    report["can_save"] = bool(candidate)
    report["candidate_sha256"] = candidate.sha256 if candidate else None
    report["plan_sha256"] = hash_json(report)
    return report, candidate, converted
