"""Offline recovery gate on entirely synthetic encrypted copies."""
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest

from benchmarks.ns3b.placement_backup_preflight import inspect_frozen_placement_backup
from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects
from noosphere_lite.cold_placement_r09 import LocalColdPlacement
from noosphere_lite.vault import MemoryVault, VaultError


def open_placement(home):
    return LocalColdPlacement(ColdIndex(
        MemoryVault(home / "p", home / "m", home / "key" / "secret",
                    allow_same_device=True, journal_epoch=2),
        DirectoryObjects(home / "objects"),
    ))


class PlacementRestoreTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="ns3b-placement-backup-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.original, self.restore = home / "original", home / "restore"
        p = open_placement(self.original)
        p.vault.initialize()
        self.ids = [p.vault.add("Synthetic input", "Rain: 雪", ["project:fixture"],
                                fact_key="weather")["id"] for _ in range(2)]
        one, two = (p.stage("fixture", rid) for rid in self.ids)
        self.assertEqual(one.pointer, two.pointer)
        self.pointer = one.pointer
        self.assertTrue(p.attach(one))
        self.assertTrue(p.attach(two))
        self.original_receipt = inspect_frozen_placement_backup(p)
        copytree(self.original, self.restore)
        self.restored = open_placement(self.restore)

    def test_isolated_copy_restores_both_ids_from_one_object(self):
        self.assertEqual((self.original_receipt.source_count, self.original_receipt.object_count), (2, 1))
        self.assertEqual(inspect_frozen_placement_backup(self.restored, expected=self.original_receipt),
                         self.original_receipt)
        snapshot = self.restored.snapshot()
        for rid in self.ids:
            result = snapshot.body("fixture", rid, allows=lambda _: True)
            self.assertEqual((result.record_id, result.tier, result.body), (rid, "cold", "Rain: 雪"))

    def test_missing_map_is_not_a_valid_restored_copy(self):
        self.restored.path.rename(self.restored.path.with_suffix(".offline"))
        before = (self.restore / "p" / "journal.nlv").read_bytes()
        with self.assertRaisesRegex(VaultError, "missing its map"):
            inspect_frozen_placement_backup(self.restored, expected=self.original_receipt)
        self.assertEqual((self.restore / "p" / "journal.nlv").read_bytes(), before)
        self.assertFalse(self.restored.path.exists())

    def test_missing_object_does_not_pass_because_hot_body_is_retained(self):
        obj = self.restore / "objects" / self.pointer.object_id
        obj.rename(obj.with_suffix(".offline"))
        self.assertEqual(self.restored.vault.read(self.ids[0])["body"], "Rain: 雪")
        with self.assertRaisesRegex(VaultError, "unavailable or damaged"):
            inspect_frozen_placement_backup(self.restored, expected=self.original_receipt)
        self.assertFalse(obj.exists())
        self.assertEqual(inspect_frozen_placement_backup(open_placement(self.original)),
                         self.original_receipt)

    def test_hot_only_restart_does_not_reactivate_old_cold_placement(self):
        # Simulate disabling placement on an isolated recovered copy. Keep the
        # sidecar and cold bytes intact for a later explicit re-enable.
        cold_before = self.restored.snapshot()
        before = {rid: cold_before.body("fixture", rid, allows=lambda _: True)
                  for rid in self.ids}
        obj = self.restore / "objects" / self.pointer.object_id
        sealed_map = self.restored.path.read_bytes()
        sealed_body = obj.read_bytes()
        hot = MemoryVault(self.restore / "p", self.restore / "m",
                          self.restore / "key" / "secret",
                          allow_same_device=True, journal_epoch=2)
        for rid in self.ids:
            self.assertEqual(hot.read(rid)["id"], before[rid].record_id)
            self.assertEqual(hot.read(rid)["body"], before[rid].body)
            hot.revise(rid, "Revised while operating hot-only")

        restarted = open_placement(self.restore)
        cold_after = restarted.snapshot()
        for rid in self.ids:
            source = cold_after.body("fixture", rid, allows=lambda _: True)
            self.assertEqual((source.record_id, source.tier, source.body),
                             (rid, "hot", "Revised while operating hot-only"))
            self.assertNotEqual(source.logical_version, before[rid].logical_version)
        self.assertEqual(restarted.path.read_bytes(), sealed_map)
        self.assertEqual(obj.read_bytes(), sealed_body)
        with self.assertRaisesRegex(VaultError, "does not match the saved"):
            inspect_frozen_placement_backup(restarted, expected=self.original_receipt)
        current = inspect_frozen_placement_backup(restarted)
        self.assertEqual((current.source_count, current.object_count), (0, 0))
        self.assertEqual(inspect_frozen_placement_backup(open_placement(self.original)),
                         self.original_receipt)
