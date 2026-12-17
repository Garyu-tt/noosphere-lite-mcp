"""R09 payload storage checks on disposable real directory objects."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects
from noosphere_lite.vault import MemoryVault, VaultError


class ColdPayloadStagingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="ns3b-cold-staging-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.paths = home / "p", home / "m", home / "key" / "secret"
        self.objects = home / "objects"
        self.vault = self.reopen()
        self.vault.initialize()
        self.cold = self.adapter(self.vault)

    def reopen(self):
        return MemoryVault(*self.paths, allow_same_device=True, journal_epoch=2)

    def adapter(self, vault):
        return ColdIndex(vault, DirectoryObjects(self.objects))

    def test_stage_and_reopen_round_trip_without_publishing(self):
        source = self.vault.add("Synthetic input", "Rain: 雪", fact_key="weather")
        before = self.vault._snapshot()
        pointer = self.cold.stage_body("fixture", "Rain: 雪")
        self.assertEqual(self.cold.stage_body("fixture", "Rain: 雪"), pointer)
        fresh = self.reopen()
        self.assertEqual(self.adapter(fresh).restore_staged_body("fixture", pointer), "Rain: 雪")
        self.assertEqual(pointer.size, len("Rain: 雪".encode("utf-8")))
        self.assertEqual(fresh._snapshot(), before)
        self.assertEqual(fresh.read(source["id"])["body"], "Rain: 雪")
        self.assertFalse(self.cold.path.exists())
        self.assertEqual(self.cold.search("fixture")["records"], [])

    def test_scope_and_empty_body_round_trip(self):
        first = self.cold.stage_body("fixture", "")
        second = self.cold.stage_body("other", "")
        self.assertNotEqual(first.object_id, second.object_id)
        self.assertEqual(self.cold.restore_staged_body("fixture", first), "")
        with self.assertRaisesRegex(VaultError, "invalid cold body reference"):
            self.cold.restore_staged_body("other", first)

    def test_failed_storage_does_not_publish_or_change_source(self):
        source = self.vault.add("Synthetic input", "rain")
        before = self.vault._snapshot()

        class NoRetainedObjects:
            def put(self, key, raw):
                pass

            def get(self, key, max_bytes):
                raise OSError("test object store unavailable")

        offline = ColdIndex(self.vault, NoRetainedObjects())
        with self.assertRaisesRegex(VaultError, "unavailable or damaged"):
            offline.stage_body("fixture", "rain")
        self.assertFalse(offline.path.exists())
        self.assertEqual(self.vault._snapshot(), before)
        self.assertEqual(self.vault.read(source["id"])["body"], "rain")


if __name__ == "__main__":
    unittest.main()
