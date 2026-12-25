"""Portable Pro7 reader/writer for unprotected Unicode user libraries only."""

from __future__ import annotations

import struct
import zlib

from .project import MAX_DATA, VERSION, VERSIONS, check

FRAME = struct.Struct("<2sHI")
BOM = b"\xff\xfe"
# The two ordinary user-library formats use fixed per-version block parameters.
# They are part of the legacy file representation, independent of user credentials.
_PROFILE = {
    99: bytes.fromhex("3930313438353733"),
    101: bytes.fromhex("3634363335383130"),
}
FORMATS = tuple(_PROFILE)
HEADERS = {v: f"(*FPWIN Pro:5033386F8EB641EA;;\r\n  VERSION:{v}*)\r\n" for v in VERSIONS}
HEADER = HEADERS[VERSION]


def header_version(text):
    version = next((v for v, head in HEADERS.items() if text.startswith(head)), None)
    check(version, "不支持受保护或版本不同的用户库")
    return version


# Pro7 orders the four two-bit groups within each byte in reverse order relative
# to standard block I/O. The same permutation converts in either direction.
_PAIR_ORDER = bytes(((b & 3) << 6) | ((b & 12) << 2) | ((b & 48) >> 2) | (b >> 6) for b in range(256))


def _blocks(data, fmt, encode):
    """Legacy file compatibility only. No vendor DLL, subprocess or native fallback."""
    try:
        from cryptography.exceptions import UnsupportedAlgorithm
        from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
        from cryptography.hazmat.primitives.ciphers import Cipher, modes
    except ImportError as exc:
        raise ValueError("独立 SUL 编解码需要 cryptography >= 43") from exc
    try:
        # Identical EDE stages implement the single DES operation used by Pro7.
        cipher = Cipher(TripleDES(_PROFILE[fmt] * 3), modes.ECB())
        ctx = cipher.encryptor() if encode else cipher.decryptor()
        result = ctx.update(data.translate(_PAIR_ORDER)) + ctx.finalize()
    except UnsupportedAlgorithm as exc:
        raise ValueError("本机 cryptography 后端不支持 SUL 所需的旧版文件算法") from exc
    return result.translate(_PAIR_ORDER)


def _transport(payload, fmt, size, *, encode):
    aligned = (size + 7) & ~7
    check(
        fmt in FORMATS and 0 < size <= MAX_DATA and len(payload) == (size if encode else aligned),
        "用户库记录长度或格式无效",
    )
    if encode:
        return _blocks(payload.ljust(aligned, b"\0"), fmt, True)
    decoded = _blocks(payload, fmt, False)
    check(not any(decoded[size:]), "SUL 末尾填充无效")
    return decoded[:size]


def status():
    info = dict(
        backend="portable",
        codec="cryptography",
        formats=list(FORMATS),
        version=VERSION,
        supported_versions=list(VERSIONS),
        ide_required=False,
        vendor_dll=False,
        compiler_required=False,
    )
    # Known results for a synthetic block produced by the former Pro7 file adapter.
    test = bytes(range(8))
    try:
        for fmt, expected in ((99, "028a55a945bf9f6b"), (101, "2947b4b94ba5ddac")):
            data = _transport(test, fmt, len(test), encode=True)
            check(
                data.hex() == expected and _transport(data, fmt, len(test), encode=False) == test,
                f"SUL 格式 {fmt} 自检失败",
            )
    except ValueError as exc:
        return info | dict(available=False, reason=str(exc))
    return info | dict(
        available=True,
        note="格式 99、101 自检通过。可直接读写未保护的 Unicode .sul，无需安装 Pro7 或松下文件组件。",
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
    text = plain.decode("utf-16le")
    header_version(text)
    check("\x00" not in text, "SUL 正文含空字符")
    check(_transport(raw, fmt, size, encode=True) == binary[8:], "SUL 记录回编码不符")
    return fmt, text


def encode(text, fmt):
    check(fmt in FORMATS and "\x00" not in text, "用户库格式或文件头异常")
    header_version(text)
    raw = text.encode("utf-16le")
    check(len(raw) <= MAX_DATA, "用户库正文超过 16 MiB")
    packed = struct.pack("<I", len(raw)) + zlib.compress(raw)
    return FRAME.pack(BOM, fmt, len(packed)) + _transport(packed, fmt, len(packed), encode=True)
