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
from pydantic import StrictBool, StrictInt

from . import versioned_server
from .fpx_trace import trace_project
from .gr7 import Gr7File
from .gr7_readback import _compare_files
from .project import check, digest
from .workspace import Workspace, read_file


def _detail(file):
    if file.decoded is None:
        return dict(sha256=file.sha256, profile=file.profile, program_decoded=False, **file.header)
    summary = file.native().summary()
    return dict(
        sha256=file.sha256,
        profile=file.profile,
        program_decoded=True,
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
    def __init__(self, ws, archive, simulate=None, *, archive_only=False):
        check(
            not archive_only or (simulate is None and ws.fpx_provider is None),
            "仅归档模式不可指定模拟目标或文件后端",
        )
        self.archive_only = archive_only
        self.expected = None
        self.incoming = None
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
        self.mode = "archive_only" if archive_only else "simulation" if self.image else "gr7_files"

    def _compare(self, before, after, limit):
        if not self.archive_only:
            return _compare_files(before, after, limit=limit)
        return dict(
            mode="archive_only",
            same_binary=before.binary == after.binary,
            same_profile=before.profile == after.profile,
            same_header=before.header["header_sha256"] == after.header["header_sha256"],
            same_stored_payload=before.header["payload_sha256"] == after.header["payload_sha256"],
            reference=_detail(before),
            readback=_detail(after),
            program_review=None,
            note="仅检查文件头、长度和原始字节。未验证程序、配置、可执行性或来源。",
        )

    def _decode(self, f):
        if not self.archive_only:
            f.native()
        return f

    def _read(self, path):
        return self._decode(self.ws.read(path, gr7=True))

    def _path(self, name):
        check(re.fullmatch(r"[0-9a-f]{64}", name), "归档 ID 无效")
        path = self.archive / (name + ".fpx")
        check(path.resolve() == path and not path.is_symlink(), "归档路径已改变")
        return path

    def _load(self, key):
        data = read_file(self._path(key))
        check(digest(data) == key, "归档内容已改变")
        return self._decode(Gr7File(data, self.ws.fpx_provider))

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
                program_checks_enabled=not self.archive_only,
                target=_detail(self.image) if self.image else None,
                note="仅操作模拟内存或 GR7 另存的文件。实机传输请用原厂 GR7。文件快照不含完整运行内存。",
            )

    def _reserve(self, name):
        check(self.image is None, "模拟器没有外部回读件")
        path = self.ws._resolve(name)
        check(
            path.suffix.lower() == ".fpx"
            and path.parent.is_dir()
            and not path.is_relative_to(self.archive)
            and not os.path.lexists(path),
            "请指定工作区内尚不存在的独立 .fpx 回读路径",
        )
        return path

    def reserve_upload(self, expected_upload):
        """Reserve the first independent GR7 save, before selecting any proposal."""
        with self.lock:
            path = self._reserve(expected_upload)
            check(path != self.expected, "上载与回读必须使用不同的路径")
            ticket = secrets.token_hex(16)
            self.incoming = (ticket, path, time.monotonic() + 900)
            return self.status() | dict(
                upload_id=ticket, expected_upload=str(path), expires_in_seconds=900
            )

    def upload(self, uploaded=None, upload_id=None, wait_ms=0):
        with self.lock:
            if upload_id is None:
                check(wait_ms == 0, "等待新上载件需指定 upload_id")
                f = self._current(uploaded)
            else:
                check(
                    uploaded is None and self.incoming and self.incoming[0] == upload_id,
                    "上载预约不匹配或已使用",
                )
                _, path, expires = self.incoming
                f = self._stable_file(path, expires, wait_ms)
            result = self.status() | dict(
                archive_path=self._store(f), backup_id=f.sha256, backup=_detail(f)
            )
            if upload_id is not None:
                self.incoming = None
                result.update(reserved_upload=True, uploaded=str(path))
            return result

    def prepare(
        self, source=None, backup_id=None, uploaded=None, expected_readback=None, uploaded_sha256=None
    ):
        with self.lock:
            self.pending = None
            self.expected = None
            expected = None
            if expected_readback is not None:
                expected = self._reserve(expected_readback)
                check(not self.incoming or expected != self.incoming[1], "上载与回读必须使用不同的路径")
            check((source is None) != (backup_id is None), "指定一个下载源文件或一个恢复用归档 ID")
            before = self._current(uploaded)
            if uploaded_sha256 is not None:
                check(before.sha256 == uploaded_sha256, "上载件与预期摘要不符，请重新核对当前工程")
            proposed = self._load(backup_id) if backup_id is not None else self._read(source)
            check(before.profile == proposed.profile, "源工程与当前工程机型不符，禁止混用")
            backup = self._store(before)
            staged = self._store(proposed)
            diff = self._compare(before, proposed, limit=8)
            plan = secrets.token_hex(16)
            action = "restore" if backup_id else "download"
            if expected is not None:
                check(not os.path.lexists(expected), "准备期间回读路径已被占用")
            self.expected = expected
            ttl = 900 if expected else 300
            self.pending = (plan, action, before.sha256, proposed.sha256, time.monotonic() + ttl)
            return self.status() | dict(
                plan_id=plan,
                expected_readback=str(expected) if expected else None,
                readback_expires_in_seconds=ttl if expected else None,
                operation=action,
                backup_id=before.sha256,
                backup_path=backup,
                staged_id=proposed.sha256,
                staged_path=staged,
                proposal=_detail(proposed),
                comparison=diff,
                simulation_expires_in_seconds=300 if self.image else None,
                next_step="请用原厂 GR7 将新上载件另存到预定路径，再用 staged_id 和 plan_id 调用 verify_gr7_transfer。仅归档模式不判断程序。"
                if expected
                else "确认后调用 apply_simulated_gr7_transfer"
                if self.image
                else "仅提供完整文件备份与原样恢复副本。未解析正文，不作下载依据。"
                if self.archive_only
                else "先核实现场机型、当前程序、配置及授权。经 GR7 操作后重新上载到独立文件，用 staged_id 和回读路径调用 verify_gr7_transfer。",
            )

    def _collect(self, plan_id, staged_id, wait_ms):
        path = self.expected
        check(
            path is not None
            and self.pending
            and self.pending[0] == plan_id
            and self.pending[3] == staged_id,
            "回读计划或预备摘要不匹配",
        )
        self._load(self.pending[2])
        return self._stable_file(path, self.pending[4], wait_ms)

    def _stable_file(self, path, expires, wait_ms):
        check(type(wait_ms) is int and 0 <= wait_ms <= 30000, "等待时间须为 0..30000 ms")
        deadline = time.monotonic() + wait_ms / 1000
        while True:
            check(time.monotonic() < expires, "回读计划已过期")
            check(self.ws._resolve(path) == path and not path.is_symlink(), "回读路径已改变")
            try:
                if path.is_file() and path.stat().st_size:
                    check(path.stat().st_nlink == 1, "回读件不能为硬链接")
                    data = read_file(path)
                    time.sleep(0.15)
                    check(self.ws._resolve(path) == path and path.stat().st_nlink == 1, "回读路径已改变")
                    if data == read_file(path):
                        try:
                            f = self._decode(Gr7File(data, self.ws.fpx_provider))
                        except ValueError:
                            if time.monotonic() >= deadline:
                                raise
                        else:
                            check(time.monotonic() < expires, "回读计划已过期")
                            return f
            except (FileNotFoundError, PermissionError):
                pass
            remaining = deadline - time.monotonic()
            check(remaining > 0, "尚未取得稳定的回读件，可在有效期内重新核对")
            time.sleep(min(remaining, 0.2))

    def verify(self, staged_id, readback=None, plan_id=None, wait_ms=0):
        with self.lock:
            check(plan_id is not None or wait_ms == 0, "等待回读需指定 plan_id")
            check(plan_id is None or readback is None, "预定回读不可另传文件路径")
            if self.expected is not None and self.pending and self.pending[3] == staged_id:
                check(plan_id is not None, "存在预定回读，请用 plan_id 核对新件")
            source = self._load(staged_id)
            if self.image is None and readback:
                path = self.ws._resolve(readback)
                check(
                    not path.is_relative_to(self.archive) and not path.samefile(self._path(staged_id)),
                    "请用 GR7 独立另存回读件，不能使用归档或预备文件",
                )
            actual = (
                self._collect(plan_id, staged_id, wait_ms)
                if plan_id is not None
                else self._current(readback)
            )
            path = self._store(actual)
            diff = self._compare(source, actual, limit=20)
            if plan_id is not None:
                self.pending = self.expected = None
            return self.status() | dict(
                planned_readback=plan_id is not None,
                staged_id=staged_id,
                readback_id=actual.sha256,
                readback_path=path,
                comparison=diff,
                exact_file_match=diff["same_binary"],
                program_match=None
                if self.archive_only
                else diff["program_review"]["matching_pb_words_and_drawings"],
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


def create_server(ws, archive, simulate=None, *, archive_only=False):
    service = Transfers(ws, archive, simulate, archive_only=archive_only)
    app = versioned_server(
        "fpwin-gr7-transfer",
        log_level="WARNING",
        instructions="GR7 独立文件归档或全文件模拟器。不操作实机。按 backup_id 恢复时也先备份当前程序。",
    )
    ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    new = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

    @app.tool(annotations=ro)
    def get_gr7_transfer_status() -> dict[str, object]:
        """检查 GR7 文件模式、仅归档模式或纯内存模拟目标。仅归档模式完全不解析程序。"""
        return service.status()

    if simulate is None:

        @app.tool(annotations=new)
        def reserve_gr7_upload(expected_upload: str) -> dict[str, object]:
            """预定一个尚不存在的 GR7 另存路径。新预约取代旧上载预约，有效 900 秒。不操作 PLC。"""
            return service.reserve_upload(expected_upload)

    @app.tool(annotations=new)
    def archive_gr7_upload(
        uploaded: str | None = None, upload_id: str | None = None, wait_ms: StrictInt = 0
    ) -> dict[str, object]:
        """归档已有 uploaded 或按 upload_id 等待新上载件稳定后归档。每次等 0..30000 ms。模拟器直接从内存取完整 FPX。"""
        return service.upload(uploaded, upload_id, wait_ms)

    @app.tool(annotations=new)
    def prepare_gr7_transfer(
        source: str | None = None,
        backup_id: str | None = None,
        uploaded: str | None = None,
        expected_readback: str | None = None,
        uploaded_sha256: str | None = None,
    ) -> dict[str, object]:
        """选择 source 或恢复用 backup_id。文件模式提供 GR7 另存的 uploaded，可用 uploaded_sha256 绑定其备份摘要，expected_readback 预定新回读路径。不写 PLC。"""
        return service.prepare(source, backup_id, uploaded, expected_readback, uploaded_sha256)

    @app.tool(annotations=new)
    def verify_gr7_transfer(
        staged_id: str, readback: str | None = None, plan_id: str | None = None, wait_ms: StrictInt = 0
    ) -> dict[str, object]:
        """传 readback 核对已有文件，或传 plan_id 等待预定新件（wait_ms 最多 30000）。仅归档模式 program_match 为空。"""
        return service.verify(staged_id, readback, plan_id, wait_ms)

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
    parser.add_argument(
        "--archive-only", action="store_true", help="只归档和比对原始文件，不调用文件后端或解析程序"
    )
    args = parser.parse_args()
    if args.archive_only and (args.simulate is not None or args.fpx_profile):
        parser.error("--archive-only 与 --simulate、--fpx-profile 互斥")
    ws = Workspace(args.root, read_only=True, fpx_profile=args.fpx_profile)
    create_server(ws, args.archive, args.simulate, archive_only=args.archive_only).run(transport="stdio")


if __name__ == "__main__":
    main()
