"""Observe only a known Pro7 job's startup question. Do not send UI input."""

from __future__ import annotations

import ctypes
import hashlib
from ctypes import wintypes
from pathlib import Path

from .project import check, digest


def _matches(question, path):
    # Only count the exact question, never a substring of an unrelated warning.
    return question.strip() in (
        f"Do you really want to execute batch file '{path}' ?",
        f"Do you really want to execute batch file '{path}'?",
    )


def _read_text(hwnd):
    """Bound the wait for the static question even if the IDE is unresponsive."""
    send = ctypes.WinDLL("user32", use_last_error=True).SendMessageTimeoutW
    send.argtypes = (
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    )
    send.restype = wintypes.LPARAM
    value = ctypes.create_unicode_buffer(512)
    count = ctypes.c_size_t()
    ok = send(hwnd, 13, len(value), ctypes.addressof(value), 2, 120, ctypes.byref(count))
    check(ok and count.value < len(value) - 1, "窗口未响应")
    return value.value


def _question(pid, hwnd, exe):
    import win32api
    import win32gui
    import win32process

    def owned(handle):
        return win32process.GetWindowThreadProcessId(handle)[1] == pid

    proc = win32api.OpenProcess(0x1000, False, pid)
    try:
        check(Path(win32process.GetModuleFileNameEx(proc, 0)) == Path(exe), "IDE 路径不符")
    finally:
        proc.Close()
    owner = win32gui.GetWindow(hwnd, 4)
    check(
        owner
        and owned(owner)
        and owned(hwnd)
        and win32gui.IsWindowVisible(hwnd)
        and win32gui.IsWindowEnabled(hwnd)
        and win32gui.GetClassName(hwnd) == "#32770"
        and win32gui.GetWindowText(hwnd) in ("Warning", "警告"),
        "无法确定窗口归属",
    )
    controls = []

    def child(h, _):
        if win32gui.IsWindowVisible(h):
            check(owned(h) and len(controls) < 6, "非标准确认框")
            controls.append(h)
        return True

    win32gui.EnumChildWindows(hwnd, child, None)
    buttons = set()
    questions = []
    for h in controls:
        kind = win32gui.GetClassName(h)
        cid = win32gui.GetDlgCtrlID(h)
        if kind == "Button" and win32gui.IsWindowEnabled(h):
            buttons.add(cid)
        elif kind == "Static" and cid in (-1, 65535):
            questions.append(_read_text(h))
        else:
            check(kind == "Static" and cid == 20, "非标准控件")
    check(buttons == {6, 7} and len(questions) == 1 and len(controls) in (3, 4), "按钮或文本不符")
    return questions[0]


def _source_matches(source, expected):
    if source.resolve() != source or not source.is_file() or source.stat().st_size > 128 * 1024 * 1024:
        return False
    with source.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest() == expected


def classify(info, dialog_ids, script):
    """Return minimal evidence. Never include window handles or unrelated dialog text."""
    unknown = dict(kind="unverified", matched=False)
    if len(dialog_ids) != 1 or not info.get("batch_locked") or not info.get("ide_exe"):
        return unknown
    batch = Path(info["batch_path"])
    source = Path(info["staged_input_path"])
    if (
        batch.resolve() != source.with_name("test.scb")
        or batch.stat().st_size != len(script)
        or digest(script) != info["batch_sha256"]
        or batch.read_bytes() != script
        or not _source_matches(source, info["source_sha256"])
    ):
        return unknown
    if not _matches(_question(info["pid"], dialog_ids[0], info["ide_exe"]), info["batch_path"]):
        return unknown
    return dict(kind="batch_confirmation", matched=True, requires_confirmation=True)
