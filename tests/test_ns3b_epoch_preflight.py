from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from benchmarks.ns3b.journal_epoch_preflight import inspect_frozen_legacy_pair
from noosphere_lite.vault import MemoryVault, VaultError


class FrozenLegacyBackupTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="ns3b-epoch-preflight-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.vault = MemoryVault(root / "p", root / "m", root / "keys" / "secret",
                                 allow_same_device=True)
        self.vault.initialize()
        self.primary = self.vault.primary / "journal.nlv"
        self.mirror = self.vault.mirror / "journal.nlv"

    def test_receipt_authenticates_the_frozen_copy_without_lock_or_writes(self):
        self.vault.add("Synthetic input", "staging data")
        state = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.primary, self.mirror)]
        receipt = inspect_frozen_legacy_pair(self.vault)
        self.assertEqual((receipt.epoch, receipt.events), (1, 1))
        self.assertEqual(receipt.ciphertext_sha256, sha256(state[0][0]).hexdigest())
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns)
                          for p in (self.primary, self.mirror)], state)

    def test_missing_copy_does_not_get_reconstructed(self):
        scratch = self.mirror.with_suffix(".frozen-away")
        self.mirror.rename(scratch)
        with self.assertRaisesRegex(VaultError, "requires both"):
            inspect_frozen_legacy_pair(self.vault)
        self.assertFalse(self.mirror.exists())
        self.assertTrue(scratch.exists())
        self.assertFalse((self.vault.primary / ".lock").exists())

    def test_incomplete_backup_pair_is_rejected_without_repair(self):
        old = self.mirror.read_bytes()
        self.vault.add("Synthetic input", "staging data")
        self.mirror.write_bytes(old)
        new = self.primary.read_bytes()
        with self.assertRaisesRegex(VaultError, "copies differ"):
            inspect_frozen_legacy_pair(self.vault)
        self.assertEqual(self.mirror.read_bytes(), old)
        self.assertEqual(self.primary.read_bytes(), new)

    def test_epoch_two_is_not_accepted_as_legacy(self):
        root = self.vault.primary.parent
        vault = MemoryVault(root / "p2", root / "m2", self.vault.key_file,
                            allow_same_device=True, journal_epoch=2)
        vault.initialize()
        with self.assertRaisesRegex(VaultError, "legacy journal reader"):
            inspect_frozen_legacy_pair(vault)
