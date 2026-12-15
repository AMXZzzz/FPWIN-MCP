"""Use Panasonic's local 32-bit codec for the outer FPX container only."""

from __future__ import annotations

import os
import struct
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from .project import check, digest

DLL_SHA = "7d62c66a5887bb22f7f01e8458e86a3e657e0d5f8fdd80365cc3e5636a4bb836"
LIMIT = 128 * 1024 * 1024


def paths():
    check(os.name == "nt", "原生 FPX 读写需要 Windows 和已验证的松下文件组件")
    import win32api
    from win32com.shell import shell, shellcon

    base = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILESX86, None, 0))
    dll = base / "Panasonic-ID SUNX Control" / "Control FPWIN Pro 7" / "Mak" / "mew_lib.dll"
    csc = Path(win32api.GetWindowsDirectory()) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    check(dll.is_file() and dll.resolve() == dll, "缺少标准目录下的 Pro7 7.7.4.0 松下文件组件")
    check(digest(dll.read_bytes()) == DLL_SHA, "松下文件组件版本不匹配，未加载")
    check(csc.is_file(), "缺少 Windows .NET Framework 4.x 的 x86 C# 编译器")
    return dll, csc


def status():
    try:
        dll, _ = paths()
        return dict(
            available=True,
            backend="panasonic",
            vendor_dll=True,
            codec=str(dll),
            codec_sha256=DLL_SHA,
            ide_required=False,
            note="仅检查本机文件和版本。首次读正文时在临时目录构建 x86 桥接器，不启动 IDE。",
        )
    except (OSError, ValueError, ImportError) as exc:
        return dict(available=False, backend="panasonic", vendor_dll=True, reason=str(exc))


@lru_cache(maxsize=1)
def bridge():
    _, csc = paths()
    src = Path(__file__).resolve().with_name("ProjectFileCodec.cs")
    temp = tempfile.TemporaryDirectory(prefix="fpwin-codec-")
    helper = Path(temp.name) / "ProjectFileCodec.exe"
    try:
        result = subprocess.run(
            [
                str(csc),
                "/nologo",
                "/noconfig",
                "/reference:System.dll",
                "/platform:x86",
                "/optimize+",
                "/target:exe",
                "/out:" + str(helper),
                str(src),
            ],
            cwd=temp.name,
            capture_output=True,
            timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        check(result.returncode == 0 and helper.is_file(), "无法构建 FPX 本地文件桥接器")
        return temp, helper, digest(helper.read_bytes())
    except BaseException:
        temp.cleanup()
        raise


def transform(data, *, encode=False):
    """Only the padded payload crosses the pipe. No plaintext project is written to disk."""
    check(0 < len(data) <= LIMIT and len(data) % 16 == 0, "FPX 正文长度异常")
    temp, helper, expected = bridge()
    check(helper.resolve() == helper and digest(helper.read_bytes()) == expected, "本机桥接器已变化")
    result = subprocess.run(
        [str(helper), "write" if encode else "read"],
        cwd=temp.name,
        input=struct.pack("<I", len(data)) + data,
        capture_output=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    check(
        result.returncode == 0 and len(result.stdout) == len(data),
        f"松下 FPX 文件组件处理失败，退出码 {result.returncode}",
    )
    return result.stdout
