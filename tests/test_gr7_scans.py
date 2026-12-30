import unittest
from copy import deepcopy
from unittest.mock import patch

from fpwin_mcp import fpx_codec
from fpwin_mcp.fpx_program import inspect_body
from fpwin_mcp.fpx_project import _prepare
from fpwin_mcp.fpx_trace import requirements, trace_project


def data(op, *args):
    return dict(stages=["X0"], outputs=[dict(function=op, operands=list(args))])


def bit(contact, coil):
    return dict(stages=[contact], outputs=[dict(coil=coil)])


def program():
    return dict(
        programs=[
            dict(name="Read", networks=[bit("X0", "R0")]),
            dict(name="Off", enabled=False, networks=[bit("X2", "R0")]),
            dict(
                name="Count",
                networks=[
                    dict(stages=["R0", dict(edge="DF")], outputs=[dict(coil="R1")]),
                    dict(stages=["R1"], outputs=[dict(function="F35", operands=["DT10"])]),
                    dict(stages=["R0", dict(edge="DF/")], outputs=[dict(coil="Y1")]),
                ],
            ),
        ]
    )


class ProgramScans(unittest.TestCase):
    def test_end_of_scan_values_and_pagination(self):
        _, p, _ = _prepare(program())
        args = dict(
            bit_values={},
            scans=[{"X0": True}, {}, {"X0": False}, {"X0": True}],
            dt_values={"DT10": 8},
            edge_memory={"3/1/1": False, "3/3/1": False},
            points=["X0", "R1", "Y1", "DT10"],
        )
        result = trace_project(p, **args)
        self.assertEqual(result["mode"], "offline_project_watch")
        self.assertEqual(result["total"], 4)
        self.assertEqual(
            [list(i["values"].values()) for i in result["items"]],
            [
                [True, True, False, 9],
                [True, False, False, 9],
                [False, False, True, 9],
                [True, True, False, 10],
            ],
        )
        self.assertEqual(
            [i["changed"] for i in result["items"]],
            [[], ["R1"], ["X0", "Y1"], ["X0", "R1", "Y1", "DT10"]],
        )
        self.assertEqual([i["writes"]["DT10"] for i in result["items"]], [1, 0, 0, 1])
        self.assertEqual(result["items"][0]["writes"], {"X0": 0, "R1": 1, "Y1": 1, "DT10": 1})
        page = trace_project(p, offset=1, limit=1, **args)
        self.assertEqual(page["items"], result["items"][1:2])
        self.assertEqual(page["next_offset"], 2)
        for k in ("final_bits", "final_dt", "edge_memory"):
            self.assertEqual(page[k], result[k])
        self.assertFalse(result["hardware_access"])

    def test_watch_overlapping_writes_are_counted_per_word(self):
        _, p, _ = _prepare(
            dict(
                programs=[
                    dict(
                        name="One",
                        networks=[
                            data("F1", "K1", "DT2"),
                            data("F35", "DT3"),
                            bit("X0", "R0"),
                            bit("X1", "R0"),
                        ],
                    )
                ]
            )
        )
        result = trace_project(p, {"X0": True, "X1": False}, dt_values={}, points=["R0", "DT2", "DT3"])
        sample = result["items"][0]
        self.assertEqual(sample["values"], {"R0": False, "DT2": 1, "DT3": 1})
        self.assertEqual(sample["writes"], {"R0": 2, "DT2": 1, "DT3": 2})
        self.assertEqual(result["total"], 1)

    def test_watch_rejects_invalid_and_undefined_points(self):
        _, p, _ = _prepare(dict(programs=[dict(name="One", networks=[bit("X0", "R0")])]))
        for points in [
            [],
            "R0",
            ["R0", "R0"],
            ["x0"],
            [False],
            ["T0"],
            ["R5120"],
            ["DT65536"],
            [f"DT{i}" for i in range(65)],
        ]:
            with self.subTest(points=points):
                self.assertRaises(ValueError, trace_project, p, {"X0": True}, points=points)
        for missing in ("X1", "DT1"):
            with self.assertRaisesRegex(ValueError, f"第 1 次扫描停止。观察点 {missing}"):
                trace_project(p, {"X0": True}, points=[missing], offset=1)

    def test_discover_initial_values_before_scanning(self):
        _, p, _ = _prepare(program())
        report = requirements(p)
        self.assertEqual(report["inputs_by_kind"], {"bit_values": 1, "dt_values": 1, "edge_memory": 2})
        self.assertEqual(report["cycles"], 0)
        self.assertEqual(
            {r["address"] for r in report["items"] if r["initial"]}, {"X0", "DT10", "3/1/1", "3/3/1"}
        )
        self.assertNotIn("X2", [r["address"] for r in report["items"]])
        self.assertEqual(requirements(p, offset=1, limit=2)["items"], report["items"][1:3])

    def test_double_word_writer_overlap(self):
        _, p, _ = _prepare(
            dict(
                programs=[
                    dict(
                        name="Main",
                        networks=[
                            data("F1", "K1", "DT2"),
                            data("F35", "DT3"),
                            bit("X0", "R0"),
                            bit("X1", "R0"),
                        ],
                    )
                ]
            )
        )
        result = requirements(p)
        self.assertEqual(result["multiple_writers"], 2)
        self.assertEqual({r["address"] for r in result["items"] if r["writes"] > 1}, {"DT3", "R0"})
        self.assertEqual(result["inputs_by_kind"]["dt_values"], 2)

    def test_shared_state_and_edge_history(self):
        with patch.object(fpx_codec, "transform", side_effect=AssertionError("no DLL")):
            _, p, _ = _prepare(program())
            frames = [{"X0": True}, {}, {"X0": False}, {"X0": True}, {}]
            memory = {"3/1/1": False, "3/3/1": False}
            args = dict(bit_values={}, dt_values={"DT10": 8}, edge_memory=memory, scans=frames)
            saved = deepcopy(args)
            result = trace_project(p, **args)
            self.assertEqual(args, saved)
            self.assertEqual(result["cycles"], 5)
            self.assertEqual([b["pb"] for b in result["program_order"]], [1, 3])
            self.assertEqual(result["final_dt"], {"DT10": 10})
            self.assertTrue(result["final_bits"]["R0"])
            self.assertFalse(result["final_bits"]["Y1"])
            self.assertFalse(result["hardware_access"])
            self.assertFalse(result["live_verified"])
            self.assertEqual(
                [e["cycle"] for e in result["items"] if e["mnemonic"] == "DF" and e["power"]], [1, 4]
            )
            self.assertEqual(
                [e["cycle"] for e in result["items"] if e["mnemonic"] == "DF/" and e["power"]], [3]
            )
            self.assertEqual(result["edge_memory"], dict.fromkeys(memory, True))
            paged = trace_project(p, offset=2, limit=4, **args)
            self.assertEqual(paged["items"], result["items"][2:6])
            self.assertEqual(paged["final_dt"], result["final_dt"])
            again = trace_project(
                p, result["final_bits"], dt_values=result["final_dt"], edge_memory=result["edge_memory"]
            )
            self.assertEqual(again["final_dt"], result["final_dt"])

    def test_contact_pulses_have_independent_memory(self):
        nets = [bit("↑R0", "R1"), bit("↓R0", "R2")]
        out = inspect_body(
            networks=nets,
            view="trace",
            bit_values={"R0": True},
            scans=[{}, {}],
            edge_memory={"1/1/0": False, "1/2/0": False},
        )
        self.assertEqual([e["after"] for e in out["items"] if e["write"]], [True, False, False, False])
        again = inspect_body(
            networks=nets, view="trace", bit_values={"R0": False}, edge_memory=out["edge_memory"]
        )
        self.assertTrue(again["final_bits"]["R2"])

    def test_paired_words_and_overlap(self):
        nets = [
            data("F1", "K65535", "DT0"),
            data("F36", "DT0"),
            data("F23", "DT0", "K3", "DT2"),
            data("F28", "DT0", "DT2", "DT4"),
            dict(stages=[dict(compare="<", bits=32, left="DT4", right="K0")], outputs=[dict(coil="R1")]),
            data("F1", "DT0", "DT1"),
        ]
        result = inspect_body(networks=nets, view="trace", bit_values={"X0": True}, dt_values={})
        self.assertTrue(result["final_bits"]["R1"])
        self.assertEqual(result["final_dt"], dict(DT0=0, DT1=0, DT2=1, DT3=1, DT4=-3, DT5=-1))
        self.assertEqual(
            [e["after"] for e in result["items"] if e.get("bits") and e["write"]],
            [65535, 65536, 65539, -3, 65536],
        )
        held = inspect_body(
            networks=[data("F1", "DT2", "DT0")],
            view="trace",
            bit_values={"X0": False},
            dt_values={"DT0": -1, "DT1": -1},
        )
        self.assertEqual(held["items"][-1]["after"], -1)

    def test_reject_overflow_and_missing_inputs(self):
        for words in [dict(DT0=-1, DT1=32767), dict(DT0=0)]:
            self.assertRaises(
                ValueError,
                inspect_body,
                networks=[data("F36", "DT0")],
                view="trace",
                bit_values={"X0": True},
                dt_values=words,
            )
        _, p, _ = _prepare(program())
        for bad in [[], [{}] * 257, [{"Y1": True}], [{"X0": 1}], [{"x0": False}]]:
            with self.subTest(bad=bad[:1]), self.assertRaisesRegex(ValueError, "scans|扫描"):
                trace_project(p, {}, scans=bad)
        with self.assertRaisesRegex(ValueError, "3/1/1"):
            trace_project(p, {"X0": True})
        self.assertRaises(ValueError, inspect_body, networks=[{}], scans=[{}])
        self.assertRaises(ValueError, inspect_body, networks=[{}], edge_memory={})

    def test_unsupported_network_preserves_initial_state(self):
        _, p, _ = _prepare(
            dict(
                programs=[
                    dict(
                        name="Timer",
                        networks=[
                            bit("X0", "R2"),
                            dict(stages=["X0"], outputs=[dict(timer="T1", mode="TMR", preset="K100")]),
                        ],
                    )
                ]
            )
        )
        state = {"X0": True}
        with self.assertRaisesRegex(ValueError, "TMR"):
            trace_project(p, state)
        self.assertEqual(state, {"X0": True})
