"""Opt-in, process-bound supervision of an interactive Pro7 copy and native CSV export."""

from __future__ import annotations

import secrets
import struct
import subprocess
import time
from pathlib import Path

from . import pro7, project_csv
from .project import Project, check, digest
from .workspace import read_file

EXPORT_ALL = 0x813D
DIALOG = {
    "导出到文件": "export",
    "Export to file": "export",
    "Export to File": "export",
    "进行项目编译": "compile",
    "Compile project": "compile",
}


def _menu_supported(exe):
    """Check both the command ID and its adjacent labels in the installed language resources."""
    for folder, global_name, all_name in (
        ("Res_Eng", "Global variables...", "All project variables..."),
        ("Res_CN", "全局变量...", "全部项目变量..."),
    ):
        path = exe.parent / folder / "sc_res.dll"
        if not path.is_file():
            continue
        marker = (
            struct.pack("<H", 0x813B)
            + (global_name + "\0").encode("utf-16le")
            + struct.pack("<HH", 0x80, EXPORT_ALL)
            + (all_name + "\0").encode("utf-16le")
        )
        if marker in path.read_bytes():
            return True
    return False


class Windows:
    """A target is a live Popen instance, never a PID, HWND or keystroke from a caller."""

    def launch(self, exe, path, sha):
        import win32event

        mutex = win32event.CreateMutex(None, False, r"Local\FPWIN-MCP-Pro7")
        try:
            check(
                win32event.WaitForSingleObject(mutex, 0)
                in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED),
                "另一个 MCP 会话正在使用 Pro7",
            )
            try:
                check(pro7.idle(), "Pro7 已在运行，不接管其他工程")
                check(path.resolve() == path and digest(read_file(path)) == sha, "测试副本已变化")
                return subprocess.Popen(
                    [str(exe), str(path)],
                    cwd=path.parent,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                )
            finally:
                win32event.ReleaseMutex(mutex)
        finally:
            mutex.Close()

    @staticmethod
    def _owned(proc, hwnd):
        import win32process

        return bool(
            hwnd and proc.poll() is None and win32process.GetWindowThreadProcessId(hwnd)[1] == proc.pid
        )

    def observe(self, proc, path):
        import win32gui as gui

        windows = []

        def collect(hwnd, _):
            if gui.IsWindowVisible(hwnd) and self._owned(proc, hwnd):
                title = gui.GetWindowText(hwnd)
                dialog = gui.GetClassName(hwnd) == "#32770"
                if dialog or title.startswith(path.name + " - Control FPWIN Pro"):
                    windows.append((hwnd, title, dialog))
            return True

        gui.EnumWindows(collect, None)
        main = [h for h, _, dialog in windows if not dialog]
        dialogs = [(h, t) for h, t, d in windows if d]
        if len(main) != 1:
            return dict(state="unbound", dialogs=len(dialogs)), ()
        h = main[0]
        state = dict(state="ready", minimized=bool(gui.IsIconic(h)), dialogs=len(dialogs))
        if dialogs or not gui.IsWindowEnabled(h):
            state.update(state="blocked", dialog="other")
            if len(dialogs) == 1 and gui.GetWindow(dialogs[0][0], 4) == h:
                state["dialog"] = DIALOG.get(dialogs[0][1], "other")
        return state, (h, *(d[0] for d in dialogs))

    def act(self, proc, path, handles, action):
        import win32gui as gui

        state, actual = self.observe(proc, path)
        check(actual == handles and state["state"] == "ready", "窗口已切换或被占用")
        main = actual[0]
        check(self._owned(proc, main), "进程已退出")
        if action in {"minimize", "restore", "activate"}:
            gui.ShowWindow(main, 6 if action == "minimize" else 9)
            if action == "activate":
                gui.SetForegroundWindow(main)
        elif action == "close":
            gui.PostMessage(main, 0x10, 0, 0)
        elif action == "export":
            gui.PostMessage(main, 0x111, EXPORT_ALL, 0)
        else:
            raise ValueError("不支持的窗口操作")

    def _control(self, proc, hwnd, class_name, identifiers):
        import win32gui as gui

        found = []

        def collect(child, _):
            if (
                self._owned(proc, child)
                and gui.GetClassName(child).casefold() == class_name
                and gui.GetDlgCtrlID(child) in identifiers
                and gui.IsWindowVisible(child)
                and gui.IsWindowEnabled(child)
            ):
                found.append(child)
            return True

        gui.EnumChildWindows(hwnd, collect, None)
        check(len(found) == 1, "未找到唯一可用的预期控件")
        return found[0]

    def respond(self, proc, path, handles, action, target):
        import ctypes

        import win32gui as gui

        from .pro7_dialog import _read_text

        def verify():
            state, actual = self.observe(proc, path)
            check(
                actual == handles and len(actual) == 2 and state.get("dialog") == action, "对话框已变化"
            )
            return actual[-1]

        dialog = verify()
        if action == "compile":
            question = self._control(proc, dialog, "static", {5220})
            check(_read_text(question).strip() == "当前项目数据已过期。", "仅处理已核对的离线编译提示")
            button = self._control(proc, dialog, "button", {5232})
            check("编译全部" in _read_text(button), "全编译按钮不符")
        else:
            check(action == "export" and target.parent == path.parent, "仅处理本轮的文件导出")
            field = self._control(proc, dialog, "edit", {1001, 1148})
            button = self._control(proc, dialog, "button", {1})
            check(
                _read_text(button).replace("&", "").strip() in {"保存(S)", "保存", "Save"},
                "保存按钮不符",
            )
            verify()
            # Keep the wide string alive through the bounded WM_SETTEXT request.
            filename = ctypes.create_unicode_buffer(str(target))
            gui.SendMessageTimeout(field, 0x000C, 0, ctypes.addressof(filename), 2, 1500)
            check(
                _read_text(field) == str(target) and target.resolve() == target and not target.exists(),
                "输出路径未核对或目标已存在",
            )
        verify()
        check(self._owned(proc, button) and gui.IsChild(dialog, button), "按钮已变化")
        gui.PostMessage(button, 0x00F5, 0, 0)


class Session:
    def __init__(self, ws, backend=None):
        check(not ws.read_only and ws.output, "IDE 窗口功能需要副本输出目录")
        self.ws = ws
        self.backend = backend or Windows()
        self.proc = None
        self.key = self.ticket = self.snapshot = None
        self.target = None

    def open(self, expected_sha256):
        ws = self.ws
        check(not self.proc or self.proc.poll() is not None, "上个 IDE 副本仍在运行")
        check(
            isinstance(ws.current, Project)
            and not ws.dirty
            and not ws.libs
            and not ws.current.libraries,
            "仅打开无外部库且无草稿的 .pro 副本",
        )
        ws._unchanged()
        check(ws.current.sha256 == expected_sha256, "源文件摘要已变化")
        exe, version = pro7.locate()
        check(version == ws.current.version, "请使用与工程相同版本的 Pro7，避免自动升级")
        check(pro7.LOCK.acquire(blocking=False), "其他离线任务正在运行")
        try:
            check(pro7.idle(), "请先保存并关闭已有 Pro7 会话")
            copy = ws._publish(
                "IDE_" + secrets.token_hex(8),
                ws.current,
                dict(
                    operation="pro7_ide_copy",
                    source_sha256=expected_sha256,
                    sha256=expected_sha256,
                    libraries={},
                ),
            )
            self.path = Path(copy["path"])
            self.project = ws.current
            self.supported = _menu_supported(exe)
            self.proc = self.backend.launch(exe, self.path, expected_sha256)
        finally:
            pro7.LOCK.release()
        self.key = secrets.token_hex(16)
        self.target = self.ticket = self.snapshot = None
        return self.status()

    def _observe(self):
        if self.proc.poll() is not None:
            return dict(state="exited", exit_code=self.proc.returncode), ()
        return self.backend.observe(self.proc, self.path)

    def status(self):
        if not self.proc:
            return dict(state="idle")
        self.snapshot = self._observe()
        state, _ = self.snapshot
        self.ticket = secrets.token_hex(16) if state["state"] == "ready" else None
        return state | dict(
            session_id=self.key,
            window_token=self.ticket,
            path=str(self.path),
            source_sha256=self.project.sha256,
            export_supported=self.supported,
            export_path=str(self.target) if self.target else None,
        )

    def _consume(self, key, ticket):
        old, self.ticket = self.ticket, None
        check(old and ticket == old and self.key == key, "窗口凭据已失效，请重新查询")
        check(self.snapshot == self._observe(), "窗口已变化，请重新查询")
        return self.snapshot[1]

    def manage(self, session_id, window_token, action):
        check(
            action in ("minimize", "restore", "activate", "close"), "仅支持最小化、还原、激活或请求关闭"
        )
        handles = self._consume(session_id, window_token)
        self.backend.act(self.proc, self.path, handles, action)
        return self.status() | dict(requested=action)

    def export(self, session_id, window_token, allow_compile=False, timeout=25):
        handles = self._consume(session_id, window_token)
        check(self.supported and not self.target, "未核对导出菜单或本次会话已请求导出")
        check(not self.snapshot[0].get("minimized"), "请先还原窗口")
        self.target = self.path.with_name("Variables_" + secrets.token_hex(8) + ".csv")
        check(self.target.resolve() == self.target and not self.target.exists(), "目标路径已变化")
        self.backend.act(self.proc, self.path, handles, "export")
        deadline = time.monotonic() + timeout
        answered = set()
        while time.monotonic() < deadline:
            state, ids = self._observe()
            if state["state"] == "exited":
                break
            kind = state.get("dialog")
            if kind:
                if kind == "other" or (kind == "compile" and not allow_compile):
                    break
                if kind not in answered:
                    check("export" not in answered and ids[0] == handles[0], "导出步骤异常")
                    self.backend.respond(self.proc, self.path, ids, kind, self.target)
                    answered.add(kind)
            elif self.target.is_file() and state["state"] == "ready":
                return self.verify(session_id)
            time.sleep(0.15)
        return self.status() | dict(verified=False, requires_attention=True, answered=sorted(answered))

    def verify(self, session_id):
        check(self.target and session_id == self.key, "找不到本次导出")
        check(self.target.resolve() == self.target and self.target.is_file(), "本次指定文件尚未生成")
        data = read_file(self.target, 1024004)
        check(data.startswith(b"\xff\xfe"), "请使用 Unicode UTF-16LE 输出")
        text = data.decode("utf-16")
        report, _ = project_csv.plan(self.project, {}, text, expected_path=self.path)
        return dict(
            verified=not report["can_save"],
            csv_path=str(self.target),
            csv_sha256=digest(data),
            matched=report["matched"],
            differences=len(report["changes"]),
            session_id=self.key,
        )


def register(app, ws):
    from mcp.types import ToolAnnotations

    service = Session(ws)
    action = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
    read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    @app.tool(annotations=action)
    def open_pro7_ide_copy(expected_sha256: str) -> dict[str, object]:
        """仅按用户要求在空闲 Pro7 打开当前无外部库 .pro 的随机命名隔离副本，不接管已有窗口。"""
        with ws.lock:
            return service.open(expected_sha256)

    @app.tool(annotations=read)
    def get_pro7_windows() -> dict[str, object]:
        """仅列本会话创建的 Pro7 副本窗口状态。每次查询发一个新的一次性 window_token。"""
        with ws.lock:
            return service.status()

    @app.tool(annotations=action)
    def manage_pro7_window(session_id: str, window_token: str, action: str) -> dict[str, object]:
        """仅操作刚查询的副本窗口。minimize、restore、activate、close。关闭请求不应答保存提示。"""
        with ws.lock:
            return service.manage(session_id, window_token, action)

    @app.tool(annotations=action)
    def export_pro7_ide_csv(
        session_id: str, window_token: str, allow_compile: bool = False
    ) -> dict[str, object]:
        """在副本上执行全部项目变量 CSV 菜单。明确允许离线编译后才传 allow_compile。仅处理本次导出框。"""
        with ws.lock:
            return service.export(session_id, window_token, allow_compile)

    @app.tool(annotations=read)
    def verify_pro7_ide_csv(session_id: str) -> dict[str, object]:
        """复查本次导出文件和打开时的声明。改 CSV 后用 inspect_pro7_variables(owner="*") 核对差异。"""
        with ws.lock:
            return service.verify(session_id)
