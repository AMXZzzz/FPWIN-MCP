"""GR7 full-file backups, operator-assisted transfers and a disconnected FPX target.

No driver, serial/network transport, desktop automation or arbitrary command execution.
"""

import argparse
import os
import re
import secrets
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

from mcp.types import ToolAnnotations
from pydantic import StrictBool, StrictInt

from . import versioned_server
from .fpx_trace import trace_project
from .gr7 import Gr7File
from .gr7_audit import audit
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


def _review(diff, archive_only):
    if diff["same_binary"]:
        decision = "identical_file"
    elif archive_only:
        decision = "unparsed_difference"
    elif not diff["same_profile"] or not diff["program_review"]["matching_pb_words_and_drawings"]:
        decision = "program_or_model_difference"
    elif diff["same_except_timestamps"]:
        decision = "timestamp_difference"
    else:
        decision = "review_other_differences"
    return dict(
        result=decision,
        hold_for_review=not diff["same_binary"],
        automatic_action=False,
        note="文件一致。仍需独立确认来源、设备及现场条件。"
        if diff["same_binary"]
        else "回读文件不同，请暂停后续投运。核对差异及原件备份，不自动重试、恢复或切换 PLC 模式。",
    )


class SimulationDisk:
    """Append-only FPX generations. A new, nonempty directory wins publication once."""

    def __init__(self, directory, seed):
        base = Path(directory)
        check(
            base.is_absolute()
            and not base.drive.startswith("\\\\")
            and base.resolve() == base
            and base.is_dir(),
            "模拟设备目录须为已存在的本机非链接绝对目录",
        )
        self.root = base / "fpwin-gr7-simulation-v1"
        self.root.mkdir(exist_ok=True)
        self.seed = seed.sha256
        if self._latest() == -1:
            self._publish(0, seed)
        check(self._read(0) == seed.binary, "该目录已绑定不同的初始模拟工程")

    def _latest(self):
        check(self.root.resolve() == self.root and self.root.is_dir(), "模拟设备路径改变")
        ids = []
        for folder in self.root.iterdir():
            if folder.name.startswith(".pending-"):
                continue
            check(
                re.fullmatch("[0-9]{8}", folder.name) and folder.resolve() == folder and folder.is_dir(),
                "模拟目录含未知内容",
            )
            ids.append(int(folder.name))
        check(sorted(ids) == list(range(len(ids))), "模拟设备代次不连续")
        return len(ids) - 1

    def _read(self, generation):
        folder = self.root / f"{generation:08d}"
        check(folder.resolve() == folder, "模拟设备目录已改变")
        files = list(folder.iterdir())
        check(
            len(files) == 1
            and re.fullmatch("[a-f0-9]{64}[.]fpx", files[0].name)
            and files[0].resolve() == files[0]
            and files[0].stat().st_nlink == 1,
            "模拟程序记录异常",
        )
        data = read_file(files[0])
        check(digest(data) == files[0].stem, "模拟程序摘要不符")
        return data

    def read(self):
        generation = self._latest()
        check(generation >= 0 and digest(self._read(0)) == self.seed, "模拟设备初始记录已变更")
        return generation, self._read(generation)

    def _publish(self, generation, file):
        check(0 <= generation <= 99999999, "模拟代次超过限制")
        dest = self.root / f"{generation:08d}"
        staging = Path(tempfile.mkdtemp(dir=self.root, prefix=".pending-"))
        copy = staging / (file.sha256 + ".fpx")
        try:
            _exclusive(copy, file.binary)
            check(not os.path.lexists(dest), "其他会话已写入模拟设备，请重新上载")
            try:
                staging.rename(dest)
            except OSError:
                if os.path.lexists(dest):
                    raise ValueError("其他会话已写入模拟设备，请重新上载") from None
                raise
        finally:
            if staging.is_dir() and staging.resolve() == staging:
                copy.unlink(missing_ok=True)
                staging.rmdir()
        check(self._read(generation) == file.binary, "已发布的模拟程序回读不符，请检查设备目录")

    def commit(self, generation, before, file):
        current, data = self.read()
        check(current == generation and data == before.binary, "模拟目标已更新，请重新上载和预检")
        self._publish(generation + 1, file)
        return generation + 1


class Transfers:
    def __init__(self, ws, archive, simulate=None, *, archive_only=False, simulation_dir=None):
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
        check(simulation_dir is None or self.image is not None, "持久模拟目录需要 --simulate 初始工程")
        self.disk = SimulationDisk(simulation_dir, self.image) if simulation_dir is not None else None
        self.generation = None
        self._active = False
        if self.disk:
            self._refresh()

    def _refresh(self):
        generation, data = self.disk.read()
        if self.generation == generation:
            check(data == self.image.binary, "当前模拟程序记录异常")
            return
        check(self.generation is None or generation > self.generation, "模拟设备记录被回退")
        fresh = self._decode(Gr7File(data, self.ws.fpx_provider))
        check(fresh.profile == self.image.profile, "持久模拟机型不一致")
        self.pending = None
        self.generation = generation
        self.image = fresh

    @contextmanager
    def _transaction(self):
        # Nested verify/status calls must see the staged candidate until acceptance finishes.
        with self.lock:
            if not self.disk or self._active:
                yield
                return
            self._refresh()
            self._active = True
            try:
                yield
            finally:
                self._active = False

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
            check(uploaded is None, "模拟器从模拟目标上载，不接收外部上载文件")
            return self.image
        check(uploaded, "请先用 GR7 从 PLC 上载并另存，然后提供该文件")
        return self._read(uploaded)

    def status(self):
        with self._transaction():
            return dict(
                mode=self.mode,
                hardware_access=False,
                provenance_verified=False,
                program_checks_enabled=not self.archive_only,
                target=_detail(self.image) if self.image else None,
                persistent_simulation=self.disk is not None,
                generation=self.generation,
                note="仅操作模拟目标或 GR7 另存的文件。实机传输请用原厂 GR7。文件快照不含完整运行内存。",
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
        with self._transaction():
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

    def handoff(
        self, upload_id, wait_ms, expected_readback, *, source=None, backup_id=None, uploaded_sha256=None
    ):
        """Await a new GR7 save, archive it, compare a staged copy and bind a second save."""
        with self.lock:
            check(not self.archive_only and self.image is None, "仅完整文件交接模式可联动预检")
            check(
                expected_readback and (source is None) != (backup_id is None),
                "需要预定独立回读文件和唯一下载源",
            )
            check(self.incoming and upload_id == self.incoming[0], "上载预约不匹配或已使用")
            check(self._reserve(expected_readback) != self.incoming[1], "上载与回读必须使用不同的路径")
            self.pending = self.expected = None
            snapshot = self.upload(upload_id=upload_id, wait_ms=wait_ms)
            key = snapshot["backup_id"]
            try:
                check(uploaded_sha256 is None or key == uploaded_sha256, "预约上载件与预期摘要不符")
                report = self.prepare(source, backup_id, snapshot["uploaded"], expected_readback, key)
            except (ValueError, OSError) as exc:
                raise ValueError(f"下载前核对停止。已保存上载件 {key}。{exc}") from exc
            return report | dict(
                reserved_upload=True,
                uploaded=snapshot["uploaded"],
                upload_id=upload_id,
                automatic_download=False,
            )

    def prepare(
        self, source=None, backup_id=None, uploaded=None, expected_readback=None, uploaded_sha256=None
    ):
        with self._transaction():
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
            review = None if self.archive_only else audit(proposed.native(), limit=20)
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
                definition_audit=review,
                simulation_expires_in_seconds=300 if self.image else None,
                next_step="先复核 definition_audit 中的提示和未识别指令。文件预检不能确认可下装。"
                if review and review["hold_for_review"] and not self.image
                else "请用原厂 GR7 将新上载件另存到预定路径，再用 staged_id 和 plan_id 调用 verify_gr7_transfer。仅归档模式不判断程序。"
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
        with self._transaction():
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
                review=_review(diff, self.archive_only),
                exact_file_match=diff["same_binary"],
                program_match=None
                if self.archive_only
                else diff["program_review"]["matching_pb_words_and_drawings"],
            )

    def _acceptance(self, staged, cases):
        check(isinstance(cases, list) and 1 <= len(cases) <= 8, "模拟验收需要 1..8 个独立用例")
        results = []
        for number, case in enumerate(cases, 1):
            check(
                isinstance(case, dict)
                and set(case) == {"inputs", "expect"}
                and isinstance(case["inputs"], dict)
                and not ({"points", "stop_when"} & case["inputs"].keys()),
                "用例需包含 inputs 和 expect，观测点由期望值确定",
            )
            expected = case["expect"]
            check(
                isinstance(expected, list)
                and 1 <= len(expected) <= 64
                and all(
                    isinstance(row, dict)
                    and 1 <= len(row) <= 16
                    and all(isinstance(k, str) and type(v) in (int, bool) for k, v in row.items())
                    for row in expected
                ),
                "expect 需要 1..64 个非空扫描期望值对象",
            )
            scans = case["inputs"].get("scans")
            check(
                (scans is None and len(expected) == 1)
                or (isinstance(scans, list) and len(scans) == len(expected)),
                "扫描轮数与期望个数不符",
            )
            points = list(dict.fromkeys(k for row in expected for k in row))
            check(len(points) <= 16, "每个验收用例最多观察 16 个地址")
            execution = self.scan(staged, case["inputs"] | dict(points=points))["scan"]
            check(execution["cycles"] == len(expected) == len(execution["items"]), "模拟扫描结果不完整")
            for i, (want, event) in enumerate(zip(expected, execution["items"], strict=True), 1):
                for key, value in want.items():
                    actual = event["values"].get(key)
                    if type(value) is not type(actual) or actual != value:
                        return dict(
                            passed=False,
                            passed_cases=results,
                            case=number,
                            scan=i,
                            point=key,
                            expected=value,
                            actual=actual,
                        )
            results.append(dict(case=number, scans=len(expected), checked=sum(map(len, expected))))
        return dict(passed=True, passed_cases=results)

    def apply(self, plan_id, confirmed, acceptance=None):
        with self._transaction():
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
                if acceptance is not None:
                    report = self._acceptance(staged, acceptance)
                    if not report["passed"]:
                        self.image = previous
                        return self.status() | dict(
                            operation=action,
                            backup_id=before,
                            staged_id=staged,
                            readback_id=result["readback_id"],
                            acceptance=report,
                            simulation_verified=False,
                            rolled_back=True,
                        )
                    result.update(acceptance=report, rolled_back=False)
                if self.disk:
                    self.generation = self.disk.commit(self.generation, previous, self.image)
                    result.update(generation=self.generation, disk_readback_verified=True)
            except Exception:
                self.image = previous
                raise
            return result | dict(
                operation=action, backup_id=before, simulation_verified=result["exact_file_match"]
            )

    def scan(self, expected_sha256, inputs):
        with self._transaction():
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
                    "serial_inputs",
                    "serial_state",
                    "dt_ranges",
                    "network_range",
                    "offline_model",
                    "subroutine",
                },
                "扫描参数无效",
            )
            return self.status() | dict(
                scan=trace_project(self.image.native(), **({"bit_values": {}} | inputs))
            )


def create_server(ws, archive, simulate=None, *, archive_only=False, simulation_dir=None):
    service = Transfers(ws, archive, simulate, archive_only=archive_only, simulation_dir=simulation_dir)
    app = versioned_server(
        "fpwin-gr7-transfer",
        log_level="WARNING",
        instructions="GR7 独立文件归档或全文件模拟器。不操作实机。按 backup_id 恢复时也先备份当前程序。",
    )
    ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    new = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)

    @app.tool(annotations=ro)
    def get_gr7_transfer_status() -> dict[str, object]:
        """检查 GR7 文件交接、仅归档或模拟目标。persistent_simulation 表示模拟程序跨重启保留，generation 为代次。仅归档模式完全不解析程序。"""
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
        """归档已有 uploaded 或按 upload_id 等待新上载件稳定后归档。每次等 0..30000 ms。模拟器直接从当前模拟目标取完整 FPX。"""
        return service.upload(uploaded, upload_id, wait_ms)

    @app.tool(annotations=new)
    def prepare_gr7_transfer(
        source: str | None = None,
        backup_id: str | None = None,
        uploaded: str | None = None,
        expected_readback: str | None = None,
        uploaded_sha256: str | None = None,
        upload_id: str | None = None,
        wait_ms: StrictInt = 0,
    ) -> dict[str, object]:
        """选择 source 或恢复用 backup_id。文件模式提供 GR7 另存的 uploaded，或传 upload_id、wait_ms 和 expected_readback 自动接收新上载件、归档、预检并预定独立回读路径。可用 uploaded_sha256 绑定原件摘要。不写 PLC。"""
        if upload_id is not None:
            check(uploaded is None, "预约上载不能同时指定已有文件")
            return service.handoff(
                upload_id,
                wait_ms,
                expected_readback,
                source=source,
                backup_id=backup_id,
                uploaded_sha256=uploaded_sha256,
            )
        check(wait_ms == 0, "等待新上载件需指定 upload_id")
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
        def apply_simulated_gr7_transfer(
            plan_id: str, confirmed: StrictBool, acceptance: list[dict] | None = None
        ) -> dict[str, object]:
            """模拟整包下载或恢复后回读，可传 acceptance=[{"inputs":{"bit_values":{"X0":true}},"expect":[{"Y0":true}]}] 逐扫描验收。验收失败回滚，不访问 PLC。"""
            return service.apply(plan_id, confirmed, acceptance)

        @app.tool(annotations=ro)
        def scan_simulated_gr7_transfer(expected_sha256: str, inputs: dict) -> dict[str, object]:
            """对当前模拟程序从给定初值开始扫描，支持 bit_values、dt_values、scans、points 等参数。"""
            return service.scan(expected_sha256, inputs)

    return app


def main():
    parser = argparse.ArgumentParser(description="GR7 本机归档及整包模拟传输演练", allow_abbrev=False)
    parser.add_argument("--root", required=True, type=Path, action="append")
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--simulate", metavar="INITIAL_FPX", help="以本机已保存工程初始化独立模拟目标")
    parser.add_argument(
        "--simulation-dir", type=Path, help="与 --simulate 合用，保留模拟整机文件的历史代次，重启后继续"
    )
    parser.add_argument("--fpx-profile", type=Path)
    parser.add_argument(
        "--archive-only", action="store_true", help="只归档和比对原始文件，不调用文件后端或解析程序"
    )
    args = parser.parse_args()
    if args.archive_only and (args.simulate is not None or args.fpx_profile):
        parser.error("--archive-only 与 --simulate、--fpx-profile 互斥")
    ws = Workspace(args.root, read_only=True, fpx_profile=args.fpx_profile)
    if args.simulation_dir is not None and args.simulate is None:
        parser.error("--simulation-dir 需要 --simulate")
    create_server(
        ws,
        args.archive,
        args.simulate,
        archive_only=args.archive_only,
        simulation_dir=args.simulation_dir,
    ).run(transport="stdio")


if __name__ == "__main__":
    main()
