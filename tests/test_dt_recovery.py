"""Purely local DT recovery preflight. All snapshots use synthetic values."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from examples.verify_v021 import server
from fpwin_mcp import dt_recovery as recovery
from fpwin_mcp import dt_snapshot as dt
from fpwin_mcp import mewtocol as wire


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.monitor = self.target()
        self.cpu = dict(model_code="20", capacity_code="32", version_code="15")
        self.identity = ("test-port", "test-adapter")
        # Generating local fixture files must be sufficient, even for serial metadata.
        for owner, name in (
            (wire, "_direct_adapter"),
            (wire, "_serial_connection"),
            (wire.Monitor, "_exchange"),
            (wire.Monitor, "preview"),
            (wire.Monitor, "apply"),
            (dt, "session"),
            (dt, "restore_plan"),
        ):
            self.enterContext(patch.object(owner, name, side_effect=AssertionError(name)))

    def target(self, **kwargs):
        settings = dict(cpu=True, read_dt=(100, 199), write_dt=(102, 118), backup_dir=self.root)
        return wire.Monitor(wire.Target(**(settings | kwargs)))

    def usb(self, **kwargs):
        return self.target(
            **(dict(serial_port="COM99", station="EE", usb_write=True, write_dt=(100, 107)) | kwargs)
        )

    def image(self, values, *, start=100, monitor=None, cpu=None, identity=None):
        mon = monitor or self.monitor
        if mon.target.serial_port and not identity:
            identity = self.identity
        return dt._save(mon.target, cpu or self.cpu, start, values, "snapshot", identity)["backup_id"]

    def edited(self, key, origin=None, drop_binding=False, **updates):
        doc = json.loads((self.root / f"dt-{key}.json").read_bytes())
        doc.update(updates)
        if origin:
            doc["origin"].update(origin)
        if drop_binding:
            for k in ("usb_binding", "binding_source"):
                doc["origin"].pop(k, None)
        content = json.dumps(doc).encode()
        digest = dt._hash(content)
        (self.root / f"dt-{digest}.json").write_bytes(content)
        return digest

    def test_group_boundaries_and_group_paging(self):
        saved = self.image([0] * 25)
        observed = self.image([1] * 20 + [0] + [2] * 4)
        r = recovery.inspect(self.monitor, saved, observed, 0, 2)
        self.assertEqual(r["count"], 25)
        self.assertEqual(r["differences"], 24)
        self.assertEqual(r["in_write_range_words"], 17)
        self.assertEqual(r["outside_write_range_words"], 7)
        self.assertEqual(r["preview_candidate_words"], 17)
        self.assertEqual(r["total_groups"], 6)
        self.assertEqual(r["next_offset"], 2)
        rows = r["items"]
        for off in (2, 4):
            page = recovery.inspect(self.monitor, saved, observed, off, 2)
            self.assertEqual(page["total_groups"], 6)
            rows.extend(page["items"])
        self.assertIsNone(page["next_offset"])
        self.assertEqual(
            [(v["start"], v["count"]) for v in rows],
            [(100, 2), (102, 8), (110, 8), (118, 1), (119, 1), (121, 4)],
        )
        self.assertEqual(rows[0]["blocked_reasons"], ["outside_write_range"])
        self.assertFalse(rows[0]["preview_candidate"])
        self.assertTrue(rows[2]["preview_candidate"])
        self.assertEqual(rows[-1]["saved"], [0] * 4)
        self.assertEqual(rows[-1]["observed"], [2] * 4)
        self.assertEqual(recovery.inspect(self.monitor, saved, observed, 6)["items"], [])

    def test_last_page_of_full_size_sparse_image(self):
        monitor = self.target(read_dt=(0, dt.LIMIT - 1), write_dt=(1023, 30721))
        a = self.image([0] * dt.LIMIT, start=0, monitor=monitor)
        b = self.image([0 if i % 2 else 65535 for i in range(dt.LIMIT)], start=0, monitor=monitor)
        report = recovery.inspect(monitor, a, b, offset=16380, limit=128)
        self.assertEqual(report["total_groups"], 16383)
        self.assertEqual(report["in_write_range_words"], 14849)
        self.assertEqual([r["start"] for r in report["items"]], [32760, 32762, 32764])
        self.assertIsNone(report["next_offset"])

    def test_identical_and_no_write_range(self):
        m = self.target(write_dt=None)
        a, b = self.image([0, 65535]), self.image([0, 65535])
        result = recovery.inspect(m, a, b)
        self.assertTrue(result["match"])
        self.assertEqual(result["items"], [])
        self.assertIsNone(result["next_offset"])
        delta = recovery.inspect(m, a, self.image([100, 1]))
        self.assertEqual(delta["preview_candidate_words"], 0)
        self.assertEqual(delta["blocked_reasons"], ["write_disabled"])
        self.assertEqual(delta["items"][0]["blocked_reasons"], ["write_disabled"])

    def test_usb_same_metadata_no_device_access_or_token(self):
        monitor = self.usb()
        a = self.image([1, 3, 7], monitor=monitor)
        b = self.image([1, 42, 0], monitor=monitor)
        expected = {p: p.read_bytes() for p in self.root.iterdir()}
        pending = object()
        monitor.pending = pending
        r = recovery.inspect(monitor, a, b)
        self.assertEqual(r["origin"]["usb_binding_status"], "matched_records")
        self.assertEqual(r["preview_candidate_words"], 2)
        self.assertEqual(r["items"][0]["saved"], [3, 7])
        self.assertTrue(r["read_only"])
        self.assertFalse(r["hardware_access"])
        self.assertFalse(r["hardware_verified"])
        self.assertIs(pending, monitor.pending)
        self.assertEqual(expected, {p: p.read_bytes() for p in self.root.iterdir()})
        text = json.dumps(r)
        for name in ("plan_id", "rollback_id", "test-adapter", "test-port"):
            self.assertNotIn(name, text)

    def test_legacy_snapshots_cannot_prove_identity(self):
        monitor = self.usb()
        a = self.image([0], monitor=monitor)
        b = self.image([1], monitor=monitor)
        old_a, old_b = (self.edited(k, drop_binding=True) for k in (a, b))
        for baseline, observed in ((old_a, old_b), (old_a, b), (a, old_b)):
            r = recovery.inspect(monitor, baseline, observed)
            self.assertEqual(r["origin"]["usb_binding_status"], "unbound")
            self.assertEqual(r["preview_candidate_words"], 0)
            self.assertEqual(r["in_write_range_words"], 1)
            self.assertEqual(r["items"][0]["blocked_reasons"], ["missing_usb_binding"])
            self.assertFalse(r["items"][0]["preview_candidate"])
        sim = self.edited(self.image([100]), drop_binding=True)
        self.assertEqual(
            recovery.inspect(self.monitor, sim, self.image([3]))["blocked_reasons"], ["legacy_origin"]
        )

    def test_unsupported_cpu_is_offline_only(self):
        monitor = self.usb()
        cpu = self.cpu | dict(capacity_code="16")
        pair = [
            self.image([value], monitor=monitor, cpu=cpu, identity=("port", None)) for value in (0, 1)
        ]
        report = recovery.inspect(monitor, *pair)
        self.assertEqual(report["origin"]["observed_binding_source"], "port_only")
        self.assertEqual(report["preview_candidate_words"], 0)
        self.assertEqual(report["blocked_reasons"], ["unsupported_usb_cpu"])

    def test_wrong_snapshot_identity_or_corrupt_metadata(self):
        monitor = self.usb()
        a = self.image([1], monitor=monitor)
        for origin in (
            dict(model="10"),
            dict(capacity="08"),
            dict(firmware="16"),
            dict(model=20),
            dict(port="COM98"),
            dict(station=1),
            dict(mode="simulation"),
            dict(usb_binding="not-a-digest"),
            dict(binding_source="adapter_only"),
            dict(binding_source="unknown"),
            dict(usb_binding=None),
        ):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                recovery.inspect(monitor, a, self.edited(a, origin=origin))
        other = self.image([1], monitor=monitor, identity=("test-port", "different-adapter"))
        with self.assertRaisesRegex(ValueError, "USB"):
            recovery.inspect(monitor, a, other)
        sim = self.image([0])
        with self.assertRaises(ValueError):
            recovery.inspect(self.monitor, sim, self.edited(sim, origin=dict(station=True)))

    def test_range_hash_word_and_page_validation(self):
        key = self.image([1, 2])
        candidates = [
            self.image([1, 2], start=101),
            self.image([1]),
            self.edited(key, start=99),
            self.edited(key, start=False),
            self.edited(key, words=[1, True]),
            self.edited(key, words=[2, 65536]),
            "../outside",
            "0" * 64,
        ]
        for other in candidates:
            with self.subTest(other=other), self.assertRaises(ValueError):
                recovery.inspect(self.monitor, key, other)
        with self.assertRaises(ValueError):
            recovery.inspect(self.target(write_dt=None, read_sd=(101, 103)), key, key)
        for off, limit in ((True, 1), (0, False), (-1, 32), (0, 0), (0, 129)):
            with self.assertRaises(ValueError):
                recovery.inspect(self.monitor, key, key, off, limit)
        (self.root / f"dt-{key}.json").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "摘要"):
            recovery.inspect(self.monitor, key, key)

    async def test_tool_disabled_without_directory_and_local_only_for_usb(self):
        plain = wire.create_server(wire.Target(read_dt=(100, 199)))
        self.assertNotIn("inspect_mewtocol_recovery", {tool.name for tool in await plain.list_tools()})
        app = wire.create_server(self.usb().target)
        annotations = {tool.name: tool.annotations for tool in await app.list_tools()}
        tool = annotations["inspect_mewtocol_recovery"]
        self.assertTrue(tool.readOnlyHint)
        self.assertFalse(tool.openWorldHint)
        self.assertFalse(tool.destructiveHint)

    async def test_stdio_simulation_only(self):
        a, b = self.image([1, 2, 3, 4]), self.image([1, 4, 3, 6])
        async with server(
            "fpwin_mcp.mewtocol",
            "--simulate",
            "--cpu",
            "--read-dt",
            "100:199",
            "--backup-dir",
            str(self.root),
        ) as (_, call):
            r = await call("inspect_mewtocol_recovery", backup_id=a, observed_id=b, limit=1)
            self.assertEqual(r["differences"], 2)
            self.assertEqual(r["items"][0]["start"], 101)
            self.assertEqual(r["next_offset"], 1)
            self.assertFalse(r["hardware_access"])
            self.assertNotIn("plan_id", r)
