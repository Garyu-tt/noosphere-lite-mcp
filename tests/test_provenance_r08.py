import unittest
from dataclasses import replace

from noosphere_lite.provenance_r08 import (
    DerivedRef, SourceMetadata, SourceRef, Verdict, validate,
)


class Snapshot:
    def __init__(self, *records):
        self.records = {r.ref.record_id: r for r in records}
        self.hidden = set()
        self.reads = []

    def lookup(self, record_id, principal):
        self.reads.append(record_id)
        return None if (record_id, principal) in self.hidden else self.records.get(record_id)


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.a = SourceRef("a", "1", "p1")
        self.b = SourceRef("b", "3", "p2")
        self.snapshot = Snapshot(SourceMetadata(self.a), SourceMetadata(self.b, (self.a,)))
        self.root = DerivedRef("root", (self.b, self.a))

    def check(self, expected, **kwargs):
        self.assertEqual(validate(self.root, self.snapshot, "reviewer", **kwargs), expected)

    def test_same_logical_revision_and_memoized_reads(self):
        self.check(Verdict.CURRENT)
        self.assertEqual(self.snapshot.reads, ["b", "a"])

    def test_transitive_change_and_aba_reject_old_review(self):
        self.snapshot.records["a"] = SourceMetadata(replace(self.a, version="3"))
        self.check(Verdict.STALE)

    def test_unavailable_is_not_stale_and_hidden_takes_precedence(self):
        self.snapshot.records["b"] = replace(self.snapshot.records["b"], payload_available=False)
        self.check(Verdict.UNAVAILABLE)
        self.snapshot.hidden.add(("a", "reviewer"))
        self.check(Verdict.CONCEALED)

    def test_changed_policy_rejects_review_even_when_still_visible(self):
        self.snapshot.records["a"] = SourceMetadata(replace(self.a, policy_version="p2"))
        self.check(Verdict.STALE)

    def test_cycle_and_limits_fail_closed(self):
        self.check(Verdict.CONCEALED, max_sources=1)
        self.check(Verdict.CONCEALED, max_depth=1)
        self.snapshot.records["a"] = SourceMetadata(self.a, (self.b,))
        self.check(Verdict.STALE)

    def test_only_authorized_tombstone_is_stale(self):
        self.snapshot.records["a"] = SourceMetadata(self.a, retired=True)
        self.check(Verdict.STALE)
        del self.snapshot.records["a"]
        self.check(Verdict.CONCEALED)

    def test_shared_descendant_depth_is_order_independent(self):
        c = SourceRef("c", "1", "p1")
        d = SourceRef("d", "1", "p1")
        self.snapshot.records["c"] = SourceMetadata(c, (self.b,))
        self.snapshot.records["d"] = SourceMetadata(d, (c,))
        for refs in ((self.b, d), (d, self.b)):
            self.root = DerivedRef("root", refs)
            self.check(Verdict.CONCEALED, max_depth=3)
            self.check(Verdict.CURRENT, max_depth=4)
        self.check(Verdict.CONCEALED, max_edges=2)

    def test_mixed_conflict_pending_payload_and_hidden(self):
        self.snapshot.records["b"] = replace(self.snapshot.records["b"], payload_available=False)
        self.snapshot.records["a"] = SourceMetadata(replace(self.a, version="2"))
        self.check(Verdict.STALE)
        self.snapshot.hidden.add(("a", "reviewer"))
        self.check(Verdict.CONCEALED)

    def test_trusted_boundary_stages_only_current_review(self):
        from contextlib import contextmanager
        from noosphere_lite.provenance_r08 import Publication, ReviewedAbstraction, publish_reviewed

        snapshot = self.snapshot

        class Store:
            writes = ()
            fail_commit = False

            @contextmanager
            def transaction(self):
                staged = []
                writes = self.writes

                class Tx:
                    lookup = staticmethod(snapshot.lookup)

                    def insert_new(self, reviewed):
                        if any(r.provenance.record_id == reviewed.provenance.record_id for r in writes):
                            return False
                        staged.append(reviewed)
                        return True

                yield Tx()
                if self.fail_commit:
                    raise OSError("simulated commit failure")
                self.writes += tuple(staged)

        store = Store()
        proposal = ReviewedAbstraction(self.root, "test", "Reviewed hypothesis")
        snapshot.records["a"] = SourceMetadata(replace(self.a, version="3"))
        self.assertEqual(publish_reviewed(proposal, store, "reviewer"), Publication.CONFLICT)
        snapshot.records["a"] = SourceMetadata(self.a, payload_available=False)
        self.assertEqual(publish_reviewed(proposal, store, "reviewer"), Publication.UNAVAILABLE)
        snapshot.hidden.add(("a", "reviewer"))
        self.assertEqual(publish_reviewed(proposal, store, "reviewer"), Publication.CONCEALED)
        self.assertEqual(store.writes, ())
        snapshot.hidden.clear()
        snapshot.records["a"] = SourceMetadata(self.a)
        store.fail_commit = True
        with self.assertRaises(OSError):
            publish_reviewed(proposal, store, "reviewer")
        self.assertEqual(store.writes, ())
        store.fail_commit = False
        self.assertEqual(publish_reviewed(proposal, store, "reviewer"), Publication.PUBLISHED)
        self.assertEqual(publish_reviewed(proposal, store, "reviewer"), Publication.CONFLICT)
        self.assertEqual(store.writes, (proposal,))
