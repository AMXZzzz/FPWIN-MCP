"""WUME-MEWCP-03 §1.3.21. One bounded, explicit bench operation per plan."""

import secrets
import time
from typing import Literal

from mcp.types import ToolAnnotations
from pydantic import StrictBool, StrictInt

from .dt_snapshot import _origin, session, status
from .mewtocol import TTL, _point
from .project import check

Action = Literal["PROG", "RUN"]


def _eligible(cpu, action):
    check((cpu["model_code"], cpu["capacity_code"]) == ("20", "32"), "与 FP-XH 32k 台架识别码不符")
    check(cpu["remote"] and not cpu["test_mode"], "CPU 不在普通 REMOTE 状态")
    if action == "RUN":
        check(cpu["mode"] == "PROG", "短时 RUN 必须从 PROG 开始")
        check(
            not cpu["self_diagnostic_code"] and not set(cpu["errors"]) - {"battery", "battery_held"},
            "CPU 有故障，请先排查",
        )


def _switch(monitor, action, desired):
    # A lost acknowledgment may follow a successful change. Query the CPU independently.
    result = dict(acknowledged=False, verified=False, cpu=None)
    try:
        result["acknowledged"] = monitor._exchange(action) == "$RM"
    except (OSError, ValueError) as exc:
        result["ack_error"] = type(exc).__name__
    try:
        cpu = result["cpu"] = status(monitor)
        result["verified"] = cpu["mode"] == desired
    except (OSError, ValueError) as exc:
        result["status_error"] = type(exc).__name__
    return result


def _perform(monitor, cpu, action, dwell_ms, points):
    report = dict(
        action=action,
        target=monitor.target.info(),
        before=cpu,
        samples=[],
        verified=False,
        stop_verified=False,
    )
    if points:
        report["before_values"] = monitor._read_contacts(points)
    if action == "PROG" and cpu["mode"] == "PROG":
        return report | dict(unchanged=True, stop_verified=True, verified=True, after=cpu)
    if action == "RUN":
        start = time.monotonic()
        try:
            run = report["run"] = _switch(monitor, "#RMR", "RUN")
            if run["acknowledged"] and run["verified"]:
                for fraction in (0.5, 1.0):
                    time.sleep(max(0, start + dwell_ms * fraction / 1000 - time.monotonic()))
                    if points:
                        report["samples"].append(monitor._read_contacts(points))
        except (OSError, ValueError) as exc:
            report["sampling_error"] = type(exc).__name__
        finally:
            # Never retry RUN. Even an uncertain start must take the stop path.
            report["command_gap_ms"] = round((time.monotonic() - start) * 1000)
            stop = report["stop"] = _switch(monitor, "#RMP", "PROG")
    else:
        stop = report["stop"] = _switch(monitor, "#RMP", "PROG")
    report["after"] = stop["cpu"]
    report["stop_verified"] = stop["verified"]
    if not stop["verified"]:
        report["warning"] = "未确认 PLC 已停止，立即在台架核对并切回 PROG，禁止再次启动"
        return report
    if points:
        try:
            report["after_values"] = monitor._read_contacts(points)
        except (OSError, ValueError) as exc:
            report["sampling_error"] = type(exc).__name__
    report["verified"] = (
        stop["acknowledged"]
        and "sampling_error" not in report
        and (action == "PROG" or (report["run"]["acknowledged"] and report["run"]["verified"]))
    )
    return report


class ModeControl:
    def __init__(self, monitor):
        check(monitor.target.mode_control, "未授权模式控制")
        self.monitor = monitor
        self.pending = None

    def preview(self, action, dwell_ms=400, points=None):
        m = self.monitor
        with m.lock:
            self.pending = None
            check(action in ("RUN", "PROG"), "无效模式")
            check(type(dwell_ms) is int and 100 <= dwell_ms <= 3000, "请求间隔需为 100..3000 ms")
            points = [] if points is None else points
            check(
                isinstance(points, list) and len(points) <= 8 and (action == "RUN" or not points),
                "仅短时 RUN 可选最多 8 个触点",
            )
            if points:
                m._groups(points)
                check(all(_point(p).startswith(("R", "X", "Y")) for p in points), "仅允许触点")
            with session(m) as identity:
                cpu = status(m)
                _eligible(cpu, action)
                origin = _origin(m.target, cpu, identity)
            token = secrets.token_hex(16)
            self.pending = (
                token,
                time.monotonic() + TTL,
                identity,
                cpu.copy(),
                action,
                dwell_ms,
                points.copy(),
            )
            return dict(
                plan_id=token,
                expires_in_seconds=TTL,
                origin=origin,
                cpu=cpu,
                action=action,
                contacts=points,
                requested_ms=dwell_ms if action == "RUN" else None,
                expected_final_mode="PROG",
                simulated=m.peer is not None,
                warning="仅限已核对程序、无机构的隔离台架。启动可能驱动输出。请求间隔非硬件定时，断线可能无法停止。模拟器只改变模式位，不执行梯形图。",
            )

    def apply(self, plan_id, confirmed):
        m = self.monitor
        with m.lock:
            pending, self.pending = self.pending, None
            check(pending and confirmed is True and plan_id == pending[0], "未确认或计划无效")
            _, deadline, binding, before, action, dwell, points = pending
            check(time.monotonic() < deadline, "模式计划已过期")
            with session(m) as identity:
                check(identity == binding, "USB 身份已变化")
                cpu = status(m)
                check(cpu == before and time.monotonic() < deadline, "CPU 状态或计划有效期已变化")
                _eligible(cpu, action)
                return _perform(m, cpu, action, dwell, points)


def register(app, monitor, read):
    control = ModeControl(monitor)

    @app.tool(annotations=read)
    def preview_mewtocol_mode(
        action: Action, dwell_ms: StrictInt = 400, points: list[str] | None = None
    ) -> dict[str, object]:
        """仅预检 PROG 或短时 RUN 后回 PROG。展示台架、状态、风险和计划，取得用户明确同意。"""
        return control.preview(action, dwell_ms, points)

    @app.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=monitor.peer is None,
        )
    )
    def apply_mewtocol_mode(plan_id: str, confirmed: StrictBool) -> dict[str, object]:
        """仅执行刚获批准的一次台架计划。检查 stop_verified，未确认停止时立即现场处理，不自动重试。"""
        return control.apply(plan_id, confirmed)
