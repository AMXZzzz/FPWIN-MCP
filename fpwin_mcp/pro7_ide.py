"""Opt-in, process-bound Pro7 copy supervision and checked native variable workflows."""

from __future__ import annotations

import re
import secrets
import struct
import subprocess
import time
from pathlib import Path

from pydantic import StrictBool, StrictInt

from . import ide_csv, pro7, project_csv
from .project import Project, check, digest
from .workspace import read_file

IMPORT_ALL, EXPORT_ALL = 0x813C, 0x813D
REPLACE = (
    re.compile(r"变量 '([^'\r\n]+)'已经存在于全局变量列表里。\n替换存在的变量吗\?"),
    re.compile(
        r"The variable '([^'\r\n]+)' already exists in the global variable list\.\nReplace existing variable\?"
    ),
)
DIALOG = {
    "从文件导入": "import",
    "Import from file": "import",
    "Import from File": "import",
    "导出到文件": "export",
    "Export to file": "export",
    "Export to File": "export",
    "进行项目编译": "compile",
    "Compile project": "compile",
}
CSV_QUESTION = {"导入CSV文件", "Import CSV file"}
CSV_PROGRESS = {"Control FPWIN Pro7", "Control FPWIN Pro 7"}


def _menu_supported(exe, command=EXPORT_ALL):
    """Check both the command ID and its adjacent labels in the installed language resources."""
    for folder, global_name, all_name in (
        ("Res_Eng", "Global variables...", "All project variables..."),
        ("Res_CN", "全局变量...", "全部项目变量..."),
    ):
        path = exe.parent / folder / "sc_res.dll"
        if not path.is_file():
            continue
        marker = (
            struct.pack("<H", 0x813A if command == IMPORT_ALL else 0x813B)
            + (global_name + "\0").encode("utf-16le")
            + struct.pack("<HH", 0x80, command)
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
                if dialog or title.startswith(
                    (path.name + " - Control FPWIN Pro", path.name + "* - Control FPWIN Pro")
                ):
                    windows.append((hwnd, title, dialog))
            return True

        gui.EnumWindows(collect, None)
        main = [h for h, _, dialog in windows if not dialog]
        dialogs = [(h, t) for h, t, d in windows if d]
        if len(main) != 1:
            return dict(state="unbound", dialogs=len(dialogs)), ()
        h = main[0]
        state = dict(
            state="ready",
            minimized=bool(gui.IsIconic(h)),
            maximized=gui.GetWindowPlacement(h)[1] == 3,
            dialogs=len(dialogs),
        )
        if dialogs or not gui.IsWindowEnabled(h):
            state.update(state="blocked", dialog="other")
            if len(dialogs) == 2:
                # 7.7.5 displays a five-button question owned by a disabled
                # progress window. Neither the title nor button ID alone suffices.
                prompts = [d for d, t in dialogs if t in CSV_QUESTION]
                progress = [d for d, t in dialogs if t in CSV_PROGRESS]
                if len(prompts) == len(progress) == 1:
                    child, parent = prompts[0], progress[0]
                    if (
                        gui.GetWindow(parent, 4) == h
                        and gui.GetWindow(child, 4) == parent
                        and not gui.IsWindowEnabled(parent)
                        and gui.IsWindowEnabled(child)
                    ):
                        try:
                            name, _ = self._replacement(proc, child)
                        except (ValueError, OSError):
                            pass
                        else:
                            state.update(dialog="replace", variable=name)
                            return state, (h, parent, child)
            if len(dialogs) == 1 and gui.GetWindow(dialogs[0][0], 4) == h:
                child, title = dialogs[0]
                state["dialog"] = DIALOG.get(title, "other")
                if title in CSV_PROGRESS and not gui.IsWindowEnabled(h):
                    state["dialog"] = "progress"
                if title in {"警告", "确认", "Warning", "Confirmation", "Control FPWIN Pro 7"}:
                    try:
                        name, _ = self._replacement(proc, child)
                    except (ValueError, OSError):
                        pass
                    else:
                        state.update(dialog="replace", variable=name)
        return state, (h, *(d[0] for d in dialogs))

    def act(self, proc, path, handles, action):
        import win32gui as gui

        state, actual = self.observe(proc, path)
        check(actual == handles and state["state"] == "ready", "窗口已切换或被占用")
        main = actual[0]
        check(self._owned(proc, main), "进程已退出")
        if action in {"minimize", "maximize", "restore", "activate"}:
            gui.ShowWindow(main, {"minimize": 6, "maximize": 3}.get(action, 9))
            if action == "activate":
                gui.SetForegroundWindow(main)
        elif action == "close":
            gui.PostMessage(main, 0x10, 0, 0)
        elif action in {"export", "import"}:
            gui.PostMessage(main, 0x111, EXPORT_ALL if action == "export" else IMPORT_ALL, 0)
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

    def _replacement(self, proc, dialog):
        import win32gui as gui

        from .pro7_dialog import _read_text

        # Match only the complete, localized named-variable question. Never "yes to all".
        controls = []

        def collect(child, _):
            if gui.IsWindowVisible(child):
                check(self._owned(proc, child) and len(controls) < 7, "替换窗口控件异常")
                controls.append((gui.GetClassName(child).lower(), gui.GetDlgCtrlID(child), child))
            return True

        gui.EnumChildWindows(dialog, collect, None)
        buttons = {i: h for cls, i, h in controls if cls == "button"}
        native = gui.GetWindowText(dialog) in CSV_QUESTION
        labels = [
            h for cls, i, h in controls if cls == "static" and i in ({5459} if native else {-1, 65535})
        ]
        expected = {1, 2, 7, 5457, 5458} if native else {6, 7}
        icon = 5430 if native else 20
        icons = sum(cls == "static" and i == icon for cls, i, _ in controls)
        check(
            set(buttons) == expected
            and len(labels) == 1
            and icons <= 1
            and len(controls) == len(expected) + 1 + icons,
            "仅允许单个变量的是/否确认框",
        )
        yes = buttons[1 if native else 6]
        question = _read_text(labels[0]).strip().replace("\r\n", "\n")
        match = next((m for pattern in REPLACE if (m := pattern.fullmatch(question))), None)
        check(
            match
            and gui.IsWindowEnabled(yes)
            and _read_text(yes).replace("&", "").strip() in {"是(Y)", "是", "Yes"},
            "未识别变量替换提示",
        )
        return match[1], yes

    def respond(self, proc, path, handles, action, target):
        import ctypes

        import win32gui as gui

        from .pro7_dialog import _read_text

        def verify():
            state, actual = self.observe(proc, path)
            check(
                actual == handles
                and (len(actual) == 2 or (action == "replace" and len(actual) == 3))
                and state.get("dialog") == action,
                "对话框已变化",
            )
            return actual[-1]

        dialog = verify()
        if action == "replace":
            name, button = self._replacement(proc, dialog)
            check(name == target, "当前替换变量与授权不一致")
        elif action == "compile":
            question = self._control(proc, dialog, "static", {5220})
            check(_read_text(question).strip() == "当前项目数据已过期。", "仅处理已核对的离线编译提示")
            button = self._control(proc, dialog, "button", {5232})
            check("编译全部" in _read_text(button), "全编译按钮不符")
        else:
            check(
                action in {"export", "import"}
                and target.parent == path.parent
                and target.suffix == ".csv",
                "仅处理本轮的变量 CSV",
            )
            importing = action == "import"
            field = self._control(proc, dialog, "edit", {1001, 1148})
            button = self._control(proc, dialog, "button", {1})
            check(
                _read_text(button).replace("&", "").strip()
                in ({"打开(O)", "打开", "Open"} if importing else {"保存(S)", "保存", "Save"}),
                "文件操作按钮不符",
            )
            verify()
            # Keep the wide string alive through the bounded WM_SETTEXT request.
            filename = ctypes.create_unicode_buffer(str(target))
            gui.SendMessageTimeout(field, 0x000C, 0, ctypes.addressof(filename), 2, 1500)
            check(
                _read_text(field) == str(target)
                and target.resolve() == target
                and (target.is_file() if importing else not target.exists()),
                "文件路径或状态不符",
            )
        verify()
        if action == "replace":
            check(self._replacement(proc, dialog) == (target, button), "替换目标已变化")
        check(self._owned(proc, button) and gui.IsChild(dialog, button), "按钮已变化")
        gui.PostMessage(button, 0x00F5, 0, 0)


def _identity(path):
    s = path.stat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)


class Session:
    def __init__(self, ws, backend=None):
        check(not ws.read_only and ws.output, "IDE 窗口功能需要副本输出目录")
        self.ws = ws
        self.backend = backend or Windows()
        self.proc = None
        self.key = self.ticket = self.snapshot = None
        self.target = None

    def open(self, expected_sha256, prepare_csv_import=False):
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
        staged = ide_csv.rehearsal(ws.current) if prepare_csv_import else ws.current
        exe, version = pro7.locate()
        check(version == ws.current.version, "请使用与工程相同版本的 Pro7，避免自动升级")
        check(pro7.LOCK.acquire(blocking=False), "其他离线任务正在运行")
        try:
            check(pro7.idle(), "请先保存并关闭已有 Pro7 会话")
            copy = ws._publish(
                "IDE_" + secrets.token_hex(8),
                staged,
                dict(
                    operation="pro7_ide_copy",
                    source_sha256=expected_sha256,
                    sha256=staged.sha256,
                    temporary_gvl_alias=staged is not ws.current,
                    libraries={},
                ),
            )
            self.path = Path(copy["path"])
            self.project = ws.current
            self.source_path = ws.path
            self.staged_sha256 = staged.sha256
            self.reserved = ide_csv.reserves_gvl(staged)
            self.supported = _menu_supported(exe)
            self.import_supported = _menu_supported(exe, IMPORT_ALL)
            self.proc = self.backend.launch(exe, self.path, staged.sha256)
        finally:
            pro7.LOCK.release()
        self.key = secrets.token_hex(16)
        self.target = self.ticket = self.snapshot = None
        self.baseline = self.imported = self.recheck = self.preview = None
        self.export_identity = None
        self.applied_plan = self.matched_csv = None
        return self.status()

    def _observe(self):
        if self.proc.poll() is not None:
            return dict(state="exited", exit_code=self.proc.returncode), ()
        return self.backend.observe(self.proc, self.path)

    def status(self, wait_seconds=0):
        check(type(wait_seconds) is int and 0 <= wait_seconds <= 30, "wait_seconds 范围为 0..30")
        if not self.proc:
            return dict(state="idle")
        deadline = time.monotonic() + wait_seconds
        self.snapshot = self._observe()
        while self.snapshot[0]["state"] == "unbound" and time.monotonic() < deadline:
            if self.snapshot[0].get("dialogs"):
                break
            time.sleep(0.15)
            self.snapshot = self._observe()
        state, _ = self.snapshot
        self.ticket = secrets.token_hex(16) if state["state"] == "ready" else None
        return state | dict(
            session_id=self.key,
            window_token=self.ticket,
            path=str(self.path),
            source_sha256=self.project.sha256,
            staged_sha256=self.staged_sha256,
            temporary_gvl_alias=self.staged_sha256 != self.project.sha256,
            requires_csv_preparation=self.reserved,
            export_supported=self.supported,
            import_supported=self.import_supported,
            import_requested=self.imported is not None,
            verification_path=str(self.recheck) if self.recheck else None,
            export_path=str(self.target) if self.target else None,
        )

    def _consume(self, key, ticket):
        old, self.ticket = self.ticket, None
        check(old and ticket == old and self.key == key, "窗口凭据已失效，请重新查询")
        check(self.snapshot == self._observe(), "窗口已变化，请重新查询")
        return self.snapshot[1]

    def manage(self, session_id, window_token, action):
        check(
            action in ("minimize", "maximize", "restore", "activate", "close"),
            "仅支持最小化、最大化、还原、激活或请求关闭",
        )
        handles = self._consume(session_id, window_token)
        self.backend.act(self.proc, self.path, handles, action)
        return self.status() | dict(requested=action)

    def export(self, session_id, window_token, allow_compile=False, timeout=25, *, verify_import=False):
        handles = self._consume(session_id, window_token)
        check(self.supported and not self.snapshot[0].get("minimized"), "未核对导出菜单或窗口已最小化")
        target = self.path.with_name("Variables_" + secrets.token_hex(8) + ".csv")
        check(target.resolve() == target and not target.exists(), "目标路径已变化")
        if verify_import:
            check(self.imported is not None, "尚未申请原生导入")
            self.matched_csv = None
            self.recheck = target
        else:
            check(not self.target, "本次会话已有原始导出")
            self.target = target
        self.backend.act(self.proc, self.path, handles, "export")
        deadline = time.monotonic() + timeout
        answered = set()
        while time.monotonic() < deadline:
            state, ids = self._observe()
            if state["state"] == "exited":
                break
            # The native menu disables its frame before creating the common
            # dialog and while compiling. Never act during that interval.
            if ids == handles and state["state"] == "blocked" and state.get("dialogs") == 0:
                time.sleep(0.15)
                continue
            kind = state.get("dialog")
            if kind:
                if kind not in {"compile", "export"} or (kind == "compile" and not allow_compile):
                    break
                if kind not in answered:
                    check("export" not in answered and ids[0] == handles[0], "导出步骤异常")
                    self.backend.respond(self.proc, self.path, ids, kind, target)
                    answered.add(kind)
            elif (
                target.is_file()
                and state["state"] == "ready"
                and ids == handles
                and "export" in answered
            ):
                return self.verify(session_id, verify_import, native_export=True)
            time.sleep(0.15)
        return self.status() | dict(verified=False, requires_attention=True, answered=sorted(answered))

    def verify(self, session_id, verify_import=False, *, native_export=False, verify_saved_copy=False):
        target = self.recheck if verify_import else self.target
        check(target and session_id == self.key, "找不到本次导出")
        check(target.resolve() == target and target.is_file(), "本次指定文件尚未生成")
        data = read_file(target, 1024004)
        check(data.startswith(b"\xff\xfe"), "请使用 Unicode UTF-16LE 输出")
        text = data.decode("utf-16")
        expected = self.imported if verify_import else self.project
        report, _ = project_csv.plan(expected, {}, text, expected_path=self.path)
        matched = not report["can_save"]
        if native_export and verify_import and matched and self.applied_plan:
            self.matched_csv = digest(data)
        if native_export and not verify_import and matched and self.baseline is None:
            self.export_identity = _identity(self.path)
            self.baseline = data
        saved = {}
        if verify_saved_copy:
            check(verify_import and matched, "请先完成原生导入并重新导出核对")
            check(self.path.resolve() == self.path, "副本路径已变化")
            try:
                actual = Project(read_file(self.path))
            except PermissionError as exc:
                raise ValueError("Pro7 独占副本，请保存并关闭该测试副本后，在同一 MCP 会话复核") from exc
            saved = pro7.check_contents(expected, actual) | dict(
                saved_copy_verified=True, saved_sha256=actual.sha256, requires_full_compile=True
            )
        return dict(
            verified=matched,
            can_save_checked_copy=bool(verify_import and matched and self.matched_csv == digest(data)),
            against="import_plan" if verify_import else "original",
            **saved,
            csv_path=str(target),
            csv_sha256=digest(data),
            matched=report["matched"],
            differences=len(report["changes"]),
            session_id=self.key,
        )

    def _source_unchanged(self):
        check(
            self.ws.path == self.source_path
            and not self.ws.dirty
            and self.ws.current.sha256 == self.project.sha256,
            "当前工程或草稿已变化，请重新预览",
        )
        self.ws._unchanged()

    def save_checked(self, session_id, plan_sha256, name):
        """Use the checked declarations, never the mutable IDE file or its reassigned IDs."""
        check(
            session_id == self.key
            and self.applied_plan
            and self.applied_plan == plan_sha256
            and self.matched_csv
            and self.recheck,
            "需要按同一计划完成原生导入和重新导出核对",
        )
        self._source_unchanged()
        check(self.recheck.resolve() == self.recheck and self.recheck.is_file(), "复核表路径已变化")
        data = read_file(self.recheck, 1024004)
        check(digest(data) == self.matched_csv, "复核表已变化，请重新导出")
        info, candidate = project_csv.plan(
            self.project, {}, data.decode("utf-16"), expected_path=self.path
        )
        check(
            info["can_save"] and candidate.sha256 == self.imported.sha256, "复核表不能精确复现导入计划"
        )
        return self.ws._publish(
            name,
            candidate,
            info
            | dict(
                plan_sha256=plan_sha256,
                verified_native_csv=True,
                verified_csv_sha256=self.matched_csv,
                uses_ide_saved_project=False,
                temporary_gvl_alias=self.staged_sha256 != self.project.sha256,
            ),
        )

    def _prepare(self, session_id, csv_path):
        check(
            self.import_supported and self.key == session_id and self.baseline and not self.imported,
            "需要本次会话已核对的原始导出及可用导入菜单，每份副本仅可导入一次",
        )
        check(not self.reserved, "原生导入会创建同名 GVL，请重新打开副本并指定 prepare_csv_import=true")
        reason = "IDE 副本已被另行保存或替换"
        check(self.path.resolve() == self.path and _identity(self.path) == self.export_identity, reason)
        try:
            current = read_file(self.path)
        except PermissionError:
            # Pro7 7.7.5 exclusively opens its private copy and leaves a .bak
            # of the pre-compile input. Require both the original and this backup.
            backup = self.path.with_suffix(".bak")
            state, handles = self._observe()
            check(
                state["state"] == "ready"
                and handles
                and self.proc.poll() is None
                and backup.resolve() == backup
                and backup.is_file()
                and digest(read_file(backup)) == self.staged_sha256,
                reason,
            )
            check(_identity(self.path) == self.export_identity and self.export_identity[1], reason)
        else:
            check(digest(current) == self.staged_sha256, reason)
        self._source_unchanged()
        edited, _ = self.ws._csv_input(csv_path)
        return ide_csv.prepare(self.project, self.path, self.key, self.baseline, edited)

    def inspect_import(self, session_id, csv_path):
        self.preview = None
        summary, _, _ = self._prepare(session_id, csv_path)
        self.preview = summary["plan_sha256"]
        return summary

    def import_csv(
        self, session_id, window_token, csv_path, plan_sha256, confirm_replace=False, timeout=25
    ):
        summary, content, candidate = self._prepare(session_id, csv_path)
        check(self.preview == plan_sha256 == summary["plan_sha256"], "请重新预览并核对导入计划")
        handles = self._consume(session_id, window_token)
        check(not self.snapshot[0].get("minimized"), "请先还原窗口")
        target = self.path.with_name("Import_" + secrets.token_hex(8) + ".csv")
        allowed = set(summary["replace_globals"]) if confirm_replace is True else set()
        replaced = []
        file_sent = False
        with ide_csv.pinned(target, content):
            self.preview = None
            self.imported = candidate
            self.backend.act(self.proc, self.path, handles, "import")
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                state, ids = self._observe()
                if not ids or ids[0] != handles[0]:
                    break
                if ids == handles and state["state"] == "blocked" and state.get("dialogs") == 0:
                    time.sleep(0.15)
                    continue
                kind = state.get("dialog")
                if kind == "import" and not file_sent:
                    self.backend.respond(self.proc, self.path, ids, "import", target)
                    file_sent = True
                elif kind == "progress" and file_sent:
                    pass
                elif kind == "replace" and file_sent:
                    name = state.get("variable")
                    if name not in allowed:
                        break
                    self.backend.respond(self.proc, self.path, ids, "replace", name)
                    allowed.remove(name)
                    replaced.append(name)
                elif kind and not (kind == "import" and file_sent):
                    break
                elif file_sent and state["state"] == "ready":
                    break
                time.sleep(0.15)
        current = self.status()
        if file_sent and current["state"] == "ready":
            self.applied_plan = plan_sha256
        return current | dict(
            plan_sha256=plan_sha256,
            import_path=str(target),
            import_sha256=summary["import_sha256"],
            file_submitted=file_sent,
            replace_requested=replaced,
            verified=False,
            requires_attention=not file_sent or current["state"] != "ready",
            next_step="用 export_pro7_ide_csv(verify_import=true) 重新导出并比对。核对通过后用 save_pro7_ide_csv_copy 保留源工程的声明编号，再全编译。不要直接交付 IDE 工作文件。",
        )


def register(app, ws):
    from mcp.types import ToolAnnotations

    service = Session(ws)
    action = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
    read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    @app.tool(annotations=action)
    def open_pro7_ide_copy(
        expected_sha256: str, prepare_csv_import: StrictBool = False
    ) -> dict[str, object]:
        """在空闲 Pro7 打开无外部库的随机命名副本。计划原生导入时指定 prepare_csv_import，允许仅在工作副本临时改名 GVL，避免同名冲突。"""
        with ws.lock:
            return service.open(expected_sha256, prepare_csv_import)

    @app.tool(annotations=action)
    def save_pro7_ide_csv_copy(session_id: str, plan_sha256: str, name: str) -> dict[str, object]:
        """仅在原生导入和重新导出核对通过后，用原工程与已核对的变量表另存副本。保留原列表名及声明编号，仍需全编译。"""
        with ws.lock:
            return service.save_checked(session_id, plan_sha256, name)

    @app.tool(annotations=read)
    def get_pro7_windows(wait_seconds: StrictInt = 0) -> dict[str, object]:
        """本会话副本等待就绪至多 30 秒，弹窗或退出提前返回。每次查询换发一次性 window_token。"""
        with ws.lock:
            return service.status(wait_seconds)

    @app.tool(annotations=action)
    def manage_pro7_window(session_id: str, window_token: str, action: str) -> dict[str, object]:
        """仅操作刚查询的副本窗口。minimize、maximize、restore、activate、close。关闭请求不应答保存提示。"""
        with ws.lock:
            return service.manage(session_id, window_token, action)

    @app.tool(annotations=action)
    def export_pro7_ide_csv(
        session_id: str, window_token: str, allow_compile: bool = False, verify_import: bool = False
    ) -> dict[str, object]:
        """在副本导出全部项目变量。明确允许离线编译后才传 allow_compile。导入后传 verify_import=true 重新导出核对变更。"""
        with ws.lock:
            return service.export(session_id, window_token, allow_compile, verify_import=verify_import)

    @app.tool(annotations=read)
    def verify_pro7_ide_csv(
        session_id: str, verify_import: bool = False, verify_saved_copy: bool = False
    ) -> dict[str, object]:
        """核对已有导出。verify_import=true 核对导入后的第二份导出。副本另行保存后可再启用 verify_saved_copy，复查声明、正文、任务和配置。"""
        with ws.lock:
            return service.verify(session_id, verify_import, verify_saved_copy=verify_saved_copy)

    @app.tool(annotations=read)
    def inspect_pro7_ide_import(session_id: str, csv_path: str) -> dict[str, object]:
        """先在副本导出全部变量，再传编辑表的路径。只改初值和注释，核对自动地址清理、替换名单及计划摘要。"""
        with ws.lock:
            return service.inspect_import(session_id, csv_path)

    @app.tool(annotations=action)
    def import_pro7_ide_csv(
        session_id: str,
        window_token: str,
        csv_path: str,
        plan_sha256: str,
        confirm_replace: StrictBool = False,
    ) -> dict[str, object]:
        """仅在当前副本执行已预览的变量导入。经用户明确同意才传 confirm_replace=true，逐个核对预览中同名全局变量。其余弹窗停下。之后要再导出比对，未自动保存。"""
        with ws.lock:
            return service.import_csv(session_id, window_token, csv_path, plan_sha256, confirm_replace)
