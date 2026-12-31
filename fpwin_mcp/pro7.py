"""Pro7 local batch operations. No arbitrary command or program path from a client."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
import time
from concurrent.futures import Future
from pathlib import Path, PureWindowsPath
from threading import Lock, Thread
from uuid import uuid4

from .analysis import declaration
from .asc import AscProject
from .compile_report import BODY, summarize
from .components import MODULES, diagnose
from .configuration import changed_keys, only_type_time_changed
from .gr7_ladder import imported_program, scan
from .manual_index import installations
from .project import LADDERS, VERSION, VERSIONS, Project, check, digest, network_type, networks
from .workspace import Workspace, read_file, read_project

LOCK = Lock()
NOTICE = "Pro7 将显示执行确认框。请核对本次 .scb 的完整路径。确认后由 IDE 处理隔离副本，不连接 PLC。"
# No project names or input paths in the native command stream.
TEMPLATES = {
    "compile": (
        r"project_open {base}\test.pro",
        "online_rebuild",
        r"scb_echo {base}\results.txt ERRORS=@$errors@",
        r"scb_echo {base}\results.txt WARNINGS=@$warnings@",
        "project_save",
    ),
    "snapshot": (
        r"project_open {base}\test.pro",
        r"project_save_as_project {base}\snapshot.pro",
    ),
    "export": (
        r"project_open {base}\test.pro",
        r"project_export {base}\program.asc",
        r"project_save_as_project {base}\snapshot.pro",
    ),
    "import_gr7": (
        r"project_new_from_file {base}\test.fpx",
        r"project_save_as_project {base}\imported.pro",
    ),
}


def _file_version(path):
    """Read Windows version resources without calling code in the vendor file."""
    import pywintypes
    import win32api

    try:
        info = win32api.GetFileVersionInfo(str(path), "\\")
        hi, lo = info["FileVersionMS"], info["FileVersionLS"]
    except (OSError, pywintypes.error, KeyError):
        return None
    return f"{hi >> 16}.{hi & 65535}.{lo >> 16}.{lo & 65535}"


def _component_inventory(exe, version):
    """Report version evidence separately from IDE availability and actual build results."""
    rows = []
    for name in MODULES:
        file = Path(exe).with_name(name)
        state, actual = "missing", None
        if file.is_file():
            actual = _file_version(file)
            state = "unreadable" if not actual else "match" if actual == version else "different"
        rows.append(dict(file=name, version=actual, state=state))
    return rows


def locate():
    check(os.name == "nt", "需要安装 Windows 版 Control FPWIN Pro 7.7.4 / 7.7.5")
    import pywintypes
    from win32com.shell import shell, shellcon

    # A normal stdio client strips ProgramFiles from the environment.
    roots = []
    for flag in (shellcon.CSIDL_PROGRAM_FILESX86, shellcon.CSIDL_PROGRAM_FILES):
        try:
            roots.append(shell.SHGetFolderPath(0, flag, None, 0))
        except (pywintypes.com_error, pywintypes.error):
            continue
    unsupported = []
    for folder in installations(None, "Control FPWIN Pro 7", roots=dict.fromkeys(roots)):
        path = folder / "Mak" / "fpwinpro.exe"
        if not path.is_file():
            continue
        version = _file_version(path)
        if version in VERSIONS:
            return path.resolve(), version
        unsupported.append(version or "版本无法读取")
    check(not unsupported, f"支持 {', '.join(VERSIONS)}，本机 Pro7 为 {', '.join(unsupported)}")
    raise ValueError("未在松下安装目录找到 FPWIN Pro7")


def idle():
    """Do not pass a job to an already running engineering session."""
    import csv

    import win32api

    tool = Path(win32api.GetSystemDirectory()) / "tasklist.exe"
    out = subprocess.run(
        [str(tool), "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq fpwinpro.exe"],
        check=True,
        capture_output=True,
        timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return not any(
        row and row[0].casefold() == "fpwinpro.exe"
        for row in csv.reader(out.stdout.decode("mbcs", errors="replace").splitlines())
    )


def commands(operation, base):
    # Spaces are not quoted by the SCB interpreter. Percent and @ can expand variables.
    check(operation in TEMPLATES, "不支持的本机操作")
    check(
        re.fullmatch(r"[A-Za-z]:\\[a-zA-Z0-9_~.\\-]{1,195}", base)
        and not any(s in (".", "..", "") for s in base[3:].split("\\")),
        "Pro7 批处理需要不含空格、特殊字符的短绝对路径",
    )
    lines = [r"scb_log_file {base}\run.log", *TEMPLATES[operation], "project_close", "project_quit"]
    return ("\r\n".join(lines) + "\r\n").format(base=base).encode("ascii")


def staging(output):
    """Select an ASCII directory. A Windows short alias can include non-ASCII characters."""
    import pywintypes
    import win32api

    for parent in dict.fromkeys((output, Path(tempfile.gettempdir()).resolve())):
        try:
            for name in (str(parent), win32api.GetShortPathName(str(parent))):
                try:
                    commands("compile", name + r"\.staging-pro7-01234567")
                    return name
                except ValueError:
                    continue
        except (OSError, pywintypes.error):
            continue
    raise ValueError("找不到可用短路径，请把 --output 指向本机简短的英文目录")


def artifact(folder, name, limit=8 * 1024 * 1024):
    path = folder / name
    check(path.is_file() and path.resolve() == path, "本次任务未生成有效的 " + name)
    return read_file(path, limit)


def lines(data):
    return [s.strip() for s in data.decode("utf-16").splitlines() if s.strip()]


LOCATION = re.compile(
    r"[(（]\s*(网格|网络|行|network|line)\s*(\d{1,7})(?:\s*[,，]\s*(?:行|line)\s*(\d{1,7}))?\s*[)）]",
    re.I,
)


def diagnostics(data, project):
    """Link a compiler location back to the saved body. Keep the two spellings separate."""
    where = None
    result = []
    sources = {}
    for key in project.sources:
        name = project.entries[key]["name"].casefold()
        sources[name] = key if name not in sources else None
    nets = {}
    instructions = {}
    for line in lines(data):
        if m := BODY.fullmatch(line):
            where = m[1].strip()
        elif line.startswith("<"):
            where = None
        elif m := re.match(r"(错误|警告|error|warning)\b", line, re.I):
            severity = "error" if m[1].lower() in ("错误", "error") else "warning"
            row = dict(body=where, severity=severity, message=line[:500])
            if code := re.search(r"\bC[0-9]{4,6}\b", line):
                row["code"] = code[0]
            if loc := LOCATION.search(line):
                field = "line" if loc[1].casefold() in ("line", "行") else "network"
                row[field] = int(loc[2])
                if field == "network" and loc[3]:
                    row["line"] = int(loc[3])
            if op := re.search(r"\((F\d+_\w+)(?:\s|\))", line):
                row["reported_instruction"] = op[1]
            key = sources.get((where or "").casefold())
            n = row.get("network", 0)
            if n and key is not None and project.entries[key]["language"] in LADDERS:
                if key not in nets:
                    nets[key] = networks(project.sources[key])
                if n <= len(nets[key]):
                    row["network_type"] = network_type(nets[key][n - 1][0])
                    if row["network_type"] == "ST":
                        result.append(row)
                        continue
                    if (key, n) not in instructions:
                        instructions[key, n] = sorted(
                            {r["instruction"] for r in scan(nets[key][n - 1][0]) if r.get("instruction")}
                        )
                    row["network_instructions"] = instructions[key, n]
            result.append(row)
    return result


def check_contents(before, after):
    """A changed timestamp in just the type record is benign. Retain raw hashes in the result."""
    check(
        before.entries == after.entries
        and before.sources == after.sources
        and getattr(before, "charts", {}) == getattr(after, "charts", {})
        and before.tasks == after.tasks
        and before.task_details == after.task_details
        and before.address_comments == after.address_comments
        and before.libraries == after.libraries,
        "Pro7 保存后程序、任务、地址注释或配套库发生变化",
    )
    x, y = before.config, after.config
    time_only = only_type_time_changed(x.type_record, y.type_record)
    other_blocks = set(changed_keys(x.blocks, y.blocks))
    if time_only:
        other_blocks.discard(x.type_record["key"])
    check(
        not other_blocks
        and x.plc == y.plc
        and x.model_code == y.model_code
        and x.stamp["fields"] == y.stamp["fields"]
        and x.problems == y.problems,
        "Pro7 保存后机型或配置发生变化，不能确认编译结果对应输入",
    )
    return dict(same_configuration=x.sha256 == y.sha256, type_block_time_only=time_only)


def check_export(native, exported):
    """ASC drops the selected network and adds a line terminator to ST bodies."""

    def data(project):
        objects = {}
        for key, e in project.entries.items():
            if e["library"]:
                continue
            identity = (e["kind"], e["name"])
            check(identity not in objects, "导出对象重名")
            text = project.sources.get(key, "")
            if e.get("language") in LADDERS:
                head, sep, tail = text.partition("END_WORKSPACE")
                head = re.sub(r"(?m)^[ \t]*ACTIVE_NETWORK\s*:=\s*\d+\s*;[ \t]*\r?\n", "", head)
                text = head + sep + tail
            if e.get("language") == "SFC":
                from .sfc_asc import signature

                text = signature(project, e)
            else:
                text = text.rstrip("\r\n")
            objects[identity] = (
                e.get("language"),
                e.get("return_type"),
                declaration(e),
                text,
            )
        return objects

    # Hidden task slots are not exported. Require all bound tasks and compare every visible record.
    native_tasks = {t["name"]: (t["single"], t["interval"], t["priority"]) for t in native.task_details}
    check(
        native.tasks.keys() <= exported.exported_tasks.keys()
        and all(native_tasks.get(k) == v for k, v in exported.exported_tasks.items()),
        "ASC 任务触发条件、周期或优先级不同",
    )
    check(
        exported.full_exports
        and native.version == exported.version
        and native.tasks == exported.tasks
        and data(native) == data(exported),
        "ASC 导出的对象、任务、声明或正文未通过核对",
    )


def finish(operation, folder, script, source, ide_version=VERSION):
    check(operation in TEMPLATES, "未知 IDE 操作")
    log = artifact(folder, "run.log")
    history = lines(log)
    plan = script.decode("ascii").splitlines()[1:]
    check(history[-2:] == ["project_close", "project_quit"], "Pro7 任务未执行到结束")
    common = dict(
        operation=operation,
        source_sha256=source.sha256,
        pro7_version=ide_version,
        batch_sha256=digest(script),
        batch_log_sha256=digest(log),
    )
    if operation == "compile":
        common.update(source_version=source.version, same_ide_version=source.version == ide_version)
    if operation in ("snapshot", "export"):
        check(
            history == plan and digest(artifact(folder, "test.pro", 128 * 1024 * 1024)) == source.sha256,
            "导出日志或临时原件不符",
        )
        project = read_project(artifact(folder, "snapshot.pro", 128 * 1024 * 1024))
        same = check_contents(source, project)
        saved = (
            common
            | same
            | dict(source_version=source.version, compiled_by_mcp=False, requires_full_compile=True)
        )
        if operation == "snapshot":
            return project, saved | dict(state="saved_snapshot")
        exported = AscProject(artifact(folder, "program.asc", 16 * 1024 * 1024), ".asc")
        check_export(project, exported)
        return project, saved | dict(
            state="exported",
            export_file="program.asc",
            export_sha256=exported.sha256,
            verified_objects=len(exported.entries),
            verified_tasks=exported.tasks,
            verified_sfc_charts=len(exported.asc_charts),
            verified_sfc_bodies=len(exported.asc_bodies),
        )
    if operation == "import_gr7":
        check(history == plan, "导入记录与任务不符")
        check(
            digest(artifact(folder, "test.fpx", 128 * 1024 * 1024)) == source.sha256,
            "导入的 .fpx 副本已变化",
        )
        converted = Project(artifact(folder, "imported.pro", 128 * 1024 * 1024))
        check(not converted.libraries, "导入结果含未验证的外部库")
        stats = imported_program(converted)
        return converted, common | dict(
            state="converted",
            compiled_by_mcp=False,
            requires_full_compile=True,
            plc=converted.plc,
            application_networks=stats["application_networks"],
            networks_by_role=stats["networks_by_role"],
            bodies=len(stats["programs"]),
            address_comments=stats["address_comments"],
            note=stats["note"],
        )
    check(history[:2] == plan[:2] and history.count("online_rebuild") == 1, "缺少本次完整重建记录")
    results = lines(artifact(folder, "results.txt", 4096))
    check(
        len(results) == 2
        and re.fullmatch(r"ERRORS=[0-9]{1,7}", results[0])
        and re.fullmatch(r"WARNINGS=[0-9]{1,7}", results[1]),
        "缺少原生编译统计",
    )
    expected = [s.split("@$")[0] + v.split("=")[1] for s, v in zip(plan[2:4], results, strict=True)]
    check(history[-5:] == [*expected, *plan[4:]], "编译结果与当前批处理日志不一致")
    report = artifact(folder, "_err_box.log")
    check(
        history[2:-5]
        == [
            "-------------- error list box content --------------",
            *lines(report),
            "----------------------------------------------------",
        ],
        "批处理与消息窗内容不一致",
    )
    info = summarize(report, source, False)
    check(
        results == [f"ERRORS={info['errors']}", f"WARNINGS={info['warnings']}"], "编译统计和消息窗不一致"
    )
    check(not info["unmatched_bodies"], "编译记录包含源工程以外的本体")
    result = common | dict(
        errors=info["errors"],
        warnings=info["warnings"],
        steps=info["steps"],
        matched_bodies=info["matched_bodies"],
        diagnostics=diagnostics(report, source),
        messages_sha256=digest(report),
        compiled_by_mcp=True,
    )
    if result["errors"]:
        return None, result | dict(state="compile_errors", passed=False)
    listing = folder / "T_.out"
    check(listing.is_file() and listing.resolve() == listing, "缺少编译器输出")
    with listing.open("rb") as f:
        check("RebuildProject" in f.read(512).decode("utf-16", errors="ignore"), "未验证完整重建标记")
    compiled = read_project(artifact(folder, "test.pro", 128 * 1024 * 1024))
    same = check_contents(source, compiled)
    result["steps_source"] = "compiler_log" if result["steps"] is not None else None
    if result["steps"] is None and compiled.cached_steps() is not None:
        result.update(steps=compiled.cached_steps(), steps_source="rebuilt_rom_download")
    return compiled, result | same | dict(state="compiled", passed=True, requires_full_compile=False)


def launch(job, exe, folder, base, script):
    """Reserve the desktop across stdio server processes and hold the script read-only."""
    import win32con
    import win32event
    import win32file

    # Launch a native CLI operation. The IDE owns its confirmation dialog.
    task = folder / "test.scb"
    with task.open("xb") as f:
        f.write(script)
    mutex = win32event.CreateMutex(None, False, r"Local\FPWIN-MCP-Pro7")
    try:
        check(
            win32event.WaitForSingleObject(mutex, 0)
            in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED),
            "其他 MCP 连接正在运行 Pro7 任务",
        )
        try:
            check(idle(), "Pro7 已启动，未执行本次任务")
            handle = win32file.CreateFile(
                str(task),
                win32con.GENERIC_READ,
                win32con.FILE_SHARE_READ,
                None,
                win32con.OPEN_EXISTING,
                win32con.FILE_ATTRIBUTE_NORMAL,
                None,
            )
            try:
                check(artifact(folder, "test.scb", 8192) == script, "批处理文件已变化")
                proc = subprocess.Popen(
                    [str(exe), "/batch", base + r"\test.scb"],
                    cwd=folder,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                )
                job.update(pid=proc.pid, batch_locked=True, ide_exe=str(exe))
                if job.get("startup_confirmation") == "armed":
                    from .pro7_dialog import confirm_startup

                    confirm_startup(job, proc, script)
                code = proc.wait()
            finally:
                job["batch_locked"] = False
                handle.Close()
        finally:
            win32event.ReleaseMutex(mutex)
    finally:
        mutex.Close()
    check(code == 0, f"Pro7 退出码 {code}，未确认完成")
    check(artifact(folder, "test.scb", 8192) == script, "批处理文件已变化")


def execute(snapshot, operation, job, exe, folder, base, script):
    """Called only with the private copy and the fixed script selected above."""
    launch(job, exe, folder, base, script)
    project, result = finish(operation, folder, script, snapshot.opened, job["pro7_version"])
    snapshot._unchanged()
    if project is None:
        return result
    for rel, sha in snapshot.libs.items():
        check(digest(read_file(snapshot._library(folder / "test.pro", rel))) == sha, "临时配套库已变化")
    # Do not persist diagnostic text (potentially program expressions) in review.json.
    messages = result.pop("diagnostics", None)
    saved = snapshot._publish(
        "Pro7_" + job["job_id"],
        project,
        result
        | dict(
            job_id=job["job_id"],
            libraries=snapshot.libs,
            changed=[],
            sha256=project.sha256,
            output_version=project.version,
        ),
        exported=artifact(folder, "program.asc", 16 * 1024 * 1024) if operation == "export" else None,
    )
    if operation == "export":
        saved["export_path"] = str(Path(saved["path"]).with_name(saved["export_file"]))
    return saved if messages is None else saved | dict(diagnostics=messages)


def _log_stage(path):
    """Only expose known commands, never arbitrary lines or source text."""
    with path.open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024)
    if not raw.startswith(b"\xff\xfe"):
        return None
    commands = raw.decode("utf-16le", errors="ignore").lstrip("\ufeff").splitlines()
    known = {cmd.split()[0] for ops in TEMPLATES.values() for cmd in ops} | {
        "project_close",
        "project_quit",
    }
    return next((s.split()[0] for s in reversed(commands) if s and s.split(" ", 1)[0] in known), None)


def _window_counts(pid):
    """Inspect only the current job's top-level windows. No window text or UI input."""
    import win32gui
    import win32process

    counts = dict(visible=0, dialogs=0, disabled=0, windows=[])
    dialogs = []

    def visit(hwnd, _):
        if win32process.GetWindowThreadProcessId(hwnd)[1] == pid and win32gui.IsWindowVisible(hwnd):
            counts["visible"] += 1
            dialog = win32gui.GetClassName(hwnd) == "#32770"
            if dialog:
                dialogs.append(hwnd)
            enabled = bool(win32gui.IsWindowEnabled(hwnd))
            counts["dialogs"] += int(dialog)
            counts["disabled"] += int(not enabled)
            if len(counts["windows"]) < 16:
                owner = win32gui.GetWindow(hwnd, 4)
                owned = bool(owner and win32process.GetWindowThreadProcessId(owner)[1] == pid)
                counts["windows"].append(
                    dict(
                        kind="dialog" if dialog else "window",
                        enabled=enabled,
                        owned=owned,
                        modal=bool(dialog and owned and not win32gui.IsWindowEnabled(owner)),
                        minimized=bool(win32gui.IsIconic(hwnd)),
                    )
                )
        return True

    win32gui.EnumWindows(visit, None)
    # Detect a replacement even if the count never drops between samples. Keep IDs private.
    counts["_dialog_ids"] = tuple(dialogs)
    return counts


def _log_path(info):
    # batch_path can use an 8.3 alias. The input copy is in the resolved staging directory.
    return Path(info.get("staged_input_path", info["batch_path"])).with_name("run.log")


def _sample_progress(info):
    """Check only file metadata and window presence while waiting. Do not infer consent."""
    now = time.time()
    out = dict(
        elapsed_seconds=max(0, int(now - info["started_at"])),
        log_bytes=0,
        windows=None,
        waiting_for_operator=False,
    )
    try:
        path = _log_path(info)
        attrs = path.stat()
        if stat.S_ISREG(attrs.st_mode) and path.resolve() == path:
            out["log_bytes"] = attrs.st_size
            out["log_idle_seconds"] = max(0, int(now - attrs.st_mtime))
        else:
            out["log_unavailable"] = True
    except FileNotFoundError:
        pass
    except OSError:
        out["log_unavailable"] = True
    if "pid" not in info:
        out["phase"] = "starting"
        return out, None
    if info.get("batch_locked") is False:
        out["phase"] = "verifying"
        out["hint"] = "Pro7 已退出，正在核对本次任务结果。"
        return out, None
    ids = ()
    try:
        out["windows"] = _window_counts(info["pid"]).copy()
        ids = out["windows"].pop("_dialog_ids", ())
    except Exception:
        # Windows may disappear between enumeration and inspection.
        out["window_state_unavailable"] = True
    dialogs = (out["windows"] or {}).get("dialogs", 0)
    if dialogs:
        if out.get("log_unavailable"):
            out["phase"] = "dialog_log_unavailable"
            out["hint"] = "无法判断批处理进度，请单独核对 Pro7 弹窗。"
        elif out["log_bytes"]:
            out["phase"] = "dialog_during_batch"
            out["hint"] = "批处理已有日志，请单独核对本次 Pro7 弹窗，不要沿用启动时的确认。"
        else:
            out["phase"] = "dialog_before_log"
            out["hint"] = "尚无批处理日志。若是执行确认框，请核对完整 batch_path 和 batch_plan。"
    elif out["log_bytes"]:
        out["phase"] = "batch_log_started"
        out["hint"] = "Pro7 已开始写入批处理日志，请等待任务完成。"
    else:
        out["phase"] = "waiting_for_log"
    out["waiting_for_operator"] = bool(dialogs)
    out["log_stalled"] = bool(out.get("log_idle_seconds", 0) >= 60 and not dialogs)
    return out, (out["phase"], dialogs, ids) if dialogs else None


def _new_dialog(previous, current):
    """A closed child dialog or a change in enumeration order need not wake the client."""
    if not previous or not current:
        return bool(current)
    old_phase, old_count, old_ids = previous
    phase, count, ids = current
    return phase != old_phase or count > old_count or bool(set(ids).difference(old_ids))


def progress(info, sample=None, dialog=None):
    """Read the log or verify the script and input once per reply, outside the poll loop."""
    if sample is None:
        sample, dialog = _sample_progress(info)
    out = sample
    if dialog and out["phase"] == "dialog_before_log":
        ids = dialog[2]
        if info.get("ide_exe") and info.get("batch_locked") and ids:
            from .pro7_dialog import classify

            try:
                script = commands(info["operation"], str(Path(info["batch_path"]).parent))
                out["dialog"] = classify(info, ids, script)
            except Exception:
                # A window can disappear between enumeration and reading its controls.
                out["dialog"] = dict(kind="unverified", matched=False)
            if info.get("startup_confirmation") in ("armed", "checking", "attempted", "sent"):
                out["hint"] = (
                    "本任务有一次性启动授权，请先等待状态更新，避免重复确认。若提示仍存在，请单独核查。"
                )
            elif out["dialog"]["matched"]:
                out["hint"] = "已匹配本任务的启动确认框、锁定脚本和输入摘要。请核对计划后确认。"
            else:
                out["hint"] = "无法确认此弹窗属于本任务的启动提示，请单独检查。"
    if "log_idle_seconds" in out:
        try:
            out["last_command"] = _log_stage(_log_path(info))
        except OSError:
            out["log_unavailable"] = True
    return out


def _buffer_check(p, issues, read_only=False):
    """Report potential address reuse, independently of serial mode and runtime control flow."""
    from . import gr7_ladder as ld

    def warn(port, code, detail):
        issues.append(dict(code=code, level="warning", port=port, detail=detail))

    buffers = p.config.serial_receive_buffers(read_only)
    active = {}
    for port, entry in buffers.items():
        if entry["status"] in ("unknown", "out_of_range"):
            warn(port, "serial_buffer_unknown", f"{port} 接收缓冲区字段不可识别或超出机型 DT 范围")
        if entry["status"] != "configured":
            continue
        if not entry["matching_globals"]:
            warn(
                port,
                "serial_buffer_unmatched",
                f"{port} 接收缓冲区 DT{entry['start']} 至 DT{entry['last']} 未识别到匹配的 GVL 固定地址声明",
            )
        entry.update(overlap_count=0, overlaps=[])
        active[port] = entry
    if not active:
        return buffers
    items = [e for e in p.entries.values() if e.get("language") == "LD_GR" and not e["library"]]
    for item, number, text in ld.iter_networks(p, items):
        if network_type(text) != "LD_GR":
            continue
        for span in ld.dt_ranges(text):
            for entry in active.values():
                lo = max(entry["start"], span["start"])
                hi = min(entry["last"], span["last"])
                if lo <= hi:
                    entry["overlap_count"] += 1
                    if len(entry["overlaps"]) < 20:
                        entry["overlaps"].append(
                            dict(
                                name=item["name"],
                                network=number,
                                first_shared=lo,
                                last_shared=hi,
                                **span,
                            )
                        )
    for port, entry in active.items():
        if entry["overlap_count"]:
            warn(
                port,
                "ld_gr_buffer_overlap",
                f"{port} 接收缓冲区与 {entry['overlap_count']} 处 LD_GR 操作数范围相交。"
                "请核对串口模式和用途，相交不代表运行时发生覆盖。",
            )
    return buffers


def build_matrix(ws, ide):
    """Preflight a saved input. A native full build is a separate explicit operation."""
    from .analysis import validate
    from .gr7_ladder import conversion_notes_only
    from .project import PRO775
    from .sfc import read_chart

    p = ws.current
    check(isinstance(p, Project) and not ws.dirty, "请先打开已保存且无草稿的原生 Pro7 工程")
    ws._unchanged()
    issues = validate(p, p.sources, ws.libs)
    buffers = _buffer_check(p, issues, ws.read_only)
    if p.config.known_layout and {556, 557, 558} <= p.config.rows.keys():
        network = p.config.ethernet()
        issues.extend(
            dict(level="error", code="ethernet_network", detail=message)
            for message in network["warnings"]
        )
        issues.extend(
            dict(level="warning", code="ethernet_buffer", detail=message)
            for message in network["advisories"]
        )
    bound = {name.casefold() for names in p.tasks.values() for name in names}
    for e in p.entries.values():
        if (
            e["kind"] == "PRG"
            and not e["library"]
            and e["name"].casefold() not in bound
            and not conversion_notes_only(p, e)
        ):
            issues.append(dict(code="unbound_program", object=e["name"], level="warning"))
        if e.get("language") == "SFC":
            chart = read_chart(p, e, limit=1)
            if chart["transitions"] != chart["linked_transitions"] or chart["unresolved_conditions"]:
                issues.append(dict(code="unresolved_sfc", object=e["name"], level="warning"))
    versions = []
    for version in (VERSION, PRO775):
        direct = VERSIONS.index(p.version) <= VERSIONS.index(version)
        row = dict(
            version=version,
            route="direct" if p.version == version else "upgrade_copy" if direct else "blocked",
            installed=version == ide.get("version"),
            compiled=False,
            blockers=[],
        )
        if not direct:
            if p.version == PRO775:
                report, _, _ = ws.downgrade_plan()
                if report["can_save"]:
                    row.update(
                        route="downgrade_copy",
                        plan_sha256=report["plan_sha256"],
                        converted_bodies=len(report["conversions"]),
                    )
                else:
                    row["blockers"] = report["blockers"]
            else:
                row["blockers"] = [dict(code="requires_target_format")]
        versions.append(row)
    installed = ide.get("version")
    local_blockers = list(ide.get("blockers", []))
    if not ide.get("enabled") and not local_blockers:
        local_blockers.append("ide_unavailable")
    if installed in VERSIONS and VERSIONS.index(p.version) > VERSIONS.index(installed):
        local_blockers.append("older_ide")
    elif installed not in VERSIONS and "ide_unavailable" not in local_blockers:
        local_blockers.append("ide_unavailable")
    if any(i["level"] == "error" for i in issues):
        local_blockers.append("project_errors")
    return dict(
        source_sha256=p.sha256,
        plc=p.plc,
        source_version=p.version,
        targets=versions,
        local_ide_version=installed,
        ready_for_local_build=not local_blockers,
        local_blockers=local_blockers,
        component_warnings=ide.get("component_warnings", []),
        serial_receive_buffers=buffers,
        issues=issues[:100],
        issue_count=len(issues),
        cached_steps=p.cached_steps(),
        compiled_by_mcp=False,
        note="静态检查与副本路径。历史步数不代表本次编译，须在对应版本 IDE 全编译。",
    )


class Jobs:
    """Keep the active workspace independent of asynchronous, file-bound IDE work."""

    def __init__(self, ws, approve_once=None):
        self.ws = ws
        from .pro7_dialog import Approval

        check(not (approve_once is not None and ws.read_only), "只读服务不能预授权批处理")
        self.approval = Approval(approve_once) if approve_once is not None else None
        self.jobs = {}
        self._dialogs = {}
        from .pro7_batch import Batches

        self.batches = Batches(self)

    def status(self, job_id="", wait_seconds=0, diagnostic_offset=0, probe_components=False):
        check(not (job_id and probe_components), "诊断组件时请省略 job_id")
        if not job_id:
            blockers = ["read_only"] if self.ws.read_only else []
            try:
                exe, version = locate()
                available = idle()
                if not available:
                    blockers.append("ide_busy")
                components = _component_inventory(exe, version)
                info = dict(
                    installed=True,
                    exe=str(exe),
                    version=version,
                    supported_versions=list(VERSIONS),
                    idle=available,
                    enabled=not blockers,
                    blockers=blockers,
                    components=components,
                    component_warnings=[row for row in components if row["state"] != "match"],
                    notice=NOTICE,
                )
                if probe_components:
                    from .components import diagnose_pxmewnet

                    info["load_probe"] = diagnose(exe, version, components)
                    info["pxmewnet"] = diagnose_pxmewnet()
                return info
            except (OSError, ImportError, ValueError, subprocess.SubprocessError) as exc:
                return dict(enabled=False, reason=str(exc), blockers=[*blockers, "ide_unavailable"])
        check(job_id in self.jobs, "本连接中未找到该 Pro7 任务")
        check(0 <= wait_seconds <= 30, "wait_seconds 范围为 0..30")
        check(diagnostic_offset >= 0, "diagnostic_offset 应从零开始")
        info, future = self.jobs[job_id]
        deadline = time.monotonic() + wait_seconds
        while not future.done():
            snapshot = info.copy()
            sample, dialog = _sample_progress(snapshot)
            new_dialog = _new_dialog(self._dialogs.get(job_id), dialog)
            if dialog:
                self._dialogs[job_id] = dialog
            elif not sample.get("window_state_unavailable"):
                self._dialogs.pop(job_id, None)
            remaining = deadline - time.monotonic()
            if new_dialog or remaining <= 0:
                sample["new_dialog"] = new_dialog
                current = progress(snapshot, sample, dialog)
                if future.done():
                    break
                return snapshot | dict(
                    state="running", notice=current.get("hint", NOTICE), progress=current
                )
            try:
                future.result(timeout=min(0.25, remaining))
            except TimeoutError:
                pass
        self._dialogs.pop(job_id, None)
        result = info | future.result()
        if "diagnostics" in result:
            messages = result["diagnostics"]
            stop = diagnostic_offset + 40
            result.update(
                diagnostics=messages[diagnostic_offset:stop],
                diagnostic_total=len(messages),
                next_diagnostic_offset=stop if stop < len(messages) else None,
            )
        return result

    def start(self, operation, expected_sha256, *, workspace=None, batch=None):
        ws = self.ws if workspace is None else workspace
        ws._writable()
        current = ws.opened
        check(not ws.dirty, "请先保存副本或撤销草稿")
        check(
            operation in TEMPLATES and current.format == ("fpx" if operation == "import_gr7" else "pro"),
            "请先打开对应类型的工程",
        )
        check(expected_sha256 == current.sha256, "工程摘要已变化，请重新 open_project")
        ws._unchanged()
        exe, version = locate()
        if operation in ("compile", "snapshot", "export"):
            check(
                VERSIONS.index(current.version) <= VERSIONS.index(version),
                f"工程 {current.version} 高于本机 Pro7 {version}，请先生成兼容副本",
            )
        check(LOCK.acquire(blocking=False), "已有 Pro7 任务在运行")
        try:
            check(idle(), "检测到正在运行的 Pro7，请先保存并关闭该会话")
            snap = Workspace(ws.roots, ws.output)
            snap.fpx_provider = ws.fpx_provider
            snap.load(ws.path)
            check(snap.opened.sha256 == expected_sha256 and snap.libs == ws.libs, "源工程或库已变化")
            check(ws.output.resolve() == ws.output, "输出目录已变化")
            ws.output.mkdir(parents=True, exist_ok=True)
            parent = staging(ws.output)
            folder = tempfile.TemporaryDirectory(prefix=".staging-pro7-", dir=parent)
            try:
                base = str(Path(folder.name))
                stage = Path(base).resolve()
                script = commands(operation, base)
                src = stage / ("test." + current.format)
                src.write_bytes(current.binary)
                check(digest(read_file(src)) == expected_sha256, "临时输入副本校验失败")
                for rel, sha in snap.libs.items():
                    target = stage.joinpath(*PureWindowsPath(rel).parts)
                    target.parent.mkdir(exist_ok=True)
                    target.write_bytes(read_file(snap._library(snap.path, rel)))
                    check(digest(read_file(target)) == sha, "配套库复制校验失败")
                key = uuid4().hex[:16]
                info = dict(
                    job_id=key,
                    started_at=time.time(),
                    operation=operation,
                    pro7_version=version,
                    source_sha256=expected_sha256,
                    staged_input_path=str(src),
                    batch_path=base + r"\test.scb",
                    batch_sha256=digest(script),
                    batch_plan=script.decode("ascii").splitlines(),
                    batch_locked=False,
                )
                if batch:
                    info.update(batch)
                future = Future()
                if self.approval and self.approval.consume(operation, expected_sha256, snap.libs):
                    info["startup_confirmation"] = "armed"
                self.jobs[key] = (info, future)

                def run():
                    try:
                        with folder:
                            result = execute(snap, operation, info, exe, stage, base, script)
                    except Exception as exc:
                        result = dict(state="failed", reason=str(exc), passed=False)
                    finally:
                        LOCK.release()
                    future.set_result(result)

                Thread(target=run, name="FPWIN-Pro7", daemon=False).start()
            except BaseException:
                folder.cleanup()
                raise
        except BaseException:
            LOCK.release()
            raise
        return self.status(key, 1)
