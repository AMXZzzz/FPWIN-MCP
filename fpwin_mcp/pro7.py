"""Pro7 local batch operations. No arbitrary command or program path from a client."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from concurrent.futures import Future
from pathlib import Path, PureWindowsPath
from threading import Lock, Thread
from uuid import uuid4

from .compile_report import BODY, summarize
from .configuration import changed_keys, only_type_time_changed
from .gr7_ladder import program, scan
from .manual_index import installations
from .project import LADDERS, VERSION, VERSIONS, Project, check, digest, network_type, networks
from .workspace import Workspace, read_file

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
    "import_gr7": (
        r"project_new_from_file {base}\test.fpx",
        r"project_save_as_project {base}\imported.pro",
    ),
}


def locate():
    check(os.name == "nt", "需要安装 Windows 版 Control FPWIN Pro 7.7.4 / 7.7.5")
    import pywintypes
    import win32api
    from win32com.shell import shell, shellcon

    # A normal stdio client strips ProgramFiles from the environment.
    roots = []
    for flag in (shellcon.CSIDL_PROGRAM_FILESX86, shellcon.CSIDL_PROGRAM_FILES):
        try:
            roots.append(shell.SHGetFolderPath(0, flag, None, 0))
        except (pywintypes.com_error, pywintypes.error):
            continue
    for folder in installations(None, "Control FPWIN Pro 7", roots=roots):
        path = folder / "Mak" / "fpwinpro.exe"
        if not path.is_file():
            continue
        try:
            info = win32api.GetFileVersionInfo(str(path), "\\")
        except (OSError, pywintypes.error):
            continue
        hi, lo = info["FileVersionMS"], info["FileVersionLS"]
        version = f"{hi >> 16}.{hi & 65535}.{lo >> 16}.{lo & 65535}"
        check(version in VERSIONS, f"支持 {', '.join(VERSIONS)}，本机 Pro7 为 {version}")
        return path.resolve(), version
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
        and before.tasks == after.tasks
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


def finish(operation, folder, script, source, ide_version=VERSION):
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
    if operation == "import_gr7":
        check(history == plan, "导入记录与任务不符")
        check(
            digest(artifact(folder, "test.fpx", 128 * 1024 * 1024)) == source.sha256,
            "导入的 .fpx 副本已变化",
        )
        converted = Project(artifact(folder, "imported.pro", 128 * 1024 * 1024))
        check(not converted.libraries, "导入结果含未验证的外部库")
        stats = program(converted)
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
    compiled = Project(artifact(folder, "test.pro", 128 * 1024 * 1024))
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
                job["pid"] = proc.pid
                code = proc.wait()
            finally:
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
    )
    return saved if messages is None else saved | dict(diagnostics=messages)


class Jobs:
    """Keep the active workspace independent of asynchronous, file-bound IDE work."""

    def __init__(self, ws):
        self.ws = ws
        self.jobs = {}

    def status(self, job_id="", wait_seconds=0, diagnostic_offset=0):
        if not job_id:
            try:
                exe, version = locate()
                available = idle()
                return dict(
                    installed=True,
                    exe=str(exe),
                    version=version,
                    supported_versions=list(VERSIONS),
                    idle=available,
                    enabled=available and not self.ws.read_only,
                    notice=NOTICE,
                )
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                return dict(enabled=False, reason=str(exc))
        check(job_id in self.jobs, "本连接中未找到该 Pro7 任务")
        check(0 <= wait_seconds <= 30, "wait_seconds 范围为 0..30")
        check(diagnostic_offset >= 0, "diagnostic_offset 应从零开始")
        info, future = self.jobs[job_id]
        try:
            result = info | future.result(timeout=wait_seconds)
        except TimeoutError:
            return info | dict(state="running", notice=NOTICE)
        if "diagnostics" in result:
            messages = result["diagnostics"]
            stop = diagnostic_offset + 40
            result.update(
                diagnostics=messages[diagnostic_offset:stop],
                diagnostic_total=len(messages),
                next_diagnostic_offset=stop if stop < len(messages) else None,
            )
        return result

    def start(self, operation, expected_sha256):
        ws = self.ws
        ws._writable()
        current = ws.opened
        check(not ws.dirty, "请先保存副本或撤销草稿")
        check(
            current.format == {"compile": "pro", "import_gr7": "fpx"}[operation],
            "请先打开对应类型的工程",
        )
        check(expected_sha256 == current.sha256, "工程摘要已变化，请重新 open_project")
        ws._unchanged()
        exe, version = locate()
        if operation == "compile":
            check(
                VERSIONS.index(current.version) <= VERSIONS.index(version),
                f"工程 {current.version} 高于本机 Pro7 {version}，请先生成兼容副本",
            )
        check(LOCK.acquire(blocking=False), "已有 Pro7 任务在运行")
        try:
            check(idle(), "检测到正在运行的 Pro7，请先保存并关闭该会话")
            snap = Workspace(ws.roots, ws.output)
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
                    operation=operation,
                    pro7_version=version,
                    source_sha256=expected_sha256,
                    batch_path=base + r"\test.scb",
                )
                future = Future()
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
