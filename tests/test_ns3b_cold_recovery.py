"""Synthetic NS3-B cold index publication and restore regression."""
import base64
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects
from noosphere_lite.vault import MemoryVault


def open_fixture(root):
    vault = MemoryVault(root / "primary", root / "mirror", root / "key",
                        allow_same_device=True)
    return vault, ColdIndex(vault, DirectoryObjects(root / "objects"))


class ColdPublicationTests(unittest.TestCase):
    def test_interruption_restore_and_retry(self):
        with tempfile.TemporaryDirectory(prefix="ns3b-cold-") as directory:
            home = Path(directory)
            original = home / "original"
            original.mkdir(mode=0o700)
            vault, cold = open_fixture(original)
            vault.initialize()
            a = vault.add("first", "same body", ["project:p"])["id"]
            b = vault.add("second", "same body", ["project:p"])["id"]
            vault.link(a, b, "causes")
            first = cold.store("p", "title", "same body", source="first")
            second = cold.store("p", "title", "same body", source="second")
            self.assertNotEqual(first["id"], second["id"])
            self.assertEqual(first["object_id"], second["object_id"])
            # This is an external synthetic identity mapping, not implemented migration.
            physical_for = {a: first["id"], b: second["id"]}
            original_index = cold.path.read_bytes()
            baseline = {first["id"], second["id"]}
            saved = home / "backup"
            shutil.copytree(original, saved)

            # _save follows authenticated object readback in the existing store.
            with patch.object(cold, "_save", side_effect=OSError("fixture: stop before index publish")):
                with self.assertRaisesRegex(OSError, "stop before index publish"):
                    cold.store("p", "incomplete", "new body", source="pending")
            vault, cold = open_fixture(original)
            self.assertEqual(cold.path.read_bytes(), original_index)
            self.assertEqual({row["id"] for row in cold.search("p")["records"]}, baseline)
            self.assertEqual(len(list(cold.backend.root.iterdir())), 2)

            restore = home / "restored"
            shutil.copytree(saved, restore)
            restored_vault, restored_cold = open_fixture(restore)
            self.assertEqual(len(list(restored_cold.backend.root.iterdir())), 1)
            for record_id, source in ((a, "first"), (b, "second")):
                row = restored_cold.fetch("p", physical_for[record_id])
                self.assertEqual(row["source"], source)
                self.assertEqual(base64.b64decode(row["data_base64"]), b"same body")
                record = restored_vault.read(record_id)
                self.assertEqual((record["id"], record["body"]), (record_id, "same body"))
            links = restored_vault.neighbors(a)["links"]
            self.assertEqual([(e["from"], e["to"], e["relation"]) for e in links],
                             [(a, b, "causes")])
            accepted = cold.store("p", "incomplete", "new body", source="pending")
            self.assertEqual({row["id"] for row in cold.search("p")["records"]},
                             baseline | {accepted["id"]})
            self.assertEqual(len(list(cold.backend.root.iterdir())), 2)


if __name__ == "__main__":
    unittest.main()
