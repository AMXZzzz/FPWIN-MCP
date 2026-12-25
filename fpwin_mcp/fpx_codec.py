"""Use Panasonic's local 32-bit codec for the outer FPX container only."""

from __future__ import annotations

import struct
from functools import lru_cache

from . import native_bridge
from .project import check

DLL_VERSIONS = {
    "7d62c66a5887bb22f7f01e8458e86a3e657e0d5f8fdd80365cc3e5636a4bb836": "7.7.4.0",
    "535e8174212f90d5f6ced38dde26f79c327ad3492cbd584ff6e4ffc19c76d2b0": "7.7.5.0",
}
LIMIT = 128 * 1024 * 1024


def paths():
    return native_bridge.component("mew_lib.dll", DLL_VERSIONS)


def status():
    try:
        dll, _, actual = paths()
        return dict(
            available=True,
            backend="panasonic",
            vendor_dll=True,
            codec=str(dll),
            codec_sha256=actual,
            codec_version=DLL_VERSIONS[actual],
            ide_required=False,
            note="仅检查本机文件和版本。首次读正文时在临时目录构建 x86 桥接器，不启动 IDE。",
        )
    except (OSError, ValueError, ImportError) as exc:
        return dict(available=False, backend="panasonic", vendor_dll=True, reason=str(exc))


@lru_cache(maxsize=1)
def bridge():
    return native_bridge.build(paths()[1], "ProjectFileCodec.cs")


def transform(data, *, encode=False):
    """Only the padded payload crosses the pipe. No plaintext project is written to disk."""
    check(0 < len(data) <= LIMIT and len(data) % 16 == 0, "FPX 正文长度异常")
    return native_bridge.run(bridge(), struct.pack("<I", len(data)) + data, encode, len(data))
