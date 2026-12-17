"""Test a single encrypted frame holding a publication and its private receipt."""
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from noosphere_lite.vault import MemoryVault, VaultError


class PublicationFrameTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ns3b-publication-frame-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.paths = home / "primary", home / "mirror", home / "keys" / "secret"
        self.vault = self.reopen()
        self.vault.initialize()
        self.event = {"op": "reviewed_publication",
                      "node": {"id": "result", "title": "Synthetic approved result",
                               "body": "sample", "tags": []},
                      "receipt": {"request_id": "request", "record_id": "result",
                                  "principal": "sample", "approval_digest": "0" * 64}}

    def reopen(self):
        return MemoryVault(*self.paths, allow_same_device=True, journal_epoch=2)

    def test_legacy_and_mixed_epoch_open_refuse_without_repair(self):
        primary, mirror, key = self.paths
        original = (primary / "journal.nlv").read_bytes()
        with self.assertRaisesRegex(VaultError, "unexpected journal epoch"):
            MemoryVault(primary, mirror, key, allow_same_device=True)._snapshot()
        self.assertEqual((primary / "journal.nlv").read_bytes(), original)
        legacy = MemoryVault(primary.parent / "legacy-p", primary.parent / "legacy-m", key,
                             allow_same_device=True)
        legacy.initialize()
        old = (legacy.mirror / "journal.nlv").read_bytes()
        with self.assertRaisesRegex(VaultError, "requires journal epoch 2"):
            legacy._decide_publication(lambda _: (self.event, None))
        self.assertEqual(legacy._snapshot().seq, 0)
        # Only a synthetic path contains the deliberately mixed header.
        (mirror / "journal.nlv").write_bytes(old)
        with self.assertRaisesRegex(VaultError, "mixed or unexpected"):
            self.reopen()._snapshot()
        self.assertEqual((mirror / "journal.nlv").read_bytes(), old)
        self.assertEqual((primary / "journal.nlv").read_bytes(), original)

    def test_matching_mirror_replays_one_authenticated_copy(self):
        self.vault._decide_publication(lambda _: (self.event, None))
        fresh = self.reopen()
        with patch.object(fresh, "_decode", wraps=fresh._decode) as decode:
            with patch("noosphere_lite.vault._atomic_write") as write:
                state = fresh._snapshot()
        self.assertEqual(state.seq, 1)
        self.assertEqual(state.publication_receipts["request"], self.event["receipt"])
        self.assertEqual(decode.call_count, 1)
        write.assert_not_called()

    def test_one_frame_keeps_receipt_out_of_public_node(self):
        self.assertEqual(self.vault._decide_publication(lambda _: (self.event, "accepted")),
                         "accepted")
        fresh = self.reopen()
        state = fresh._snapshot()
        self.assertEqual(state.seq, 1)
        self.assertEqual(state.publication_receipts, {"request": self.event["receipt"]})
        self.assertEqual(fresh.read("result"), self.event["node"])
        self.assertNotIn("receipt", fresh.read("result"))
        self.assertEqual(fresh._decide_publication(lambda s: (None, s.seq)), 1)
        self.assertEqual(fresh._snapshot().seq, 1)

    def test_conflicting_frame_cannot_add_either_part(self):
        self.vault._decide_publication(lambda _: (self.event, None))
        bad = deepcopy(self.event)
        bad["node"]["id"] = bad["receipt"]["record_id"] = "new-result"
        with self.assertRaises(VaultError):
            self.vault._decide_publication(lambda _: (bad, None))
        self.assertNotIn("new-result", self.reopen()._snapshot().nodes)
        self.assertEqual(self.reopen()._snapshot().seq, 1)

    def test_ambiguous_mirror_error_recovers_both_parts_without_second_write(self):
        target = self.paths[1] / "journal.nlv"
        normal_open = os.open

        def open_fault(path, flags, *args, **kwargs):
            if flags & os.O_APPEND and Path(path) == target:
                raise OSError("synthetic mirror open failure")
            return normal_open(path, flags, *args, **kwargs)

        with patch("noosphere_lite.vault.os.open", open_fault):
            with self.assertRaisesRegex(OSError, "synthetic mirror open failure"):
                self.vault._decide_publication(lambda _: (self.event, None))

        def reread(state):
            self.assertIn("result", state.nodes)
            self.assertEqual(state.publication_receipts["request"], self.event["receipt"])
            return None, "recovered"

        fresh = self.reopen()
        self.assertEqual(fresh._decide_publication(reread), "recovered")
        state = fresh._snapshot()
        self.assertEqual(state.seq, 1)
        self.assertEqual(len(state.nodes), 1)
        self.assertEqual(len(state.publication_receipts), 1)


if __name__ == "__main__":
    unittest.main()
