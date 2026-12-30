"""GR7 full-file backups, operator-assisted transfers and a disconnected FPX target.

No driver, serial/network transport, desktop automation or arbitrary command execution.
"""

import argparse
import os
import re
import secrets
import time
from pathlib import Path
from threading import RLock

from mcp.types import ToolAnnotations
from pydantic import StrictBool

from . import versioned_server
from .fpx_trace import trace_project
from .gr7 import Gr7File
from .gr7_readback import _compare_files
from .project import check, digest
from .workspace import Workspace, read_file


def _detail(file):
    summary = file.native().summary()
    return dict(
        sha256=file.sha256,
        profile=file.profile,
        programs=len(summary["programs"]),
        steps=summary["steps"],
        networks=summary["total_networks"],
        unknown_instruction_networks=summary["unknown_instruction_networks"],
    )


def _exclusive(path, data):
    with path.open("xb") as fd:
        fd.write(data)
        fd.flush()
        os.fsync(fd.fileno())
    check(read_file(path) == data, "归档回读不符")


class Transfers:
    def __init__(self, ws, archive, simulate=None):
        path = Path(archive)
        check(
            path.is_absolute()
            and not path.drive.startswith("\\\\")
            and path.resolve() == path
            and path.is_dir(),
            "归档根目录必须是本机已存在的非链接绝对目录",
        )
        self.ws = ws
        self.archive = path
        self.lock = RLock()
        self.pending = None
        self.image = None if simulate is None else self._read(simulate)
        self.mode = "simulation" if self.image else "gr7_files"

    def _read(self, path):
        f = self.ws.read(path, gr7=True)
        f.native()
        return f

    def _path(self, name):
        check(re.fullmatch(r"[0-9a-f]{64}", name), "归档 ID 无效")
        path = self.archive / (name + ".fpx")
        check(path.resolve() == path and not path.is_symlink(), "归档路径已改变")
        return path

    def _load(self, key):
        data = read_file(self._path(key))
        check(digest(data) == key, "归档内容已改变")
        f = Gr7File(data, self.ws.fpx_provider)
        f.native()
        return f

    def _store(self, f):
        path = self._path(f.sha256)
        if not path.exists():
            _exclusive(path, f.binary)
        check(self._load(f.sha256).binary == f.binary, "归档复核失败")
        return str(path)

    def _current(self, uploaded):
        if self.image is not None:
            check(uploaded is None, "模拟器从内存上载，不接收外部上载文件")
            return self.image
        check(uploaded, "请先用 GR7 从 PLC 上载并另存，然后提供该文件")
        return self._read(uploaded)

    def status(self):
        with self.lock:
            return dict(
                mode=self.mode,
                hardware_access=False,
                provenance_verified=False,
                target=_detail(self.image) if self.image else None,
                note="仅操作模拟内存或 GR7 另存的文件。实机传输请用原厂 GR7。文件快照不含完整运行内存。",
            )

    def upload(self, uploaded=None):
        with self.lock:
            f = self._current(uploaded)
            return self.status() | dict(
                archive_path=self._store(f), backup_id=f.sha256, backup=_detail(f)
            )

    def prepare(self, source=None, backup_id=None, uploaded=None):
        with self.lock:
            self.pending = None
            check((source is None) != (backup_id is None), "指定一个下载源文件或一个恢复用归档 ID")
            before = self._current(uploaded)
            proposed = self._load(backup_id) if backup_id is not None else self._read(source)
            check(before.profile == proposed.profile, "源工程与当前工程机型不符，禁止混用")
            backup = self._store(before)
            staged = self._store(proposed)
            diff = _compare_files(before, proposed, limit=8)
            plan = secrets.token_hex(16)
            action = "restore" if backup_id else "download"
            self.pending = (plan, action, before.sha256, proposed.sha256, time.monotonic() + 300)
            return self.status() | dict(
                plan_id=plan,
                operation=action,
                backup_id=before.sha256,
                backup_path=backup,
                staged_id=proposed.sha256,
                staged_path=staged,
                proposal=_detail(proposed),
                comparison=diff,
                simulation_expires_in_seconds=300 if self.image else None,
                next_step="确认后调用 apply_simulated_gr7_transfer"
                if self.image
                else "先核实现场机型、当前程序、配置及授权。经 GR7 操作后重新上载到独立文件，用 staged_id 和回读路径调用 verify_gr7_transfer。",
            )

    def verify(self, staged_id, readback=None):
        with self.lock:
            source = self._load(staged_id)
            if self.image is None and readback:
                path = self.ws._resolve(readback)
                check(
                    not path.is_relative_to(self.archive) and not path.samefile(self._path(staged_id)),
                    "请用 GR7 独立另存回读件，不能使用归档或预备文件",
                )
            actual = self._current(readback)
            path = self._store(actual)
            diff = _compare_files(source, actual, limit=20)
            return self.status() | dict(
                staged_id=staged_id,
                readback_id=actual.sha256,
                readback_path=path,
                comparison=diff,
                exact_file_match=diff["same_binary"],
                program_match=diff["program_review"]["matching_pb_words_and_drawings"],
            )

    def apply(self, plan_id, confirmed):
        with self.lock:
            old, self.pending = self.pending, None
            check(
                self.image is not None and old and confirmed is True and old[0] == plan_id,
                "仅允许执行已确认的单次模拟计划",
            )
            _, action, before, staged, deadline = old
            check(
                deadline > time.monotonic() and self.image.sha256 == before, "计划已过期或模拟程序已变更"
            )
            check(self._load(before).binary == self.image.binary, "原程序备份复核失败")
            candidate = self._load(staged)
            check(candidate.profile == self.image.profile, "不能更改模拟机型")
            # Commit only after the candidate has passed parsing and the old image can be restored.
            previous = self.image
            self.image = Gr7File(candidate.binary, self.ws.fpx_provider)
            try:
                result = self.verify(staged)
                check(result["exact_file_match"], "模拟目标回读与预备文件不符")
            except Exception:
                self.image = previous
                raise
            return result | dict(
                operation=action, backup_id=before, simulation_verified=result["exact_file_match"]
            )

    def scan(self, expected_sha256, inputs):
        with self.lock:
            check(
                self.image is not None and self.image.sha256 == expected_sha256, "模拟目标程序摘要不符"
            )
            check(
                isinstance(inputs, dict)
                and inputs.keys()
                <= {
                    "bit_values",
                    "dt_values",
                    "scans",
                    "edge_memory",
                    "timer_state",
                    "elapsed_ms",
                    "points",
                    "stop_when",
                    "programs",
                    "scan_state",
                    "process_state",
                    "position_state",
                    "position_inputs",
                    "zero_timer_mode",
                    "subroutine",
                },
                "扫描参数无效",
            )
            return self.status() | dict(
                scan=trace_project(self.image.native(), **({"bit_values": {}} | inputs))
            )


def create_server(ws, archive, simulate=None):
    service = Transfers(ws, archive, simulate)
    app = versioned_server(
        "fpwin-gr7-transfer",
        log_level="WARNING",
        instructions="GR7 独立文件归档或全文件模拟器。不操作实机。按 backup_id 恢复时也先备份当前程序。",
    )
    ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    new = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

    @app.tool(annotations=ro)
    def get_gr7_transfer_status() -> dict[str, object]:
        """查看当前为 GR7 文件模式或纯内存模拟目标。"""
        return service.status()

    @app.tool(annotations=new)
    def archive_gr7_upload(uploaded: str | None = None) -> dict[str, object]:
        """归档 GR7 上载后另存的工程并回读。模拟器无需路径，直接从内存取得完整 FPX。"""
        return service.upload(uploaded)

    @app.tool(annotations=new)
    def prepare_gr7_transfer(
        source: str | None = None, backup_id: str | None = None, uploaded: str | None = None
    ) -> dict[str, object]:
        """选择 source 下载或 backup_id 恢复。文件模式须提供当前 GR7 上载件 uploaded。先备份并解析，返回副本及差异，未执行实机写入。"""
        return service.prepare(source, backup_id, uploaded)

    @app.tool(annotations=new)
    def verify_gr7_transfer(staged_id: str, readback: str | None = None) -> dict[str, object]:
        """将回读件另存至归档并与预备文件对照，区分整文件、有效程序和配置差异。"""
        return service.verify(staged_id, readback)

    if simulate is not None:

        @app.tool(
            annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)
        )
        def apply_simulated_gr7_transfer(plan_id: str, confirmed: StrictBool) -> dict[str, object]:
            """在内存目标执行一次下载或恢复，独立回读复核。绝不访问 PLC。"""
            return service.apply(plan_id, confirmed)

        @app.tool(annotations=ro)
        def scan_simulated_gr7_transfer(expected_sha256: str, inputs: dict) -> dict[str, object]:
            """对当前模拟程序从给定初值开始扫描，支持 bit_values、dt_values、scans、points 等参数。"""
            return service.scan(expected_sha256, inputs)

    return app


def main():
    parser = argparse.ArgumentParser(description="GR7 本机归档及内存传输演练", allow_abbrev=False)
    parser.add_argument("--root", required=True, type=Path, action="append")
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--simulate", metavar="INITIAL_FPX", help="以本机已保存工程初始化内存目标")
    parser.add_argument("--fpx-profile", type=Path)
    args = parser.parse_args()
    ws = Workspace(args.root, read_only=True, fpx_profile=args.fpx_profile)
    create_server(ws, args.archive, args.simulate).run(transport="stdio")


if __name__ == "__main__":
    main()
