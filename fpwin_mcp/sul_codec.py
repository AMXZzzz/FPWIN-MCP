"""Pro7 user-library framing. Never load an external path supplied by a library."""

from __future__ import annotations

import struct
import zlib
from functools import lru_cache

from . import native_bridge
from .project import MAX_DATA, VERSION, check

DLL_SHA = "4ee555515801fc903dfd197eb83b16a6cb6601a874849eeee8204612cb907f3f"
FRAME = struct.Struct("<2sHI")
BOM = b"\xff\xfe"
FORMATS = (99, 101)
# Exact preamble emitted by a new, unprotected Pro7 user library.
HEADER = f"(*FPWIN Pro:5033386F8EB641EA;;\r\n  VERSION:{VERSION}*)\r\n"


def paths():
    return native_bridge.component("sc_base.dll", DLL_SHA)


def status():
    try:
        dll, _ = paths()
        return dict(
            available=True,
            formats=list(FORMATS),
            version=VERSION,
            codec=str(dll),
            codec_sha256=DLL_SHA,
            ide_required=False,
            vendor_dll=True,
            note="独立读写未保护的 Unicode .sul 副本，无需 .pro。首次读写时在临时目录编译本机桥接器。",
        )
    except (OSError, ValueError, ImportError) as exc:
        return dict(available=False, reason=str(exc), vendor_dll=True)


@lru_cache(maxsize=1)
def bridge():
    return native_bridge.build(paths()[1], "LibraryFileCodec.cs")


def _transport(payload, fmt, size, *, encode):
    expected = (size + 7) & ~7
    check(
        fmt in FORMATS and 0 < size <= MAX_DATA and len(payload) == (size if encode else expected),
        "用户库记录长度或格式无效",
    )
    return native_bridge.run(
        bridge(), struct.pack("<HI", fmt, size) + payload, encode, expected if encode else size
    )


def decode(binary):
    check(len(binary) >= 8, "SUL 文件头被截断")
    bom, fmt, size = FRAME.unpack_from(binary)
    check(bom == BOM and fmt in FORMATS, "仅支持已测的 Unicode .sul 格式 99 和 101")
    check(4 < size <= MAX_DATA and len(binary) == 8 + ((size + 7) & ~7), "SUL 文件长度不匹配")
    raw = _transport(binary[8:], fmt, size, encode=False)
    length = struct.unpack_from("<I", raw)[0]
    check(0 < length <= MAX_DATA and not length % 2, "SUL 正文长度无效")
    stream = zlib.decompressobj()
    try:
        plain = stream.decompress(raw[4:], length + 1)
    except zlib.error as exc:
        raise ValueError("SUL 正文压缩数据损坏") from exc
    check(
        len(plain) == length and stream.eof and not stream.unused_data and not stream.unconsumed_tail,
        "SUL 正文大小或压缩边界不符",
    )
    check(plain.startswith(HEADER.encode("utf-16le")), "不支持受保护或版本不同的用户库")
    text = plain.decode("utf-16le")
    check("\x00" not in text, "SUL 正文含空字符")
    check(_transport(raw, fmt, size, encode=True) == binary[8:], "SUL 记录回编码不符")
    return fmt, text


def encode(text, fmt):
    check(fmt in FORMATS and text.startswith(HEADER) and "\x00" not in text, "用户库格式或文件头异常")
    raw = text.encode("utf-16le")
    check(len(raw) <= MAX_DATA, "用户库正文超过 16 MiB")
    packed = struct.pack("<I", len(raw)) + zlib.compress(raw)
    return FRAME.pack(BOM, fmt, len(packed)) + _transport(packed, fmt, len(packed), encode=True)
