"""Build an FP-XH, FP0R or FP0H application without an input project or IDE."""

import base64
import struct
import zlib

from . import additions, fp0h, fp0r
from . import fpxh_defaults as defaults
from .analysis import hash_json
from .catalog import Catalog
from .model_change import DEFAULTS, EMPTY_NETWORK, ET, MODELS, T, _content, _model_header
from .project import PRO775, VERSION, Project, check
from .slots import LEAF, PAGE, USED


def _unpack(value):
    return zlib.decompress(base64.b64decode(value, validate=True))


def _directory(version):
    """Create three empty leaf indexes and reset allocation watermarks."""
    buf = bytearray(_unpack(defaults.DIRECTORY))
    check(len(buf) == 18 * PAGE, "FP-XH 文件目录无效")
    if version == VERSION:
        buf = buf.replace(PRO775.encode(), VERSION.encode())
    for table, meta, width in ((3, 6448, 8), (5, 12993, 8), (7, 19137, 12)):
        ptr = len(buf) + 18
        for field in (28, 72):
            struct.pack_into("<I", buf, meta + field, ptr)
        page = bytearray(PAGE)
        page[:18] = USED + struct.pack("<4I", PAGE, PAGE - 18, table, 0)
        page[30:36] = LEAF
        end = 36 + ((PAGE - 36) // width) * width
        page[end - width + 4 : end] = b"\xff" * (width - 4)
        buf.extend(page)
    end = len(buf)
    buf.extend(b"\xff" * (65536 - end))
    struct.pack_into("<III", buf, 0, len(buf) - 1, 0, end - 1)
    return Catalog(buf)


def blank(version=PRO775, model=ET):
    """Build the GVL, empty navigator and 27 preset tasks before adding any POU."""
    check(version in (VERSION, PRO775), "工程版本应为 7.7.4.0 或 7.7.5.0")
    check(model in MODELS, "新建只支持已核对的 FP-XH 32k ET/T、FP0R 16k/32k 或 FP0H 32k")
    db = _directory(version)
    compact = model in fp0r.MODELS
    high = model in fp0h.MODELS
    if compact or high:
        _model_header(db, ET, model)
    objects = fp0h.objects(defaults.OBJECTS, model) if high else defaults.OBJECTS
    for key, parent, kind, name, flag, attr in objects:
        if compact and kind in (25, 31):
            continue
        db.write(2, struct.pack("<III9xBB", key, parent, kind, flag, attr) + additions._text(name))
    if compact:
        rows = fp0r.system(defaults.SYSTEM, model)
    elif high:
        rows = fp0h.system(model)
    else:
        rows = (*defaults.SYSTEM, *((k, n, v, 0) for k, (n, v) in DEFAULTS.items()))
    for row, (code, name, value, flags) in enumerate(rows, 3):
        raw = (
            additions._text(name)
            + b"\xff" * 4
            + additions._text(value)
            + struct.pack("<IIIH", code, 0xFFFFFFFE, flags, 0)
        )
        db.write(4, struct.pack("<IIIBBI", row, 0, 61, 0, 2, len(raw)) + zlib.compress(raw))
    blocks = {k: _unpack(v) for k, v in defaults.DEFAULT_BLOCKS.items()}
    # A navigator with no active editor, no program names or cached build.
    blocks[3] = struct.pack(
        "<34I",
        0xFFFFFFFE,
        4,
        6,
        7,
        8,
        36,
        38,
        39,
        40,
        *([0] * 8),
        32,
        3,
        0,
        8,
        1,
        4,
        1,
        7,
        1,
        8,
        3,
        0,
        8,
        3,
        0,
        0,
        0,
    ) + struct.pack("<10IH", 43, 52, 41, 0, 42, 0, 53, 0, 0, 1, 64)
    blocks[6] = blocks[7] = bytes(4)
    blocks[9] = blocks[10]
    blocks[50] = b"\xff" * 4
    blocks[54] = defaults.CONNECTION.encode("utf-16le")
    if compact:
        blocks[37] = fp0r.memory(blocks[37], model)
        blocks[42] = fp0r.allocation(model)
        del blocks[55]
    elif high:
        fp0h.configure(blocks, model, EMPTY_NETWORK)
    else:
        blocks[56] = EMPTY_NETWORK
    for key, raw in sorted(blocks.items()):
        _content(db, key, raw)
    p = Project(db.finish())
    if model == T:
        from .model_change import _convert

        p = _convert(p, T)
    check(
        p.plc == model
        and p.version == version
        and p.config.known_layout
        and not p.config.problems
        and not p.tasks
        and not p.sources
        and not p.libraries
        and not p.decls
        and p.cached_steps() is None
        and len(p.task_details) == 27
        and set(p.entries) == {5},
        "空工程目录或机型复核失败",
    )
    return p


def plan(spec):
    """Compile a JSON description into a deterministic file and a source-free review."""
    check(isinstance(spec, dict), "spec 应为对象")
    supported = {
        "model",
        "version",
        "definitions",
        "global_variables",
        "bindings",
        "settings",
        "serial",
        "ethernet",
        "channels",
        "interpolation",
        "charts",
    }
    check(not (spec.keys() - supported), "不支持的新工程参数 " + str(sorted(spec.keys() - supported)))
    model = spec.get("model", "ET")
    aliases = {"ET": ET, "T": T, **fp0r.ALIASES, **fp0h.ALIASES}
    check(isinstance(model, str), "model 应为 " + "、".join(aliases))
    p = blank(spec.get("version", PRO775), aliases.get(model, model))
    if "channels" in spec or "interpolation" in spec:
        from .pmx import channels_plan

        check(p.config.profile, "只有 FP-XH 支持在此设置 PMX 通道或插补")
        _, p = channels_plan(p, {}, spec.get("channels", {}), spec.get("interpolation"), creating=True)
    settings = spec.get("settings", {})
    ports = spec.get("serial", {})
    check(
        isinstance(settings, dict)
        and all(
            isinstance(k, str) and k.startswith(("system:", "connection:", "pmx:")) for k in settings
        ),
        "请使用 system:、connection: 或 pmx: 字段",
    )
    check(isinstance(ports, dict), "serial 应为串口名到参数对象的映射")
    settings = settings.copy()
    for key, value in p.config.ethernet_changes(spec.get("ethernet", {})).items():
        check(key not in settings, "重复设置 " + key)
        settings[key] = value
    for port, fields in ports.items():
        allowed = set(p.config.port_fields.get(port, {}))
        if port in p.config.receive_base:
            allowed.update(("buffer_start", "buffer_words"))
        check(
            isinstance(fields, dict) and fields.keys() <= allowed,
            "未知串口或串口字段",
        )
        for code, value in p.config.serial_changes(port, **fields).items():
            key = "system:" + code
            check(key not in settings, "重复设置 " + key)
            settings[key] = value
    if settings:
        binary = p.render({}, settings=settings)
        p.verify(binary, {}, settings=settings)
        p = Project(binary)
        if p.plc in (ET, fp0h.ET):
            warnings = p.config.ethernet()["warnings"]
            check(not warnings, "；".join(warnings))
    definitions = spec.get("definitions", [])
    variables = spec.get("global_variables", [])
    check(
        isinstance(definitions, list)
        and all(isinstance(d, dict) for d in definitions)
        and isinstance(variables, list),
        "definitions 和 global_variables 应为数组",
    )
    from . import sfc_create

    charts = spec.get("charts", [])
    definitions = [*definitions, *sfc_create.shells(charts)]
    programs = [d.get("name") for d in definitions if d.get("kind") == "PRG"]
    bindings = spec.get("bindings", [dict(task="Programs", program=n) for n in programs])
    check(isinstance(bindings, list), "bindings 应为数组")
    unbound = []
    if definitions or variables or bindings:
        added, p = additions.plan(
            p, {}, definitions=definitions, global_variables=variables, bindings=bindings
        )
        unbound = added["unbound_new_programs"]
    chart_summary = []
    if charts:
        p, chart_summary = sfc_create.create(p, charts)
    report = dict(
        operation="create_pro7_project",
        sha256=p.sha256,
        version=p.version,
        plc=p.plc,
        charts=chart_summary,
        spec_sha256=hash_json(spec),
        libraries={},
        tasks=p.tasks,
        settings=settings,
        channels=spec.get("channels", {}),
        interpolation=spec.get("interpolation", {}),
        objects=[
            dict(
                name=e["name"], kind=e["kind"], language=e.get("language"), variables=len(e["variables"])
            )
            for e in p.entries.values()
        ],
        unbound_new_programs=unbound,
        interrupt_warnings=p.config.interrupt_warnings(),
        requires_full_compile=True,
        compiled_by_mcp=False,
        blank=not definitions and not variables,
        can_save=True,
    )
    return report | dict(plan_sha256=hash_json(report)), p
