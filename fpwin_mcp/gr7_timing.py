"""Bounded, repeatable experiments at scan boundaries. Never connect to a PLC."""

from __future__ import annotations

from copy import deepcopy

from pydantic import StrictInt

from . import fpx_trace as tr
from . import fpx_words as mem
from .fpx import device_address
from .project import check


def _bit(point):
    check(
        isinstance(point, str) and point.startswith(("R", "X")) and point == point.upper(),
        "只允许输入 X 或普通 R",
    )
    dev, n = device_address(point)
    check(dev == 0 or (dev == 2 and n < 512 * 16), "禁止写入特殊继电器")


def _site(event):
    return {k: event[k] for k in ("pb", "network", "offset", "mnemonic")}


class Recorder:
    def __init__(self, stimuli, pulse, start, width):
        self.stimuli = stimuli
        self.pulse = pulse
        self.start = start
        self.width = width
        self.high_reads = 0
        self.samples = []
        self.count = 0
        self.conflicts = []
        self.conflict_count = 0
        self.activity = {}

    def begin(self, cycle, state, words):
        self.last = {}
        for key, value in self.stimuli[cycle - 1].items():
            if mem.dt(key):
                check(words is not None, "外部 DT 写入需要 dt_values 或 dt_ranges")
                words[key] = value
            else:
                state[key] = value
        if self.pulse:
            # One external edge, not a force: a PLC instruction can clear the latch.
            if cycle == self.start:
                state[self.pulse] = True
            elif cycle == self.start + self.width or cycle == 1:
                state[self.pulse] = False

    def write(self, event, address, value):
        item = dict(value=value, **_site(event))
        if address in self.last and value != self.last[address]["value"]:
            self.conflict_count += 1
            if len(self.conflicts) < 32:
                self.conflicts.append(
                    dict(cycle=event["cycle"], address=address, earlier=self.last[address], later=item)
                )
        self.last[address] = item
        self.count += 1
        if len(self.samples) < 48:
            self.samples.append(dict(cycle=event["cycle"], address=address, **item))

    def read(self, event):
        if event["mnemonic"] in ("CALL", "F159"):
            key = (event["pb"], event["network"], event["offset"])
            row = self.activity.setdefault(
                key,
                dict(
                    **_site(event),
                    operands=event["operands"],
                    evaluations=0,
                    powered=0,
                    first_powered_cycle=None,
                ),
            )
            row["evaluations"] += 1
            if event["power"]:
                row["powered"] += 1
                if row["first_powered_cycle"] is None:
                    row["first_powered_cycle"] = event["cycle"]
        if (
            self.pulse
            and event["mnemonic"] in tr.CONTACTS
            and event.get("device") == self.pulse
            and event.get("before") is True
        ):
            self.high_reads += 1


def analyze(native, points, inputs, *, external_inputs=None, pulse=None, starts=None, width=1):
    check(
        isinstance(inputs, dict)
        and isinstance(inputs.get("bit_values"), dict)
        and inputs.keys()
        <= {
            "programs",
            "subroutine",
            "network_range",
            "bit_values",
            "dt_values",
            "scans",
            "edge_memory",
            "elapsed_ms",
            "timer_state",
            "process_state",
            "scan_state",
            "zero_timer_mode",
            "position_state",
            "position_inputs",
            "offline_model",
            "serial_state",
            "serial_inputs",
            "dt_ranges",
        },
        "inputs 需要 bit_values 和受支持的扫描参数，不接受断点、分页或嵌套调用",
    )
    tr._watch_points(points)
    check(len(points) <= 16, "时序对照每次最多 16 个观察点")
    scans = inputs.get("scans", [{}])
    check(
        isinstance(scans, list) and 1 <= len(scans) <= 256 and all(isinstance(x, dict) for x in scans),
        "scans 需要 1..256 次输入",
    )
    n = len(scans)
    if external_inputs is None:
        external_inputs = [{} for _ in range(n)]
    check(
        isinstance(external_inputs, list) and len(external_inputs) == n,
        "external_inputs 与 scans 须等长",
    )
    for x, frame in zip(scans, external_inputs, strict=True):
        check(
            isinstance(frame, dict) and len(frame) <= 256 and not frame.keys() & x.keys(),
            "每次外部写入限 256 点，不能与 scans 重复写同一地址",
        )
        for key, value in frame.items():
            if mem.dt(key):
                check(
                    type(value) is int and -32768 <= value <= 32767, "外部 DT 值必须是有符号 16 位整数"
                )
            else:
                _bit(key)
                check(type(value) is bool, "X/R 外部输入必须是布尔值")
    if pulse is not None:
        _bit(pulse)
        check(type(width) is int and 1 <= width <= n, "width 需为正整数扫描次数")
        check(
            isinstance(starts, list)
            and 1 <= len(starts) <= 16
            and all(type(x) is int and 1 <= x <= n - width + 1 for x in starts)
            and len(set(starts)) == len(starts),
            "starts 为 1..16 个不重复的起始扫描号，脉冲必须落在扫描范围内",
        )
        check(not any(pulse in x for x in scans + external_inputs), "脉冲点不能同时由其他输入提供")
        check(not inputs["bit_values"].get(pulse, False), "脉冲初值必须为低")
    else:
        check(starts is None and type(width) is int and width == 1, "指定 starts 或 width 时需要 pulse")
        starts = [None]

    cases = []
    baseline = None
    changed = set()
    for start in starts:
        recorder = Recorder(external_inputs, pulse, start, width)
        result = tr.trace_project(native, points=points, limit=n, observer=recorder, **deepcopy(inputs))
        snapshots = [item["values"] for item in result["items"]]
        if baseline is None:
            baseline = snapshots
            order = result["program_order"]
            unresolved = result.get("unresolved_steps", [])
            assumptions = result.get("assumptions", {})
        first = {}
        for i, (ref, cur) in enumerate(zip(baseline, snapshots, strict=True), 1):
            for point in points:
                if ref[point] != cur[point]:
                    first.setdefault(point, i)
                    changed.add(point)
        cases.append(
            dict(
                start=start,
                final=snapshots[-1],
                first_difference=first,
                transitions=[
                    dict(
                        cycle=i + 1,
                        values={
                            key: v for key, v in row.items() if i == 0 or snapshots[i - 1][key] != v
                        },
                    )
                    for i, row in enumerate(snapshots)
                    if i == 0 or row != snapshots[i - 1]
                ][:32],
                transitions_total=sum(
                    i == 0 or row != snapshots[i - 1] for i, row in enumerate(snapshots)
                ),
                pulse_high_contact_reads=recorder.high_reads if pulse else None,
                activity=list(recorder.activity.values())[:64],
                activity_sites=len(recorder.activity),
                f159_powered=sum(
                    e["powered"] for e in recorder.activity.values() if e["mnemonic"] == "F159"
                ),
                write_count=recorder.count,
                writes=recorder.samples,
                overwrite_count=recorder.conflict_count,
                overwrites=recorder.conflicts,
            )
        )
    return dict(
        mode="offline_timing",
        hardware_access=False,
        live_verified=False,
        cycles=n,
        pulse=pulse,
        width=width if pulse else None,
        cases=cases,
        program_order=order,
        unresolved_steps=unresolved,
        isolated=any(inputs.get(k) is not None for k in ("programs", "subroutine", "network_range")),
        assumptions=assumptions,
        timing_sensitive_points=sorted(changed - {pulse}),
        final_sensitive_points=[
            key for key in points if key != pulse and len({case["final"][key] for case in cases}) > 1
        ],
        note="逐例从同一初值重放。首例是对照，扫描前写入外部信号，R 可能被梯形图复位。同扫异值写入及脉冲未被直接触点读到仅是线索。每例最多列 32 个变化、48 次写入、32 处覆盖、64 处 CALL/F159，计数不截断。",
    )


def register(tool, read, ws):
    @tool(read)
    def analyze_gr7_timing(
        points: list[str],
        inputs: dict,
        external_inputs: list[dict] | None = None,
        pulse: str | None = None,
        starts: list[StrictInt] | None = None,
        width: StrictInt = 1,
        spec: dict | None = None,
    ) -> dict[str, object]:
        """离线扫描比较脉冲到达时刻、未采到的脉冲和同一扫描异值覆盖。inputs 使用 trace_gr7_program 的 bit_values、scans、elapsed_ms 等。external_inputs 可逐扫写入普通 R、X 及 DT；pulse 如 X0 或 R702，starts 如 [1,2]，width 单位为扫描。省略 programs 按文件顺序联合执行所有启用块。可传合成 spec，禁止接入实机。"""
        from .fpx_project import _prepare

        native = _prepare(spec)[1] if spec is not None else ws.fpx()
        return analyze(
            native,
            points,
            inputs,
            external_inputs=external_inputs,
            pulse=pulse,
            starts=starts,
            width=width,
        )
