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
        return MemoryVault(*self.paths, allow_same_device=True)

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
