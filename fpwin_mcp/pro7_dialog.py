"""Validate the Pro7 startup question. Only a single explicitly approved job may answer it."""

from __future__ import annotations

import ctypes
import hashlib
import re
import time
from ctypes import wintypes
from pathlib import Path

from .project import check, digest


class Approval:
    """A short-lived, host-provided grant, never accepted from tool arguments."""

    def __init__(self, value):
        check(
            isinstance(value, str)
            and re.fullmatch(r"(?:compile|import_gr7|export|snapshot):[a-f0-9]{64}", value),
            "一次性确认应为操作名称、冒号和输入文件的小写 SHA-256",
        )
        self.value = value
        self.expires = time.monotonic() + 300

    def consume(self, operation, sha, libs):
        # Called inside the per-process job lock. A different first job cancels the grant.
        value, self.value = self.value, None
        return bool(not libs and time.monotonic() < self.expires and value == f"{operation}:{sha}")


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
    buttons = []
    questions = []
    for h in controls:
        kind = win32gui.GetClassName(h)
        cid = win32gui.GetDlgCtrlID(h)
        if kind == "Button" and win32gui.IsWindowEnabled(h):
            buttons.append(cid)
        elif kind == "Static" and cid in (-1, 65535):
            questions.append(_read_text(h))
        else:
            check(kind == "Static" and cid == 20, "非标准控件")
    check(
        sorted(buttons) == [6, 7] and len(questions) == 1 and len(controls) in (3, 4), "按钮或文本不符"
    )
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


def _answer(info, hwnd):
    """Target the standard IDYES child of the verified job. Never send keystrokes."""
    import win32gui
    import win32process

    button = win32gui.GetDlgItem(hwnd, 6)
    check(
        button
        and win32gui.GetParent(button) == hwnd
        and win32gui.GetClassName(button) == "Button"
        and win32gui.GetDlgCtrlID(button) == 6
        and win32gui.IsWindowEnabled(button)
        and win32gui.IsWindowVisible(button)
        and win32process.GetWindowThreadProcessId(button)[1] == info["pid"]
        and _matches(_question(info["pid"], hwnd, info["ide_exe"]), info["batch_path"]),
        "确认按钮已变化",
    )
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
    result = ctypes.c_size_t()
    # BM_CLICK, SMTO_ABORTIFHUNG. A timeout must never trigger a second attempt.
    return bool(send(button, 0x00F5, 0, 0, 2, 1200, ctypes.byref(result)))


def confirm_startup(info, proc, script):
    """One attempt from the launching thread while its batch lock is still held."""
    from .pro7 import _sample_progress, commands

    if info.get("startup_confirmation") != "armed":
        return
    info["startup_confirmation"] = "checking"
    try:
        deadline = time.monotonic() + 15
        batch = Path(info["batch_path"])
        check(
            info["pid"] == proc.pid
            and info["batch_locked"]
            and batch.parent.name.startswith(".staging-pro7-")
            and batch.name == "test.scb"
            and commands(info["operation"], str(batch.parent)) == script,
            "任务不匹配",
        )
        while proc.poll() is None and time.monotonic() < deadline:
            sample, dialog = _sample_progress(info)
            check(
                "log_idle_seconds" not in sample and not sample.get("log_unavailable"),
                "已有日志或不可读",
            )
            if sample["phase"] == "waiting_for_log" and not sample.get("window_state_unavailable"):
                time.sleep(0.1)
                continue
            check(
                sample["phase"] == "dialog_before_log" and dialog and len(dialog[2]) == 1,
                "非启动确认阶段",
            )
            check(classify(info, dialog[2], script)["matched"], "确认内容未通过核对")
            again, now = _sample_progress(info)
            check(
                now == dialog
                and again["phase"] == "dialog_before_log"
                and "log_idle_seconds" not in again
                and not again.get("log_unavailable")
                and proc.poll() is None
                and info["batch_locked"]
                and time.monotonic() < deadline,
                "窗口或阶段变化",
            )
            info["startup_confirmation"] = "attempted"
            if _answer(info, dialog[2][0]):
                info["startup_confirmation"] = "sent"
            return
    except Exception:
        # Process exit, stale handles, unsupported language or hung dialog: keep normal IDE workflow.
        pass
    finally:
        if info["startup_confirmation"] == "checking":
            info["startup_confirmation"] = "manual"
