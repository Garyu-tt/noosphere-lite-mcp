import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest

from benchmarks.ns3b.migration_fixture import FixtureError, Node, build, publish, read


class OfflineMigrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ns3b-migration-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.root = self.home / "source-package"
        self.key = self.home / "fixture.key"
        self.key.touch(mode=0o600)
        self.key.write_bytes(secrets.token_bytes(32))
        self.rows = [
            Node("hot:a", "p", "one", "same body", 12),
            Node("hot:b", "p", "two", "same body", 7),
            Node("hot:c", "q", "three", "separate", 4),
        ]
        self.edges = [("hot:a", "hot:b", "causes")]

    def test_restores_original_ids_without_hot_graph_or_live_map(self):
        build(self.root, "g000001", self.key, self.rows, self.edges)
        publish(self.root, "g000001")
        self.assertEqual(len(list((self.root / "g000001" / "objects").iterdir())), 2)
        restored = self.home / "restored"
        shutil.copytree(self.root, restored)
        key_copy = self.home / "restored.key"
        shutil.copy2(self.key, key_copy)
        self.assertFalse(any(restored.rglob("journal.nlv")))
        child = ("import json,sys; from benchmarks.ns3b.migration_fixture import read; "
                 "print(json.dumps(read(*sys.argv[1:])))")
        got = json.loads(subprocess.check_output(
            [sys.executable, "-c", child, str(restored), str(key_copy), "p"], text=True))
        self.assertEqual(got["records"], [
            dict(id="hot:a", source="one", body="same body", version=12),
            dict(id="hot:b", source="two", body="same body", version=7),
        ])
        self.assertEqual(got["edges"], [["hot:a", "hot:b", "causes"]])

    def test_unpublished_generation_is_invisible(self):
        build(self.root, "g000001", self.key, self.rows, self.edges)
        publish(self.root, "g000001")
        old = read(self.root, self.key, "p")
        build(self.root, "g000002", self.key, self.rows, self.edges)
        self.assertEqual(read(self.root, self.key, "p"), old)
        publish(self.root, "g000002")
        got = read(self.root, self.key, "p")
        self.assertEqual(got["generation"], "g000002")
        self.assertEqual(got["records"], old["records"])
        self.assertEqual(got["edges"], old["edges"])
        self.assertTrue((self.root / "g000001" / "manifest.json").is_file())

    def test_refuses_incomplete_generation_and_damaged_object(self):
        build(self.root, "g000001", self.key, self.rows, self.edges)
        publish(self.root, "g000001")
        incomplete = self.root / "g000002"
        incomplete.mkdir(mode=0o700)
        with self.assertRaisesRegex(FixtureError, "manifest"):
            publish(self.root, "g000002")
        self.assertEqual(read(self.root, self.key, "p")["generation"], "g000001")
        target = next((self.root / "g000001" / "objects").iterdir())
        target.write_bytes(b"damaged fixture")
        with self.assertRaisesRegex(FixtureError, "checksum"):
            read(self.root, self.key, "p")


if __name__ == "__main__":
    unittest.main()
