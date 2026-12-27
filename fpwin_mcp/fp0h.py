"""FP0H 32k CPU records verified against separate Pro7 7.7.4 C32 projects."""

import struct

T = "FP0H 32k C32T/P"
ET = "FP0H 32k C32ET/EP"
MODELS = (T, ET)
ALIASES = {"FP0H_T": T, "FP0H_ET": ET}
FLAGS = {T: 0x10000000, ET: 0x20000000}
DT_LAST = 32764
TASKS = frozenset(("Programs", "Timer Interrupt", *(f"Interrupt {i}" for i in range(8))))
# These entries have a directory record but no table-6 contents in a blank ET.
OPTIONAL = {32: ("", 36, 2), 27: ("FTP客户端", 0, 0)}
ADDRESS = frozenset((554, 556, 557, 558, 568, 569, 570, 633))
SERVER = {
    574: ("FTP服务器", "#0"),
    577: ("登录用户名", ""),
    578: ("登录密码", ""),
    576: ("空闲超时", "300.0"),
    647: ("加密", "#0"),
    648: ("运行不加密连接", "#0"),
    520: ("当盖板打开时，停止SD卡存取操作", "#0"),
    516: ("允许SD卡操作时间", "10.0"),
}


def system(model):
    from .fpxh_defaults import SYSTEM
    from .model_change import DEFAULTS

    for code, name, value, flags in SYSTEM:
        if (
            code in {401, 616, 617, 618}
            or 176 <= code <= 179
            or 426 <= code <= 441
            or 603 <= code <= 613
            or (code == 597 and model == ET)
        ):
            continue
        if code == 410:
            yield 652, "电源ON过程中更新输入", "#0", 0
        yield code, name, "#4" if 410 <= code <= 425 else value, flags
        if model == ET and code == 630:
            for field in (499, 498):
                yield field, *DEFAULTS[field], 0
    if model == ET:
        for code, (name, value) in DEFAULTS.items():
            if code in (640, 499, 498):
                continue
            if code == 1000:
                for field, pair in SERVER.items():
                    yield field, *pair, 0
            yield code, name, value, 0


def matches(raw, model, objects):
    if not (model in MODELS and len(raw) in (726, 730)):
        return False
    kinds = sorted(
        kind
        for _, parent, kind in objects.values()
        if (parent == 36 and kind not in (73, 100)) or kind in (27, 31)
    )
    return (
        kinds == ([25, 27, 31, 32] if model == ET else [25])
        and struct.unpack_from("<I", raw, 22)[0] == (0xFFFFFFFE if len(raw) == 726 else 0xFFFFFFFD)
        and struct.unpack_from("<II", raw, 34) == (FLAGS[model], 0)
        and struct.unpack_from("<I", raw, 362)[0] == 0xC14
        and raw[-10:-8] == b";\0"
        and raw[-4:] == bytes(4)
    )


def objects(defaults, model):
    for key, parent, kind, name, flag, attr in defaults:
        if kind == 31:
            if model == ET:
                yield 57, 0, 27, OPTIONAL[27][0], 0, 0
                yield 58, parent, kind, name, flag, attr
        elif kind == 25 and model == ET:
            yield 55, 36, 32, "", 0, 2
            yield 56, parent, kind, name, flag, attr
        else:
            yield key, parent, kind, name, flag, attr


def configure(blocks, model, empty_network):
    memory = bytearray(blocks[37])
    struct.pack_into("<II", memory, 34, FLAGS[model], 0)
    blocks[37] = bytes(memory)
    allocation = bytearray(blocks[42])
    allocation[1904] = allocation[1920] = 0
    blocks[42] = bytes(allocation)
    if model == ET:
        blocks[56] = blocks.pop(55)
        blocks[58] = empty_network
