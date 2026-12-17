"""Opt-in integration tests. Run on a local merge tree with the R08 approval binding."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from noosphere_lite.journal_review_r09 import JournalReviewedStore
from noosphere_lite.provenance_r08 import DerivedRef, Publication, ReviewedAbstraction
from noosphere_lite.review_binding_r08 import approval_digest
from noosphere_lite.vault import MemoryVault


class JournalReviewAcceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="r10-journal-review-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.paths = home / "p", home / "m", home / "keys" / "secret"
        self.vault = self.reopen()
        self.vault.initialize()
        self.source = self.vault.add("Source", "alpha")["id"]
        self.grant = self.vault.add("Fixture policy", self.source + " output")["id"]
        self.store = self.adapter(self.vault)
        ref = self.store.snapshot("reviewer").lookup(self.source, "reviewer").ref
        self.reviewed = ReviewedAbstraction(DerivedRef("output", (ref,)), "lab", "synthetic result")

    def reopen(self):
        return MemoryVault(*self.paths, allow_same_device=True, journal_epoch=2)

    def adapter(self, vault):
        grant = self.grant

        def policy_at(state, principal):
            allowed = frozenset(state.nodes[grant]["body"].split())
            revision = state.node_versions[grant]

            class FixturePolicy:
                def access_stamp(self, node):
                    return revision if principal == "reviewer" and node["id"] in allowed else None

                def allows_publication(self, department):
                    return principal == "reviewer" and department == "lab"

            return FixturePolicy()

        return JournalReviewedStore(vault, policy_at)

    def publish(self, store=None, request="request", reviewed=None, digest=None):
        store, reviewed = store or self.store, reviewed or self.reviewed
        if digest is None:
            digest = approval_digest(request, "reviewer", reviewed)
        return store.publish(request, "reviewer", reviewed, digest)

    def test_lost_reply_replay_and_revocation(self):
        target = self.paths[1] / "journal.nlv"
        normal_open = os.open

        def open_fault(path, flags, *args, **kwargs):
            if flags & os.O_APPEND and Path(path) == target:
                raise OSError("synthetic mirror refusal")
            return normal_open(path, flags, *args, **kwargs)

        with patch("noosphere_lite.vault.os.open", open_fault):
            with self.assertRaisesRegex(OSError, "synthetic mirror refusal"):
                self.publish()
        fresh = self.adapter(self.reopen())
        self.assertEqual(self.publish(fresh), Publication.PUBLISHED)
        self.assertEqual(fresh.receipt_status("request", "reviewer", self.reviewed), Publication.PUBLISHED)
        self.assertIsNone(fresh.receipt_status("request", "other", self.reviewed))
        self.assertEqual(self.publish(fresh, request="other-request"), Publication.CONFLICT)
        state = self.reopen()._snapshot()
        self.assertEqual((state.seq, len(state.publication_receipts)), (3, 1))
        self.assertNotIn("receipt", self.reopen().read("output"))

        self.vault.revise(self.grant, "output")
        self.assertIsNone(fresh.receipt_status("request", "reviewer", self.reviewed))
        self.assertIsNone(fresh.receipt_status("absent", "reviewer", self.reviewed))
        self.assertEqual(self.publish(fresh), Publication.CONCEALED)
        state = self.reopen()._snapshot()
        self.assertEqual((state.seq, len(state.publication_receipts)), (4, 1))

    def test_snapshot_stays_pinned_and_content_aba_invalidates_approval(self):
        old = self.store.snapshot("reviewer")
        self.vault.revise(self.source, "beta")
        self.vault.revise(self.source, "alpha")
        new = self.store.snapshot("reviewer")
        self.assertNotEqual(old.revision, new.revision)
        self.assertEqual(old.lookup(self.source, "reviewer").ref, self.reviewed.provenance.sources[0])
        self.assertNotEqual(new.lookup(self.source, "reviewer").ref.version,
                            self.reviewed.provenance.sources[0].version)
        self.assertEqual(self.publish(), Publication.CONFLICT)
        self.assertEqual(self.reopen()._snapshot().publication_receipts, {})

    def test_modified_review_digest_cannot_write(self):
        digest = approval_digest("request", "reviewer", self.reviewed)
        self.assertEqual(self.publish(reviewed=replace(self.reviewed, text="different"), digest=digest),
                         Publication.CONCEALED)
        self.assertEqual(self.reopen()._snapshot().seq, 2)


if __name__ == "__main__":
    unittest.main()
