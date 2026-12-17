"""Synthetic cross-lane acceptance; run on a local R08 + R09 preview."""
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest

from benchmarks.ns3b.placement_backup_preflight import inspect_frozen_placement_backup
from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects
from noosphere_lite.cold_placement_r09 import LocalColdPlacement
from noosphere_lite.department_r08 import plan_department, propose_department
from noosphere_lite.journal_review_r09 import JournalReviewedStore
from noosphere_lite.vault import MemoryVault, VaultError


class FixturePolicy:
    def access_stamp(self, node):
        return "test-policy" if "project:fixture" in node["tags"] else None


class DreamerRestoreAcceptance(unittest.TestCase):
    def test_restored_copy_preserves_disputes_and_candidate_binding(self):
        def open_placement(root):
            vault = MemoryVault(root / "p", root / "m", root / "key" / "secret",
                                allow_same_device=True, journal_epoch=2)
            return LocalColdPlacement(ColdIndex(vault, DirectoryObjects(root / "objects")))

        def read_scope(placement, cold=True):
            adapter = JournalReviewedStore(
                placement.vault, lambda *_: FixturePolicy(),
                placement=placement if cold else None)
            return adapter.snapshot("fixture-reader").department_inputs("fixture", "lab")

        def plan(scope):
            return plan_department(scope.records, "fixture", "lab", scope.refs,
                                   scope_complete=scope.scope_complete)

        def propose(scope):
            return propose_department(scope.records, "fixture", "lab", scope.refs,
                                      selected, "Synthetic draft",
                                      scope_complete=scope.scope_complete)

        with TemporaryDirectory(prefix="ns3a-dreamer-restore-") as tmp:
            original, restored = Path(tmp) / "original", Path(tmp) / "restored"
            placement = open_placement(original)
            placement.vault.initialize()

            def put(text, key):
                return placement.vault.add("Synthetic fact", text,
                                          ["project:fixture", "department:lab"],
                                          fact_key=key)["id"]

            disputed = {put("rain", "weather"), put("sun", "weather")}
            selected = [put("north", "wind"), put("snow: 雪", "ground")]
            hot = read_scope(placement, cold=False)
            original_plan, original_proposal = plan(hot), propose(hot)
            self.assertEqual({s["record_id"] for s in original_plan["candidates"][0]["sources"]},
                             disputed)
            tickets = [placement.stage("fixture", rid) for rid in disputed | set(selected)]
            for ticket in tickets:
                self.assertTrue(placement.attach(ticket))
            expected = inspect_frozen_placement_backup(placement)
            copytree(original, restored)
            copy = open_placement(restored)
            self.assertEqual(inspect_frozen_placement_backup(copy, expected=expected), expected)
            recovered = read_scope(copy)
            self.assertEqual(recovered.refs, hot.refs)
            self.assertEqual(plan(recovered), original_plan)
            self.assertEqual(propose(recovered), original_proposal)

            missing = next(t for t in tickets if t.record_id == selected[-1])
            object_path = restored / "objects" / missing.pointer.object_id
            object_path.rename(object_path.with_suffix(".offline"))
            with self.assertRaises(VaultError):
                inspect_frozen_placement_backup(copy, expected=expected)
            partial = read_scope(copy)
            self.assertFalse(partial.scope_complete)
            self.assertEqual(plan(partial)["candidates"], original_plan["candidates"])
            with self.assertRaisesRegex(ValueError, "complete authorized"):
                propose(partial)
            self.assertEqual(propose(read_scope(placement)), original_proposal)


if __name__ == "__main__":
    unittest.main()
