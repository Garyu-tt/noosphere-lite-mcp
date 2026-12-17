"""Test the placement registry with real local encrypted objects and journal."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects
from noosphere_lite.cold_placement_r09 import LocalColdPlacement
from noosphere_lite.vault import MemoryVault


class ColdPlacementTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="ns3b-cold-placement-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.paths = home / "p", home / "m", home / "key" / "secret"
        self.objects = home / "objects"
        self.vault = self.reopen()
        self.vault.initialize()
        self.project = "fixture"
        self.source = self.vault.add("Synthetic input", "Rain: 雪", ["project:fixture"],
                                     fact_key="weather")["id"]
        self.placement = self.map_for(self.vault)

    def reopen(self):
        return MemoryVault(*self.paths, allow_same_device=True, journal_epoch=2)

    def map_for(self, vault):
        return LocalColdPlacement(ColdIndex(vault, DirectoryObjects(self.objects)))

    def test_pinned_placement_round_trip_does_not_change_logical_revision(self):
        old = self.placement.snapshot()
        source_before = old.body(self.project, self.source, allows=lambda _: True)
        ticket = self.placement.stage(self.project, self.source)
        self.assertTrue(self.placement.attach(ticket))
        self.assertTrue(self.placement.attach(ticket))
        reopened = self.map_for(self.reopen()).snapshot()
        source_after = reopened.body(self.project, self.source, allows=lambda _: True)
        self.assertEqual(source_before.tier, "hot")
        self.assertEqual(source_after.tier, "cold")
        self.assertEqual((source_after.record_id, source_after.logical_version, source_after.body),
                         (source_before.record_id, source_before.logical_version, source_before.body))
        self.assertEqual(old.revision, reopened.revision)
        self.assertEqual(old.body(self.project, self.source, allows=lambda _: True).tier, "hot")
        self.assertEqual(self.reopen().read(self.source)["body"], source_before.body)
        self.assertIsNone(reopened.body(self.project, self.source, allows=lambda _: False))

    def test_revised_source_does_not_adopt_stale_ticket_or_old_location(self):
        ticket = self.placement.stage(self.project, self.source)
        self.vault.revise(self.source, "new")
        self.assertFalse(self.placement.attach(ticket))
        self.assertFalse(self.placement.path.exists())
        current = self.placement.stage(self.project, self.source)
        self.assertTrue(self.placement.attach(current))
        self.vault.revise(self.source, "newer")
        result = self.placement.snapshot().body(self.project, self.source, allows=lambda _: True)
        self.assertEqual((result.tier, result.body), ("hot", "newer"))
        self.assertNotEqual(result.logical_version, current.logical_version)

    def test_only_allowed_unavailable_object_returns_metadata_without_body(self):
        ticket = self.placement.stage(self.project, self.source)
        self.assertTrue(self.placement.attach(ticket))
        stored = self.objects / ticket.pointer.object_id
        stored.rename(stored.with_suffix(".offline"))
        snapshot = self.placement.snapshot()
        self.assertIsNone(snapshot.body(self.project, self.source, allows=lambda _: False))
        result = snapshot.body(self.project, self.source, allows=lambda _: True)
        self.assertEqual((result.record_id, result.logical_version, result.tier),
                         (self.source, ticket.logical_version, "cold"))
        self.assertIsNone(result.body)
        self.assertEqual(self.reopen().read(self.source)["body"], "Rain: 雪")
