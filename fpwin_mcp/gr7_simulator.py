"""One bounded in-memory GR7 controller per MCP server. No PLC or IDE transport."""

import json
from copy import deepcopy

from . import fpx_serial
from .analysis import hash_json
from .fpx import Native
from .fpx_motion import Axes
from .fpx_process import ProcessState
from .fpx_project import _prepare, export_spec
from .fpx_runtime import clock, scan_cursor
from .fpx_trace import _active, _compile, _scan, external_timers, initial_state, trace_project
from .project import check, digest

CHECKPOINT_FORMAT = "fpwin-mcp/gr7-controller/v1"
MAX_CHECKPOINT = 2 * 1024 * 1024
IMAGE_KEYS = {
    "bit_values",
    "dt_values",
    "edge_memory",
    "timer_state",
    "process_state",
    "scan_state",
    "zero_timer_mode",
    "position_state",
    "dt_ranges",
    "offline_model",
    "network_range",
    "serial_state",
    "programs",
    "subroutine",
}
REPLAY_KEYS = {"scans", "elapsed_ms", "stop_when", "position_inputs"}


def _checksum(payload):
    # Same canonical JSON as hash_json. The digest detects accidental changes,
    # not provenance. Restore revalidates all data, even when the digest matches.
    try:
        data = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError("检查点必须是有效的 JSON 对象") from exc
    check(len(data) <= MAX_CHECKPOINT, "检查点内容超过 2 MiB")
    return digest(data)


def next_image(result, previous):
    """Carry the scan cursor and memory into the next batch without overwriting timer contacts."""
    image = dict(
        bit_values={k: v for k, v in result["final_bits"].items() if k not in result["timer_state"]},
        dt_values=result["final_dt"],
        edge_memory=result["edge_memory"],
        timer_state=result["timer_state"],
        scan_state=result["scan_state"],
    )
    for key in ("position_state", "process_state", "dt_ranges", "serial_state"):
        if key in result:
            image[key] = result[key]
    for key in ("zero_timer_mode", "programs", "subroutine", "offline_model", "network_range"):
        if key in previous:
            image[key] = previous[key]
    return image


class Controller:
    def __init__(self):
        self.native = self.origin = self.image = self.last = self.token = None
        self.revision = self.cycles = self.duration = 0

    def _status(self):
        return dict(
            mode="virtual_gr7",
            loaded=self.native is not None,
            state_sha256=self.token,
            cycles_completed=self.cycles,
            elapsed_total_ms=self.duration,
            hardware_access=False,
            live_verified=False,
            program_sha256=self.program_sha256 if self.native else None,
            unresolved_steps=list(self.unresolved_steps) if self.native else [],
        )

    def _commit(self, image, last=None, cycles=0, duration=0):
        self.revision += 1
        self.image, self.last, self.cycles, self.duration = image, last, cycles, duration
        self.token = hash_json([self.program_sha256, self.revision, image, cycles, duration])
        return self._status()

    def _checkpoint(self):
        program = export_spec(self.native)
        replay = None
        if self.last is not None:
            previous, params, base = self.last
            replay = dict(previous=previous, params=params, base=base)
        payload = dict(
            format=CHECKPOINT_FORMAT,
            spec=program["spec"],
            plan_sha256=program["plan_sha256"],
            origin=self.origin,
            image=self.image,
            cycles_completed=self.cycles,
            elapsed_total_ms=self.duration,
            replay=replay,
        )
        checksum = _checksum(payload)
        return self._status() | dict(
            checkpoint=deepcopy(payload) | dict(checkpoint_sha256=checksum), checkpoint_sha256=checksum
        )

    @classmethod
    def _candidate(cls, checkpoint):
        """Rebuild and replay in isolation. No file paths, provider, or active workspace."""
        check(
            isinstance(checkpoint, dict)
            and checkpoint.keys()
            == {
                "format",
                "spec",
                "plan_sha256",
                "origin",
                "image",
                "cycles_completed",
                "elapsed_total_ms",
                "replay",
                "checkpoint_sha256",
            }
            and checkpoint["format"] == CHECKPOINT_FORMAT,
            "GR7 检查点版本或字段不匹配",
        )
        payload = checkpoint.copy()
        checksum = payload.pop("checkpoint_sha256")
        check(_checksum(payload) == checksum, "检查点摘要不匹配")
        payload = deepcopy(payload)
        spec, origin, replay = payload["spec"], payload["origin"], payload["replay"]
        check(isinstance(spec, dict), "检查点需要完整的离线程序定义")
        candidate = cls()

        def load(image):
            check(isinstance(image, dict) and image.keys() <= IMAGE_KEYS, "检查点状态含未知字段")
            candidate.call(None, "load", spec=spec, state_sha256=candidate.token, **image)
            check(hash_json(candidate.image) == hash_json(image), "检查点状态不完整或与程序不符")

        load(origin)
        rebuilt = export_spec(candidate.native)
        check(
            rebuilt["plan_sha256"] == payload["plan_sha256"]
            and hash_json(rebuilt["spec"]) == hash_json(spec),
            "检查点程序与重建结果不符",
        )
        reset_image = candidate.origin
        hit = False
        if replay is not None:
            check(
                isinstance(replay, dict)
                and replay.keys() == {"previous", "params", "base"}
                and isinstance(replay["params"], dict)
                and replay["params"].keys() in (REPLAY_KEYS, REPLAY_KEYS | {"serial_inputs"}),
                "检查点回放参数不完整",
            )
            base = replay["base"]
            check(type(base) is int and base >= 0, "检查点回放起点错误")
            if base:
                load(replay["previous"])
                for key in (
                    "programs",
                    "subroutine",
                    "zero_timer_mode",
                    "offline_model",
                    "network_range",
                ):
                    check(
                        candidate.image.get(key) == reset_image.get(key),
                        "检查点执行范围或定时策略不一致",
                    )
                start = scan_cursor(reset_image.get("scan_state"))
                previous = scan_cursor(candidate.image.get("scan_state"))
                delta = previous["elapsed_ms"] - start["elapsed_ms"]
                check(
                    previous["cycles"] == start["cycles"] + base and 0 <= delta <= base * 86400000,
                    "检查点时钟不一致",
                )
                candidate._commit(candidate.image, cycles=base, duration=delta)
            else:
                check(
                    hash_json(replay["previous"]) == hash_json(reset_image), "首次回放必须从装载初值开始"
                )
            result = candidate.call(
                None, "run", state_sha256=candidate.token, limit=1, **replay["params"]
            )
            hit = result["breakpoint_hit"]
            candidate.origin = reset_image
        check(
            all(type(payload[k]) is int for k in ("cycles_completed", "elapsed_total_ms"))
            and candidate.cycles == payload["cycles_completed"]
            and candidate.duration == payload["elapsed_total_ms"]
            and hash_json(candidate.image) == hash_json(payload["image"]),
            "检查点扫描计数、时间或回放结果不一致",
        )
        return candidate, dict(
            validated=True,
            checkpoint_sha256=checksum,
            checkpoint_cycles=candidate.cycles,
            checkpoint_elapsed_ms=candidate.duration,
            breakpoint_hit=hit,
        )

    def call(
        self,
        ws,
        action,
        *,
        spec=None,
        checkpoint=None,
        bit_values=None,
        dt_values=None,
        edge_memory=None,
        timer_state=None,
        process_state=None,
        scan_state=None,
        zero_timer_mode=None,
        position_state=None,
        position_inputs=None,
        offline_model=None,
        network_range=None,
        dt_ranges=None,
        serial_state=None,
        serial_inputs=None,
        programs=None,
        subroutine=None,
        scans=None,
        elapsed_ms=None,
        stop_when=None,
        points=None,
        state_sha256=None,
        debug=None,
        offset=0,
        limit=100,
    ):
        running = action in {"step", "run", "debug"}
        check((debug is not None) == (action == "debug"), "仅 debug 操作需要提供 debug 断点")
        check(
            checkpoint is None or action in {"validate", "restore"},
            "仅 validate/restore 接收 checkpoint",
        )
        if action != "load":
            check(
                all(
                    v is None
                    for v in (
                        spec,
                        bit_values,
                        dt_values,
                        edge_memory,
                        timer_state,
                        process_state,
                        scan_state,
                        zero_timer_mode,
                        position_state,
                        offline_model,
                        network_range,
                        serial_state,
                        dt_ranges,
                        programs,
                        subroutine,
                    )
                ),
                "仅 load 接收程序和初值",
            )
        if not running:
            check(
                all(
                    v is None
                    for v in (scans, elapsed_ms, points, stop_when, position_inputs, serial_inputs)
                ),
                "仅 step/run 接收扫描参数",
            )
        if action == "status":
            return self._status()
        if action in {"validate", "restore"}:
            if action == "restore":
                check(state_sha256 == self.token, "请读取当前虚拟控制器状态，再传入匹配的 state_sha256")
            try:
                candidate, report = self._candidate(checkpoint)
            except (
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
                OverflowError,
                RecursionError,
            ) as exc:
                raise ValueError("检查点中的程序或扫描参数无效") from exc
            if action == "validate":
                return self._status() | report
            self.unresolved_steps = candidate.unresolved_steps
            self.native, self.program_sha256, self.origin = (
                candidate.native,
                candidate.program_sha256,
                candidate.origin,
            )
            return (
                self._commit(candidate.image, candidate.last, candidate.cycles, candidate.duration)
                | report
            )
        if self.native is None:
            check(action == "load", "请先 load 虚拟控制器")
        if action == "checkpoint":
            return self._checkpoint()
        if action == "load" or running or action in {"reset", "unload"}:
            check(state_sha256 == self.token, "请读取当前虚拟控制器状态，再传入匹配的 state_sha256")
        if action == "load":
            if spec is None:
                native = Native(ws.fpx().padded_data())
            else:
                _, native, _ = _prepare(spec)
            model = "strict" if offline_model is None else offline_model
            program, required = _compile(
                _active(native, programs), 1, subroutine, native, model, network_range
            )
            axes = Axes(program, native, position_state)
            processes = ProcessState(program, process_state, across_blocks=model == "fp_xh")
            bits, words, edges = initial_state(
                required,
                bit_values,
                {} if dt_values is None else dt_values,
                edge_memory,
                external_timers(program),
                dt_ranges,
            )
            serial = fpx_serial.Serial(native, model, serial_state, None, 1)
            policy = "strict" if zero_timer_mode is None else zero_timer_mode
            timers, _ = clock(program, [{}], [0], timer_state, {}, policy)
            origin = dict(bit_values=bits, **words.snapshot(), edge_memory=edges, timer_state=timers)
            if network_range is not None:
                origin["network_range"] = network_range.copy()
            if model != "strict":
                origin["offline_model"] = model
            if serial.ports:
                origin["serial_state"] = serial.ports
            if policy != "strict":
                origin["zero_timer_mode"] = policy
            if axes.enabled:
                origin["position_state"] = axes.snapshot()
            if scan_state is not None:
                origin["scan_state"] = scan_cursor(scan_state)
            if processes.defined:
                origin["process_state"] = processes.snapshot()
            if programs is not None:
                origin["programs"] = programs.copy()
            if subroutine is not None:
                origin["subroutine"] = subroutine
            self.program_sha256 = digest(native.data)
            self.unresolved_steps = tuple(processes.unresolved)
            self.native, self.origin = native, origin
            return self._commit(origin)
        if action == "reset":
            return self._commit(self.origin)
        if action == "unload":
            self.native = self.origin = self.image = self.last = self.token = None
            self.cycles = self.duration = 0
            return self._status()
        if action == "readback":
            try:
                program = export_spec(self.native)
            except ValueError as exc:
                program = dict(spec=None, matching_except_timestamps=False, reason=str(exc))
            return self._status() | dict(image=deepcopy(self.image)) | program
        if action == "trace":
            check(self.last is not None, "没有可回放的扫描")
            previous, params, base = self.last
            result = trace_project(self.native, **previous, **params, offset=offset, limit=limit)
            return result | self._status() | dict(start_cycle=base + 1, replay=True)
        if action == "debug":
            check(
                stop_when is None and offset == 0 and limit == 100,
                "debug 请使用事件断点，不接受扫描停止条件或分页",
            )
            image = deepcopy(self.image)
            blocks = _active(self.native, image.pop("programs", None))
            bit_values = image.pop("bit_values")
            result = _scan(
                blocks,
                bit_values,
                0,
                1,
                image.pop("dt_values", None),
                scans,
                image.pop("edge_memory", None),
                **image,
                elapsed_ms=elapsed_ms,
                points=points,
                position_inputs=position_inputs,
                native=self.native,
                debug=debug,
                serial_inputs=serial_inputs,
            )
            return (
                self._status()
                | result
                | dict(
                    preview_only=True,
                    start_cycle=self.cycles + 1,
                    note="离线预演到指定执行事件之后。未提交扫描状态。使用原参数和 next_event_index 从原状态预演下一事件。",
                )
            )
        check(running, "未知仿真操作")
        if action == "step":
            check(scans is None or len(scans) == 1, "step 仅执行一次扫描")
        params = dict(
            scans=scans, elapsed_ms=elapsed_ms, stop_when=stop_when, position_inputs=position_inputs
        )
        if serial_inputs is not None:
            params["serial_inputs"] = serial_inputs
        result = trace_project(
            self.native, **self.image, **params, points=points, offset=offset, limit=limit
        )
        # No mutation until every requested scan up to the breakpoint has succeeded.
        image = next_image(result, self.image)
        base = self.cycles
        status = self._commit(
            deepcopy(image),
            (self.image, deepcopy(params), base),
            base + result["cycles"],
            self.duration + result["duration_ms"],
        )
        return result | status | dict(start_cycle=base + 1, replay=False)
