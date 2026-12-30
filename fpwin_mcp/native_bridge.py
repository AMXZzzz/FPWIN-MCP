"""Hash-checked local x86 file component for the optional GR7 FPX backend."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from .project import check, digest


def component(library, expected):
    check(os.name == "nt", "此文件后端需要 Windows 和已验证的松下文件组件")
    import win32api
    from win32com.shell import shell, shellcon

    base = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILESX86, None, 0))
    dll = base / "Panasonic-ID SUNX Control" / "Control FPWIN Pro 7" / "Mak" / library
    if library == "PxMewUserIF.dll":
        dll = base / "PxMEWNET" / library
    csc = Path(win32api.GetWindowsDirectory()) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    check(dll.is_file() and dll.resolve() == dll, f"缺少标准目录下的松下组件 {library}")
    actual = digest(dll.read_bytes())
    check(actual in expected, "松下文件组件版本不匹配，未加载")
    check(csc.is_file(), "缺少 Windows .NET Framework 4.x 的 x86 C# 编译器")
    return dll, csc, actual


def build(csc, source):
    src = Path(__file__).resolve().with_name(source)
    temp = tempfile.TemporaryDirectory(prefix="fpwin-codec-")
    helper = Path(temp.name) / src.with_suffix(".exe").name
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
        check(result.returncode == 0 and helper.is_file(), "无法构建本地文件桥接器")
        return temp, helper, digest(helper.read_bytes())
    except BaseException:
        temp.cleanup()
        raise


def run(backend, data, encode, expected_length):
    temp, helper, expected = backend
    check(helper.resolve() == helper and digest(helper.read_bytes()) == expected, "本机桥接器已变化")
    result = subprocess.run(
        [str(helper), "write" if encode else "read"],
        cwd=temp.name,
        input=data,
        capture_output=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    check(
        result.returncode == 0 and len(result.stdout) == expected_length,
        f"松下文件组件处理失败，退出码 {result.returncode}",
    )
    return result.stdout
