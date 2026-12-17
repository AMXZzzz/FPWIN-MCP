"""Pro7 user-library install decisions shared by MCP and local Python builders."""

from __future__ import annotations

import ntpath
import os
from collections.abc import Callable
from pathlib import Path, PureWindowsPath

from .project import check


def target_path(project: Path, path: str) -> Path:
    """Interpret an IDE path relative to its project, never the server's first root."""
    win = PureWindowsPath(path)
    check(
        path
        and not path.startswith(("\\\\", "//"))
        and not any(ord(c) < 32 for c in path)
        and win.suffix.lower() == ".sul"
        and (not win.drive or (win.root and os.name == "nt"))
        and (not win.root or win.drive or (os.name != "nt" and path.startswith("/"))),
        "请指定本地 .sul 文件的完整路径或相对工程目录的路径",
    )
    return project.parent / Path(win.as_posix())


def _key(project: Path, path: str) -> str:
    # Lexical comparison only. Never follow a share or link from an existing registration.
    return ntpath.normcase(ntpath.normpath(ntpath.join(str(project.parent), path)))


def plan_install(project: Path, name: str, path: str, libraries: list[dict]) -> dict:
    """Inspect authoritative navigator names and paths without opening any registered .sul."""
    name = name.strip()
    check(name and not any(ord(c) < 32 or c in "\\/" for c in name), "请指定用户库名称")
    target = target_path(project, path)
    key = _key(project, path)
    by_name = [x for x in libraries if x["name"].strip().casefold() == name.casefold()]
    by_path = [x for x in libraries if _key(project, x["path"]) == key]
    matches = [x for x in libraries if x in by_name or x in by_path]
    exists = target.is_file()
    if len(by_name) == 1 and by_name == by_path:
        action, reason = "skip", "already_installed"
        message = "库名和路径已登记，跳过安装。"
        if not exists:
            message += "配套文件缺失，请恢复原路径下的库文件。"
    elif by_name:
        action, reason = "conflict", "name_conflict"
        message = "库名已被其他路径占用或登记不唯一。停止安装，核对已有引用，避免 C5042。"
    elif by_path:
        action, reason = "conflict", "path_conflict"
        message = "该路径已使用其他库名登记。停止安装，请核对已有库名。"
    elif not exists:
        action, reason = "blocked", "file_missing"
        message = "目标 .sul 文件不存在，停止安装。"
    else:
        action, reason = "install", "not_registered"
        message = "未发现同名或同路径的库登记，可以进入安装步骤。"
    return dict(
        project=str(project),
        name=name,
        path=path,
        resolved_path=os.path.normpath(target),
        file_exists=exists,
        action=action,
        should_install=action == "install",
        reason=reason,
        matches=matches,
        message=message,
    )


def install_sul_if_needed(
    project_path: str | Path,
    name: str,
    path: str,
    installer: Callable[[str, str], None],
) -> dict:
    """Call the builder's own installer only for an unregistered local file.

    The callback is a Python API for trusted callers, never an MCP argument.
    It must raise on failure. Its caller owns the IDE and saving the project.
    """
    from .workspace import Workspace

    project = Path(project_path).resolve(strict=True)
    workspace = Workspace([project.parent], read_only=True)
    plan = workspace.check_sul_install(name, path, str(project))
    if plan["action"] == "skip":
        return plan | {"installer_called": False}
    check(plan["should_install"], plan["message"])
    installer(plan["name"], plan["path"])
    return plan | {"installer_called": True}
