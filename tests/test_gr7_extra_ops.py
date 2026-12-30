"""Synthetic PB round trips and FP0R request traces. No hardware required."""

import json
import unittest
from copy import deepcopy

from examples.verify_gr7_motion import frames, initial
from examples.verify_gr7_motion import lab as xh_lab
from examples.verify_gr7_process import inputs, sample
from fpwin_mcp.analysis import hash_json
from fpwin_mcp.fpx_batch import apply_edits
from fpwin_mcp.fpx_instructions import decode
from fpwin_mcp.fpx_project import _prepare, export_spec
from fpwin_mcp.fpx_trace import blockers, position_sites, requirements, trace_project
from fpwin_mcp.fpx_words import signed
from fpwin_mcp.gr7_simulator import MAX_CHECKPOINT, Controller


def rung(name="F172", table="DT300", channel="K0", bit="X0"):
    return dict(stages=[bit], outputs=[dict(function=name, operands=[table, channel])])


def lab(*networks, model="FP0R16"):
    return dict(model=model, programs=[dict(name="Lab", networks=list(networks))])


def native(*networks, model="FP0R16"):
    return _prepare(lab(*networks, model=model))[1]


def table(code=0x10000010, target=None):
    values = [code, 1000, 7000, 100, 100]
    if target is not None:
        values.append(target)
    return {
        f"DT{300 + i * 2 + j}": signed(value >> (16 * j), 16)
        for i, value in enumerate(values)
        for j in range(2)
    }


def checkpoint(controller):
    saved = controller.call(None, "checkpoint")
    assert saved["checkpoint"]["checkpoint_sha256"] == saved["checkpoint_sha256"]
    return json.loads(json.dumps(saved["checkpoint"]))


class TestCheckpoints(unittest.TestCase):
    def test_checkpoint_limits_and_missing_spec(self):
        c = Controller()
        self.assertRaises(ValueError, c.call, None, "checkpoint")
        c.call(None, "load", spec=lab(rung()), bit_values={"X0": False})
        state = checkpoint(c)
        with self.assertRaisesRegex(ValueError, "2 MiB"):
            c.call(None, "validate", checkpoint=state | dict(spec={"path": "x" * MAX_CHECKPOINT}))
        self.assertRaises(
            ValueError,
            c.call,
            None,
            "restore",
            checkpoint=state | dict(path="project.fpx"),
            state_sha256=c.token,
        )
        self.assertEqual(checkpoint(c), state)

    def test_steps_and_breakpoint_replay(self):
        c = Controller()
        args = inputs()
        c.call(
            None, "load", spec=sample(), bit_values=args["bit_values"], edge_memory=args["edge_memory"]
        )
        origin = deepcopy(c.image)
        c.call(None, "run", state_sha256=c.token, scans=args["scans"], stop_when={"R13": True})
        cp = checkpoint(c)
        other = Controller()
        verified = other.call(None, "validate", checkpoint=cp)
        self.assertFalse(verified["loaded"])
        self.assertTrue(verified["validated"])
        status = other.call(None, "restore", checkpoint=cp)
        self.assertEqual(status["cycles_completed"], 3)
        self.assertTrue(status["breakpoint_hit"])
        self.assertEqual(other.image["process_state"]["pending"], [12])
        self.assertEqual(other.call(None, "trace")["items"], c.call(None, "trace")["items"])
        self.assertEqual(checkpoint(other), cp)
        for ctl in (c, other):
            ctl.call(None, "run", scans=args["scans"][3:], state_sha256=ctl.token)
        self.assertEqual(c.image, other.image)
        other.call(None, "reset", state_sha256=other.token)
        self.assertEqual(other.image, origin)

    def test_timer_resume_and_clock(self):
        n = lab(dict(stages=["X0"], outputs=[dict(timer="T1", mode="TMX", preset="K1")]))
        c = Controller()
        c.call(None, "load", spec=n, bit_values={"X0": True}, scan_state=dict(cycles=23, elapsed_ms=71))
        for ms in (25, 35):
            c.call(None, "step", elapsed_ms=[ms], state_sha256=c.token)
        other = Controller()
        status = other.call(None, "restore", checkpoint=checkpoint(c))
        self.assertEqual((status["cycles_completed"], status["elapsed_total_ms"]), (2, 60))
        self.assertEqual(other.image["timer_state"]["T1"]["elapsed_ms"], 60)
        self.assertEqual(other.call(None, "trace")["start_cycle"], 2)
        result = other.call(
            None,
            "run",
            scans=[{}, {}, {}],
            elapsed_ms=[39, 1, 1],
            stop_when={"T1": True},
            state_sha256=other.token,
        )
        self.assertEqual(result["cycles_completed"], 4)
        self.assertEqual(result["scan_state"], dict(cycles=27, elapsed_ms=171))
        self.assertTrue(result["breakpoint_hit"])

    def test_motion_resume_and_pre_scan_checkpoint(self):
        c = Controller()
        c.call(None, "load", spec=xh_lab(), **initial())
        origin = checkpoint(c)
        c.call(None, "step", state_sha256=c.token, elapsed_ms=[0])
        state = checkpoint(c)
        other = Controller()
        other.call(None, "restore", checkpoint=state)
        self.assertEqual(other.image["position_state"], c.image["position_state"])
        args = {k: v[1:] if k != "points" else v for k, v in frames().items()}
        for ctl in (c, other):
            ctl.call(None, "run", state_sha256=ctl.token, **args)
        self.assertEqual(c.image, other.image)
        other.call(None, "restore", checkpoint=origin, state_sha256=other.token)
        self.assertEqual(checkpoint(other), origin)
        self.assertRaises(ValueError, other.call, None, "trace")

    def test_stale_tokens_and_tamper_leave_controller_unchanged(self):
        c = Controller()
        c.call(None, "load", spec=lab(rung()), bit_values={"X0": True}, dt_values=table())
        start = c.token
        c.call(None, "step", state_sha256=start)
        before = checkpoint(c)
        token = c.token
        self.assertRaises(ValueError, c.call, None, "restore", checkpoint=before, state_sha256=start)
        self.assertRaises(ValueError, c.call, None, "load", checkpoint=before, state_sha256=token)
        self.assertRaises(
            ValueError, c.call, None, "validate", checkpoint=before | dict(cycles_completed=55)
        )
        for path, value in [
            (["format"], "unsupported/v2"),
            (["cycles_completed"], False),
            (["image", "dt_values", "DT300"], 0),
            (["replay", "params", "scans"], [{"X0": False}]),
            (["replay", "params", "path"], "bad.fpx"),
            (["origin", "action"], "load"),
            (["spec", "programs", 0, "name"], "Renamed"),
            (["spec"], None),
        ]:
            broken = deepcopy(before)
            del broken["checkpoint_sha256"]
            cursor = broken
            for key in path[:-1]:
                cursor = cursor[key]
            cursor[path[-1]] = value
            broken["checkpoint_sha256"] = hash_json(broken)
            with self.subTest(path=path), self.assertRaises(ValueError):
                c.call(None, "restore", checkpoint=broken, state_sha256=token)
        self.assertEqual(c.token, token)
        self.assertEqual(checkpoint(c), before)
        restored = c.call(None, "restore", checkpoint=before, state_sha256=token)
        self.assertNotEqual(restored["state_sha256"], token)
        before["image"]["dt_values"]["DT300"] = 0
        self.assertEqual(c.image["dt_values"]["DT300"], 16)


class TestFP0RPulse(unittest.TestCase):
    def test_pwm_duty_trace_and_channel(self):
        n = native(rung("F0", "K500", "DT101", "X1"), rung("F173", "DT100", "K3"))
        self.assertEqual(decode(n.networks[0][1])[1]["function"], "F173_PWMH")
        self.assertTrue(export_spec(n)["matching_except_timestamps"])
        info = position_sites(n)["items"][0]
        self.assertEqual((info["output_reference"], info["busy_reference"]), ("Y6", "R9123"))
        self.assertEqual(info["sources"], ["DT100", "DT101"])
        result = trace_project(
            n,
            dict(X0=True, X1=False),
            dt_values={"DT100": 13, "DT101": 600},
            scans=[{}, {"X1": True}, {"X0": False}],
        )
        rows = [e for e in result["items"] if e["mnemonic"] == "F173"]
        self.assertEqual([e["command"] for e in rows], ["pwm", "held", "pwm_stop"])
        self.assertEqual([e["duty_percent"] for e in rows[:2]], [60, 50])
        self.assertEqual(rows[0]["frequency_hz"], 1000)
        self.assertEqual(result["position_events"], dict(pwm=1, pwm_stop=1))
        self.assertNotIn("Y6", result["final_bits"])

    def test_pwm_boundaries(self):
        n = native(rung("F173", "DT12313"))
        self.assertRaises(ValueError, native, rung("F173", "DT12314"))
        for code, hz in [(3, 6), (4, 7.5), (18, 4800)]:
            result = trace_project(n, dict(X0=True), dt_values={"DT12313": code, "DT12314": 999})
            self.assertEqual(result["items"][1]["frequency_hz"], hz)
        for code, duty in [(2, 0), (19, 0), (13, -1), (13, 1000)]:
            self.assertRaises(
                ValueError, trace_project, n, dict(X0=True), dt_values={"DT12313": code, "DT12314": duty}
            )

    def test_words_export_and_sites(self):
        n = native(rung("F171", "DT100", "K1"), rung())
        first, second = [decode(net)[1] for net in n.networks[0][:2]]
        self.assertEqual(first["function"], "F171_SPDH")
        self.assertEqual(first["words"], ["F8AB", "FA64", "FB00", "FA01", "FC00"])
        self.assertEqual(second["function"], "F172_PLSH")
        self.assertEqual(second["words"], ["F8AC", "FA2C", "FB01", "FA00", "FC00"])
        self.assertTrue(export_spec(n)["matching_except_timestamps"])
        self.assertEqual(blockers(n)["modeled"], {"F171": 1, "F172": 1})
        req = requirements(n)["inputs_by_kind"]
        self.assertEqual(req["dt_values"], 28)
        self.assertNotIn("position_state.words", req)
        sites = position_sites(n, include_conditions=True)["items"]
        self.assertEqual(
            sites[0]["words"][11],
            dict(address="DT111", field="target_value", part="high", startup_value=None),
        )
        self.assertEqual(sites[1]["local_condition"]["nodes"][0]["operands"], ["X0"])

    def test_edit_and_model_bounds(self):
        n = native(rung())
        edit = dict(operation="operand", name="Lab", number=1, offset=1, index=1, operand="DT12303")
        updated, _ = apply_edits(n, [edit, edit | dict(index=2, operand="K3")])
        self.assertEqual(decode(updated.networks[0][0])[1]["operands"], ["DT12303", "K3"])
        for invalid in [
            dict(operand="DT12304"),
            dict(index=2, operand="K4"),
            dict(index=2, operand="H1"),
        ]:
            self.assertRaises(ValueError, apply_edits, n, [edit | invalid])
        self.assertEqual(decode(n.networks[0][0])[1]["operands"], ["DT300", "K0"])
        for model in ["FP0R_T32", "FP0R_C32", "FP0R_C32CTT23", "FP0R_F32"]:
            native(rung("F171", "DT32753"), model=model)
            self.assertRaises(ValueError, native, rung("F171", "DT32754"), model=model)
        for value in ["I0DT300", "H1", "DT12304", "DT65535"]:
            self.assertRaises(ValueError, native, rung(table=value))
        for ch in ["H1", "K-1", "K4", "DT0"]:
            self.assertRaises(ValueError, native, rung(channel=ch))
        self.assertRaisesRegex(ValueError, "FP0R", native, rung(), model="FP_XH_T")

    def test_jog_and_release(self):
        n = native(rung())
        words = table()
        result = trace_project(n, dict(X0=True), dt_values=words, scans=[{}, {}, dict(X0=False)])
        steps = [event for event in result["items"] if event["mnemonic"] == "F172"]
        self.assertEqual([step["command"] for step in steps], ["jog", "held", "jog_stop"])
        self.assertEqual(steps[0]["mode"], "reverse")
        self.assertFalse(steps[0]["simulated_motion"])
        self.assertNotIn("target_value", steps[0])
        self.assertEqual(result["final_dt"], words)
        self.assertEqual(result["final_bits"], {"X0": False})
        self.assertEqual(result["position_events"], dict(jog=1, jog_stop=1))
        self.assertFalse(result["live_verified"])

    def test_control_interpretation_and_signed_values(self):
        for name, code, mode in [
            ("F171", 0x10000000, "relative"),
            ("F171", 0x10000010, "absolute"),
            ("F171", 0x10010002, "relative"),
            ("F172", 0x10010011, "absolute"),
            ("F172", 0x10010000, "relative"),
        ]:
            with self.subTest(name=name, code=code):
                event = trace_project(native(rung(name)), dict(X0=True), dt_values=table(code, -45600))[
                    "items"
                ][1]
                self.assertEqual(event["mode"], mode)
                self.assertEqual(event["target_value"], -45600)
                self.assertEqual(event["motion_type"], (code >> 16) & 1)
                self.assertEqual(event["output"], ["cw_ccw", "forward_off", "forward_on"][code & 15])

    def test_jog_positioning_layouts(self):
        n = native(rung("F171"))
        site = position_sites(n)["items"][0]
        self.assertEqual(site["jog_positioning_type1_words"][8]["field"], "target2_hz")
        self.assertEqual(site["jog_positioning_type1_words"][14]["address"], "DT314")
        first = trace_project(n, dict(X0=True), dt_values=table(0x10100000, 20000))["items"][1]
        self.assertEqual((first["command"], first["target_value"]), ("jog_position", 20000))
        self.assertEqual(len(first["sources"]), 12)
        values = [0x10110000, 1000, 5000, 300, 20000, 100, 300, 100000]
        dt = {
            f"DT{300 + 2 * i + j}": signed(v >> (16 * j), 16)
            for i, v in enumerate(values)
            for j in range(2)
        }
        second = trace_project(n, dict(X0=True), dt_values=dt)["items"][1]
        self.assertTrue(second["requires_start_input"])
        self.assertEqual(
            (second["target_hz"], second["target2_hz"], second["changeover_ms"]), (5000, 20000, 100)
        )
        self.assertEqual((second["deceleration_ms"], second["target_value"]), (300, 100000))
        self.assertEqual(len(second["sources"]), 16)
        del dt["DT315"]
        self.assertRaisesRegex(ValueError, "DT315", trace_project, n, dict(X0=True), dt_values=dt)
        end = native(rung("F171", "DT12303"))
        self.assertRaisesRegex(
            ValueError,
            "16 个 DT",
            trace_project,
            end,
            dict(X0=True),
            dt_values={"DT12303": 0, "DT12304": 0x1011},
        )

    def test_table_written_earlier_in_scan(self):
        n = native(rung("F1", "H10000000", "DT300"), rung())
        words = table()
        del words["DT300"], words["DT301"]
        event = trace_project(n, dict(X0=True), dt_values=words)["items"][-1]
        self.assertEqual((event["control_code"], event["mode"]), ("16#10000000", "forward"))

    def test_resume_calculation_only_and_jog(self):
        for code, events in [(0x10000100, {}), (0x10000010, {"jog_stop": 1})]:
            c = Controller()
            c.call(None, "load", spec=lab(rung()), bit_values={"X0": True}, dt_values=table(code))
            rise = c.call(None, "step", state_sha256=c.token)
            self.assertEqual(rise["position_events"], {"jog" if events else "calculate": 1})
            snap = c.call(None, "readback")
            restored = Controller()
            restored.call(None, "load", spec=snap["spec"], **snap["image"])
            release = restored.call(None, "run", state_sha256=restored.token, scans=[{"X0": False}])
            self.assertEqual(release["position_events"], events)
            self.assertEqual(release["position_state"]["pulse_jogs"], [])

    def test_unsupported_inputs_do_not_invent_a_request(self):
        n = native(rung())
        off = trace_project(n, dict(X0=False))
        self.assertEqual(off["position_events"], {})
        for words in [{}, table(0x10010010), table(0x010), table(0x10001000), table(0x10000004)]:
            self.assertRaises(ValueError, trace_project, n, dict(X0=True), dt_values=words)
        for state in [dict(mode="linear"), dict(words={"PM0.0.0": 1}), dict(pulse_jogs=["1/1/1"])]:
            self.assertRaises(
                ValueError, trace_project, n, dict(X0=True), dt_values=table(), position_state=state
            )
        for code in [0x10100010, 0x10100004, 0x10101000, 0x10001000]:
            self.assertRaises(
                ValueError, trace_project, native(rung("F171")), dict(X0=True), dt_values=table(code, 1)
            )
