"""Step ladder, fixed-size edits and bounded simulation, on synthetic records only."""

import asyncio
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from examples.verify_gr7_process import edits, inputs, sample
from fpwin_mcp.fpx import Native, integer
from fpwin_mcp.fpx_batch import apply_edits, inspect_batch, stage
from fpwin_mcp.fpx_defaults import defaults
from fpwin_mcp.fpx_instructions import decode, instruction_page, matches
from fpwin_mcp.fpx_layout import compile_layout, describe_layout
from fpwin_mcp.fpx_process import processes
from fpwin_mcp.fpx_program import _compile, _record, inspect_body
from fpwin_mcp.fpx_project import Block, _address_table, _assemble, _prepare, export_spec
from fpwin_mcp.fpx_trace import blockers, coverage, requirements, trace_project
from fpwin_mcp.gr7 import Gr7File
from fpwin_mcp.gr7_simulator import Controller
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace
from tests.test_runtime_dev3 import master


def variant(nonempty=False):
    rows = [dict(comment="Test only"), {}]
    if nonempty:
        rows.append(dict(contacts=["R3"], coil="R4"))
    _, n, data = _prepare(
        dict(
            programs=[
                dict(name="Notes", networks=rows),
                dict(name="Live", networks=[dict(contacts=["R0"], coil="R2")]),
                dict(name="Off", enabled=False),
            ]
        )
    )
    buf = bytearray(data)
    end = integer(data, n.sections[2][0] + 41 + 8, 8)
    buf[end - 19] = 0
    return Native(bytes(buf))


class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.spec = sample()
        self.rows = self.spec["programs"][0]["networks"]
        self.plan, self.native, _ = _prepare(self.spec)

    def test_measured_words_and_legacy_layout(self):
        self.assertEqual(self.plan["steps"], 28)
        nr = self.native.networks[0]
        for n, words in zip(
            nr,
            [
                "b800 f8f4 fa0c fc00",
                "b801 ffa8 f8ed fd50 fa40",
                "b806 f8c0 fa0c fc00 fa0d fc00",
                "f8f3 fa0c fc00 c912",
                "b802 f8f4 fa0d fc00",
                "f8f3 fa0d fc00 c913",
                "f8fc",
                "",
            ],
            strict=True,
        ):
            self.assertEqual(n.words, bytes.fromhex(words))
            if n.count:
                self.assertTrue(matches(n, decode(n), step_ladder=True))
            self.assertEqual(compile_layout(describe_layout(n)), _record(n))
        old = describe_layout(nr[0])
        old["instructions"][1]["mnemonic"] = "NSTL/NSTP"
        self.assertEqual(compile_layout(old), _record(nr[0]))
        old = describe_layout(nr[1])
        for op in old["instructions"][1:]:
            op["structural_only"] = True
        self.assertEqual(compile_layout(old), _record(nr[1]))
        self.assertTrue(export_spec(self.native)["matching_except_timestamps"])
        self.assertEqual(
            instruction_page(nr[1], 0, 3, include_flow=True)["flow"]["nodes"][-1]["join"], "NOT"
        )

    def test_graph_trace_and_renumber(self):
        route = processes(self.native, identifier=13)
        self.assertEqual(route["shortest_path"], ["1/1/1", "1/5/1"])
        self.assertEqual(route["clear_keys"], ["1/3/1"])
        self.assertTrue(route["items"][0]["can_renumber"])
        transitions = processes(self.native, "transitions", 12, offset=2, limit=1)
        self.assertEqual(transitions["items"][0]["source_process"], 12)
        self.assertEqual(transitions["items"][0]["condition"]["nodes"][0]["operands"], ["X2"])
        changed, log = apply_edits(self.native, edits())
        self.assertEqual(log["changed_sections"], [3, 40])
        self.assertEqual(changed.refs, self.native.refs)
        self.assertEqual(processes(changed, identifier=12)["shortest_path"], route["shortest_path"])
        restored, _ = apply_edits(changed, edits())
        self.assertEqual(restored.snapshot(), self.native.snapshot())
        self.assertEqual(restored.networks, self.native.networks)

    def test_static_blocker_reports_only_local_inputs_and_step_scope(self):
        outputs = [dict(timer="T1", mode="TMX", preset="K0")]
        self.rows.insert(4, dict(stages=["X0", [["X1"], ["X2"]]], outputs=outputs))
        self.rows.insert(-1, dict(stages=["R901F"], outputs=[dict(coil="R8")]))
        n = _prepare(self.spec)[1]
        plain = blockers(n)
        self.assertNotIn("local_condition", plain["items"][0])
        self.assertEqual(plain["by_program"], [dict(pb=1, name="LabMain", count=2)])
        a = blockers(n, limit=1, include_conditions=True)
        b = blockers(n, offset=a["next_offset"], limit=1, include_conditions=True)
        row, contact = a["items"][0], b["items"][0]
        self.assertEqual((row["key"], row["process"], row["row"], row["column"]), ("1/5/4", 12, 1, 9))
        graph = row["local_condition"]
        self.assertEqual(graph["root"], 3)
        self.assertEqual([x["operands"] for x in graph["nodes"]], [["X0"], ["X1"], ["X2"], []])
        self.assertEqual(graph["nodes"][-1]["inputs"], [0, 2])
        self.assertEqual(contact["mnemonic"], "ST")
        self.assertIsNone(contact["local_condition"])
        self.assertIsNone(contact["process"])
        self.assertEqual(a["by_program"], b["by_program"])

    def test_step_links_simultaneous_and_restore(self):
        self.rows[1:1] = [dict(stages=["X4"], next_process=13)]
        n = _prepare(self.spec)[1]
        first = dict(key="1/1/1", before=12, after=13)
        other = dict(key="1/2/1", before=13, after=12)
        swap = dict(operation="step_links", mapping=[first, other])
        changed, log = apply_edits(n, [swap])
        self.assertEqual(log["changed_sections"], [3, 40])
        self.assertEqual(processes(changed, identifier=13)["shortest_path"], ["1/1/1"])
        self.assertEqual(changed.networks[0][2:], n.networks[0][2:])
        self.assertTrue(export_spec(changed)["matching_except_timestamps"])
        restore = [
            dict(key=row["key"], before=row["after"], after=row["before"]) for row in (first, other)
        ]
        restored, _ = apply_edits(changed, [swap | dict(mapping=restore)])
        self.assertEqual(restored.snapshot(), n.snapshot())
        for invalid in (
            [first],
            [first, first],
            [first | dict(after=99)],
            [first | dict(key="1/1/0")],
            [other | dict(before=12)],
            [dict(key="1/6/1", before=13, after=12)],
        ):
            self.assertRaises(ValueError, apply_edits, n, [swap | dict(mapping=invalid)])

    def test_or_and_branch_condition(self):
        self.rows[0]["stages"] = [[["X0", "X1"], ["X2", "X3"]], "/X4"]
        n = _prepare(self.spec)[1]
        row = processes(n, "transitions")["items"][0]
        self.assertEqual(
            [r["join"] for r in row["condition"]["nodes"]], ["START", "AND", "START", "AND", "OR", "AND"]
        )
        self.assertTrue(export_spec(n)["matching_except_timestamps"])

    def test_edit_guards_and_atomicity(self):
        for before, after in ((12, 13), (12, 12), (12, 14), (12, 1000), (12, True), (10, 11)):
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                apply_edits(
                    self.native,
                    edits() + [dict(operation="step_map", mapping=[dict(before=before, after=after)])],
                )
        self.assertEqual(decode(self.native.select("#1", 1))[-1]["operands"], ["12"])
        with self.assertRaises(ValueError):
            apply_edits(
                self.native,
                [
                    dict(
                        operation="splice",
                        name="#1",
                        number=8,
                        remove_count=1,
                        networks=[dict(process=21)],
                    )
                ],
            )
        self.native.special_comments[0x0216, 12] = (0, ["A", "", ""])
        self.assertFalse(processes(self.native, identifier=12)["items"][0]["can_renumber"])
        self.assertRaises(ValueError, apply_edits, self.native, edits())

    def test_bad_programs(self):
        for pos, bad in [
            (0, dict(stages=["X0"], next_process=32)),
            (3, dict(process=13)),
            (6, {}),
            (0, dict(end_processes=True)),
            (3, dict(process=True)),
            (3, dict(process=1000)),
            (2, dict(stages=["X0"], clear_processes=[2, 1])),
            (1, dict(stages=[{"not": True}], outputs=[dict(coil="R1")])),
            (1, dict(stages=["X0"], outputs=[dict(coil="Y1", mode="ALT")])),
        ]:
            spec = sample()
            spec["programs"][0]["networks"][pos] = bad
            with self.subTest(row=bad), self.assertRaises(ValueError):
                _prepare(spec)

    def test_cache_is_per_snapshot_and_mutation_safe(self):
        from fpwin_mcp import fpx_program

        with patch.object(fpx_program, "_analyze", wraps=fpx_program._analyze) as analyze:
            result = inspect_body(native=self.native, name="#1", view="layouts", limit=1)
            result["items"][0]["layout"]["instructions"].clear()
            result = inspect_body(native=self.native, name="LabMain", view="layouts", limit=1)
            self.assertEqual(len(result["items"][0]["layout"]["instructions"]), 2)
            self.assertEqual(result["structural_networks"], 6)
            self.assertEqual(analyze.call_count, 1)
            changed, _ = apply_edits(self.native, edits())
            self.assertEqual(
                inspect_body(native=changed, name="#1")["items"][0]["definition"]["next_process"], 13
            )
            self.assertEqual(analyze.call_count, 2)

    def test_watch_and_replay(self):
        args = inputs()
        expected = trace_project(self.native, **args)
        self.assertEqual(
            [r["process_state"]["active"] for r in expected["items"]],
            [[], [12], [12, 13], [13], [13], []],
        )
        self.assertEqual([r["writes"]["R50"] for r in expected["items"]], [0, 1, 0, 0, 1, 0])
        self.assertEqual(
            [r["values"]["R50"] for r in expected["items"]], [False, True, True, True, False, False]
        )
        c = Controller()
        loaded = c.call(
            None, "load", spec=self.spec, bit_values=args["bit_values"], edge_memory=args["edge_memory"]
        )
        paused = c.call(
            None,
            "run",
            state_sha256=loaded["state_sha256"],
            scans=args["scans"],
            stop_when={"R13": True},
        )
        self.assertEqual(paused["cycles_completed"], 3)
        self.assertEqual(paused["process_state"]["pending"], [12])
        self.assertEqual(c.call(None, "trace")["process_state"], paused["process_state"])
        image = c.call(None, "readback")["image"]
        new = Controller()
        loaded = new.call(None, "load", spec=self.spec, **image)
        final = new.call(None, "run", state_sha256=loaded["state_sha256"], scans=args["scans"][3:])
        for key in ("final_bits", "edge_memory", "process_state"):
            self.assertEqual(final[key], expected[key])
        self.assertEqual(
            c.call(None, "reset", state_sha256=paused["state_sha256"])["cycles_completed"], 0
        )

    def test_backward_and_first_pulse(self):
        spec = sample()
        spec["programs"][0]["networks"] = [
            dict(stages=["X1"], next_process=2),
            dict(process=1),
            dict(stages=["R9015"], outputs=[dict(coil="R0")]),
            dict(process=2),
            dict(stages=["X2"], next_process=1),
            dict(end_processes=True),
        ]
        n = _prepare(spec)[1]
        result = trace_project(
            n, dict(R0=False, X1=True, X2=True), scans=[{}, dict(X1=False), {}], points=["R0"]
        )
        self.assertEqual([row["values"]["R0"] for row in result["items"]], [False, True, False])
        self.assertEqual(result["items"][0]["process_state"]["initial"], [1])
        for state in (
            {"active": [1]},
            dict(active=[55], initial=[], pending=[]),
            dict(active=[], initial=[], pending=[1]),
        ):
            self.assertRaises(ValueError, trace_project, n, {}, process_state=state)

    def test_master_reset_and_edge_retention(self):
        native = master()
        block = Block.new(dict(name="Main"))
        block.records = [
            _record(native.select("#1", 1)),
            _compile(dict(stages=["X1", dict(edge="DF")], outputs=[dict(coil="R0")])),
            _compile(dict(stages=["R9010"], outputs=[dict(timer="T1", mode="TMX", preset="K1")])),
            _record(native.select("#1", 3)),
        ]
        n = Native(_assemble(native.profile, [block], defaults(native.profile), _address_table({})))
        result = trace_project(
            n,
            dict(X0=True, X1=True),
            edge_memory={"1/2/1": False},
            scans=[{}, dict(X0=False, X1=False), dict(X0=True, X1=True)],
            elapsed_ms=[100, 100, 10],
            points=["T1", "R0"],
        )
        self.assertEqual(
            [r["values"] for r in result["items"]],
            [dict(T1=True, R0=True), dict(T1=False, R0=False), dict(T1=False, R0=False)],
        )
        self.assertEqual(result["timer_state"]["T1"]["elapsed_ms"], 10)
        self.assertRaises(ValueError, trace_project, n, dict(R9010=False), edge_memory={"1/2/1": False})

    def test_signed_k(self):
        spec = dict(
            programs=[
                dict(
                    name="Math",
                    networks=[
                        dict(stages=["X0"], outputs=[dict(function="F0", operands=["K-32768", "DT0"])])
                    ],
                )
            ]
        )
        n = _prepare(spec)[1]
        self.assertEqual(trace_project(n, {"X0": True}, dt_values={})["final_dt"], dict(DT0=-32768))
        ed = dict(operation="operand", name="#1", number=1, offset=1, index=1, operand="K-1")
        out, _ = apply_edits(n, [ed])
        self.assertEqual(trace_project(out, {"X0": True}, dt_values={})["final_dt"], dict(DT0=-1))
        self.assertRaises(ValueError, apply_edits, n, [ed | dict(operand="K-32769")])
        self.assertRaises(
            ValueError,
            _compile,
            dict(stages=["R1"], outputs=[dict(timer="T1", mode="TMX", preset="K-1")]),
        )


class PBVariants(unittest.TestCase):
    def test_no_padding_spec(self):
        _, native, _ = _prepare(
            dict(
                model="FP_XH_T",
                programs=[dict(name="TestMain", networks=[dict(contacts=["R0"], coil="R1")])],
            )
        )
        n = Native(native.data)
        spec = export_spec(n)["spec"]
        self.assertEqual(spec["aligned_padding"], 0)
        self.assertEqual(_prepare(spec)[1].padding_bytes, 0)
        self.assertRaises(ValueError, _prepare, spec | dict(aligned_padding=False))

    def test_empty_pb_preserved_only_on_checked_fixed_edit(self):
        n = variant()
        self.assertEqual(n.empty_variants(), [1])
        self.assertFalse(n.editable)
        edit = dict(operation="fixed_device", name="#2", number=1, row=1, column=1, address="R1")
        info = inspect_batch(n, "base", [edit])
        self.assertEqual(info["batch"]["changed_sections"], [3, 40])
        test = inspect_batch(
            n, "base", [edit], bit_values={"R0": True, "R1": False}, programs=["#2"], points=["R2"]
        )
        self.assertEqual(test["comparison"]["first_difference"], 1)
        self.assertTrue(test["comparison"]["isolated"])
        self.assertRaises(ValueError, stage, n, [edit], source_sha256="base")
        with patch("fpwin_mcp.fpx_codec.transform", side_effect=lambda data, **kw: data):
            raw, after, _ = stage(n, [edit], source_sha256="base", batch_sha256=info["batch_sha256"])
            self.assertEqual(Native(raw).networks, after.networks)
        self.assertEqual(after.programs, n.programs)
        self.assertEqual(n.networks[0], after.networks[0])
        self.assertEqual(n.refs, after.refs)
        self.assertEqual(n.special_comments, after.special_comments)
        for ed in (
            edit | dict(name="#1"),
            edit | dict(operation="device"),
            edit | dict(address="R4000"),
        ):
            self.assertRaises(ValueError, apply_edits, n, [ed])
        self.assertRaises(ValueError, apply_edits, variant(True), [edit])

    def test_resume_pb_trace(self):
        args = inputs()
        args.pop("points")
        frames = args.pop("scans")
        params = dict(view="trace", native=_prepare(sample())[1], name="#1")
        first = inspect_body(**params, **args, scans=frames[:3])
        second = inspect_body(
            **params,
            bit_values=first["final_bits"],
            edge_memory=first["edge_memory"],
            process_state=first["process_state"],
            scans=frames[3:],
        )
        full = inspect_body(**params, **args, scans=frames)
        for key in ("final_bits", "edge_memory", "process_state"):
            self.assertEqual(full[key], second[key])
        self.assertRaises(ValueError, inspect_body, networks=[{}], process_state={})

    def test_isolated_simulation(self):
        n = variant()
        self.assertEqual(coverage(n)["ready_blocks"], 1)
        self.assertEqual(blockers(n)["checked_blocks"], [2])
        self.assertRaises(ValueError, requirements, n)
        for names in (["Notes"], ["#3"], [], ["Live", "#2"]):
            self.assertRaises(ValueError, requirements, n, programs=names)
        report = trace_project(n, {"R0": True}, programs=["Live"])
        self.assertTrue(report["isolated"] and report["final_bits"]["R2"])
        self.assertEqual(report["program_order"], [dict(pb=2, name="Live")])
        self.assertEqual(report["items"][0]["pb"], 2)

    def test_mcp_read_only(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        ws = Workspace([root], read_only=True)
        spec = sample()
        original = deepcopy(spec)

        async def exercise():
            service = create_server(ws)
            _, native, data = _prepare(spec)
            ws.project = Gr7File(data)
            ws.project.decoded = native
            _, actual = await service.call_tool("trace_gr7_program", dict(view="processes"))
            self.assertFalse(any(row["can_renumber"] for row in actual["items"]))
            _, report = await service.call_tool("get_gr7_program", dict(include_control=True))
            self.assertEqual(report["step_ladder"]["renumber_blockers"], ["read_only_session"])
            for view in ("processes", "transitions", "process_issues", "coverage", "blockers"):
                _, result = await service.call_tool("trace_gr7_program", dict(spec=spec, view=view))
                self.assertFalse(result["hardware_access"])
            limited = deepcopy(spec)
            limited["programs"][0]["networks"].insert(
                4, dict(stages=["X6"], outputs=[dict(timer="T5", mode="TMX", preset="K0")])
            )
            _, gaps = await service.call_tool(
                "trace_gr7_program", dict(spec=limited, view="blockers", include_conditions=True)
            )
            self.assertEqual(gaps["items"][0]["local_condition"]["nodes"][0]["operands"], ["X6"])
            self.assertEqual(gaps["items"][0]["process"], 12)
            _, result = await service.call_tool(
                "trace_gr7_program", dict(spec=spec, view="watch", **inputs())
            )
            self.assertEqual(result["cycles"], 6)

        asyncio.run(exercise())
        self.assertEqual(spec, original)
