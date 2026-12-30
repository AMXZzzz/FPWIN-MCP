"""Checkpoint transport through the registered MCP tool and two independent processes."""

import builtins
import io
import json
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from mcp.server.fastmcp.exceptions import ToolError

from examples.verify_gr7_process import inputs, sample
from examples.verify_v021 import server
from fpwin_mcp.analysis import hash_json
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace
from tests.test_gr7_extra_ops import rung, table

TOOL = "simulate_gr7_controller"


def scenario():
    spec = sample("FP0R16")
    spec["programs"].append(
        dict(
            name="Timed",
            networks=[
                dict(stages=["X5"], outputs=[dict(timer="T1", mode="TMX", preset="K1")]),
                rung(bit="X7"),
            ],
        )
    )
    args = inputs()
    scans = args["scans"]
    scans[3]["X7"] = False
    return dict(
        spec=spec,
        bit_values=args["bit_values"] | dict(X5=True, X7=True),
        edge_memory=args["edge_memory"],
        dt_values=table(),
    ), scans


async def pause(call, load, scans):
    state = await call(TOOL, action="load", **load)
    state = await call(
        TOOL, action="step", state_sha256=state["state_sha256"], scans=scans[:1], elapsed_ms=[20]
    )
    return await call(
        TOOL,
        action="run",
        state_sha256=state["state_sha256"],
        scans=scans[1:],
        elapsed_ms=[20] * 5,
        stop_when={"R13": True},
    )


def changed(snapshot, path, value):
    # Check the schema and execution as well as accidental corruption.
    forged = deepcopy(snapshot)
    del forged["checkpoint_sha256"]
    here = forged
    for key in path[:-1]:
        here = here[key]
    here[path[-1]] = value
    forged["checkpoint_sha256"] = hash_json(forged)
    return forged


class CheckpointMcpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = folder / "empty"
        self.root.mkdir()
        self.marker = folder / "unrelated.fpx"
        self.marker.write_bytes(b"unrelated test data")

    async def test_checkpoint_cannot_resolve_or_open_files(self):
        workspace = Workspace([self.root], read_only=True)
        service = create_server(workspace)

        async def call(tool, **kwargs):
            _, result = await service.call_tool(tool, kwargs)
            return result

        load, scans = scenario()
        marker = str(self.marker)
        # A valid project may contain a path as a comment. Keep it strictly as text.
        comment = "../" + self.marker.name
        load["spec"]["io_comments"] = {"R50": comment}
        attempts = []

        def guard(original):
            def guarded(path, *args, **kwargs):
                if isinstance(path, (str, bytes, os.PathLike)) and os.fsdecode(path).endswith(
                    self.marker.name
                ):
                    attempts.append(path)
                    raise AssertionError("checkpoint used a filename")
                return original(path, *args, **kwargs)

            return guarded

        for module in (builtins, io, os):
            self.enterContext(patch.object(module, "open", guard(module.open)))
        reads = self.enterContext(patch.object(workspace, "read", side_effect=AssertionError))
        drafts = self.enterContext(patch.object(workspace, "fpx", side_effect=AssertionError))
        paused = await pause(call, load, scans)
        saved = await call(TOOL, action="checkpoint")
        cp = saved["checkpoint"]
        self.assertEqual(cp["spec"]["io_comments"], {"R50": comment})
        token = paused["state_sha256"]
        incomplete = deepcopy(cp["spec"]["programs"][0])
        del incomplete["enabled"]  # Ordinary creation defaults this to True. A checkpoint must be exact.
        for path, value in [
            (["path"], marker),
            (["spec"], marker),
            (["spec"], None),
            (["spec", "path"], marker),
            (["spec", "programs", 0], incomplete),
            (["spec", "programs", 0, "networks", 0, "path"], marker),
            (["origin", "spec"], {"path": marker}),
            (["origin", "programs"], [marker]),
            (["image", "path"], marker),
            (["image", "timer_state", "T1", "elapsed_ms"], 40),
            (["replay", "previous", "path"], marker),
            (["replay", "params", "path"], marker),
            (["replay", "params", "scans", 0, "path"], marker),
            (["replay", "params", "stop_when"], {marker: True}),
            (["replay", "params", "position_inputs"], [{"path": marker}] * 5),
        ]:
            invalid = changed(cp, path, value)
            for action in ("validate", "restore"):
                with self.subTest(path=path, action=action), self.assertRaises(ToolError):
                    await call(TOOL, action=action, state_sha256=token, checkpoint=invalid)
        for args in (
            dict(checkpoint=marker),
            dict(checkpoint=cp, spec={"path": marker}),
            dict(checkpoint=cp, scans=[{}]),
            dict(checkpoint=cp, bit_values={"X0": False}),
        ):
            with self.assertRaises(ToolError):
                await call(TOOL, action="restore", state_sha256=token, **args)
        self.assertEqual(await call(TOOL, action="checkpoint"), saved)
        restored = await call(TOOL, action="restore", state_sha256=token, checkpoint=cp)
        self.assertTrue(restored["validated"])
        self.assertNotEqual(restored["state_sha256"], token)
        with self.assertRaises(ToolError):
            await call(TOOL, action="restore", state_sha256=token, checkpoint=cp)
        self.assertEqual(attempts, [])
        reads.assert_not_called()
        drafts.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_stdio_round_trip_between_sessions(self):
        options = ("fpwin_mcp", "--root", str(self.root), "--read-only")
        load, scans = scenario()
        async with server(*options) as (_, call):
            paused = await pause(call, load, scans)
            self.assertTrue(paused["breakpoint_hit"])
            self.assertEqual(paused["cycles_completed"], 3)
            self.assertEqual(paused["process_state"]["pending"], [12])
            self.assertEqual(paused["timer_state"]["T1"]["elapsed_ms"], 60)
            self.assertEqual(paused["position_state"]["pulse_jogs"], ["2/2/1"])
            saved = await call(TOOL, action="checkpoint")
            serialized = json.dumps(saved["checkpoint"], ensure_ascii=False)
            self.assertEqual(saved["state_sha256"], paused["state_sha256"])
            expected = await call(
                TOOL,
                action="run",
                scans=scans[3:],
                elapsed_ms=[20] * 3,
                state_sha256=paused["state_sha256"],
            )
            expected_image = (await call(TOOL, action="readback"))["image"]
        async with server(*options) as (_, call):
            cp = json.loads(serialized)
            verified = await call(TOOL, action="validate", checkpoint=cp)
            self.assertTrue(verified["validated"])
            self.assertFalse(verified["loaded"])
            self.assertEqual(verified["checkpoint_sha256"], saved["checkpoint_sha256"])
            restored = await call(TOOL, action="restore", checkpoint=cp)
            self.assertTrue(restored["breakpoint_hit"])
            self.assertEqual(restored["elapsed_total_ms"], 60)
            replay = await call(TOOL, action="trace")
            self.assertEqual(replay["start_cycle"], 2)
            self.assertEqual(replay["items"], paused["items"])
            self.assertEqual((await call(TOOL, action="checkpoint"))["checkpoint"], cp)
            result = await call(
                TOOL,
                action="run",
                scans=scans[3:],
                elapsed_ms=[20] * 3,
                state_sha256=restored["state_sha256"],
            )
            self.assertEqual(result["items"], expected["items"])
            self.assertTrue(result["final_bits"]["T1"])
            self.assertEqual(result["position_events"], dict(jog_stop=1))
            self.assertEqual((await call(TOOL, action="readback"))["image"], expected_image)
            reset = await call(TOOL, action="reset", state_sha256=result["state_sha256"])
            self.assertEqual(reset["cycles_completed"], 0)
            self.assertEqual((await call(TOOL, action="readback"))["image"], cp["origin"])
            self.assertFalse(reset["hardware_access"])
        self.assertEqual(list(self.root.iterdir()), [])
