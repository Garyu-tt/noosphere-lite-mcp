"""Opt-in acceptance on the exact R08 + R09 merge tree (synthetic vault)."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from noosphere_lite.department_r08 import plan_department, propose_department
from noosphere_lite.journal_review_r09 import JournalReviewedStore
from noosphere_lite.provenance_r08 import DerivedRef, Publication, ReviewedAbstraction, SourceRef
from noosphere_lite.review_binding_r08 import scoped_approval_digest
from noosphere_lite.router_v3 import retrieve
from noosphere_lite.vault import MemoryVault, VaultError


class DepartmentJournalAcceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ns3b-department-scope-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.paths = home / "p", home / "m", home / "key" / "secret"
        self.v = self.reopen()
        self.v.initialize()
        self.tags = ["project:fixture", "department:lab"]

    def reopen(self):
        return MemoryVault(*self.paths, allow_same_device=True, journal_epoch=2)

    def put(self, value, key=None, tags=None):
        return self.v.add("weather", value, self.tags if tags is None else tags,
                          kind="observation", fact_key=key)["id"]

    def store(self):
        def policy_at(state, principal):
            class Policy:
                def access_stamp(self, node):
                    return "test-policy" if principal == "lab-reader" and "hidden" not in node["tags"] else None

                def allows_publication(self, department):
                    return principal == "lab-reader" and department == "lab"
            return Policy()
        return JournalReviewedStore(self.reopen(), policy_at)

    def snapshot(self):
        return self.store().snapshot("lab-reader")

    def reviewed_scope(self):
        a = self.put("rain", "conditions.weather")
        b = self.put("east", "conditions.wind")
        scope = self.snapshot().department_inputs("fixture", "lab")
        proposal = propose_department(scope.records, "fixture", "lab", scope.refs,
                                      (a, b), "draft", scope_complete=scope.scope_complete)
        refs = tuple(SourceRef(**item) for item in proposal["sources"])
        reviewed = ReviewedAbstraction(DerivedRef("result", refs), "lab", proposal["text"])
        options = dict(project="fixture", scope_version=proposal["review_scope_version"])
        approved = scoped_approval_digest("review", "lab-reader", reviewed, **options)
        return reviewed, approved, options

    def test_scoped_publish_rechecks_visible_department_before_writing(self):
        reviewed, approved, options = self.reviewed_scope()
        self.put("sun", "conditions.weather")
        before = self.reopen()._snapshot()
        self.assertIs(self.store().publish_scoped("review", "lab-reader", reviewed,
                                                  approved, **options), Publication.CONFLICT)
        after = self.reopen()._snapshot()
        self.assertEqual(after.seq, before.seq)
        self.assertFalse(after.publication_receipts)
        self.assertNotIn("result", after.nodes)

    def test_unrelated_records_do_not_invalidate_and_receipt_replays(self):
        reviewed, approved, options = self.reviewed_scope()
        self.put("sun", "conditions.weather", self.tags + ["hidden"])
        self.put("sun", "conditions.weather", ["project:fixture", "department:other"])
        self.assertIs(self.store().publish_scoped("review", "lab-reader", reviewed,
                                                  approved, **options), Publication.PUBLISHED)
        self.put("snow", "conditions.weather")
        before = self.reopen()._snapshot()
        self.assertIs(self.store().publish_scoped("review", "lab-reader", reviewed,
                                                  approved, **options), Publication.PUBLISHED)
        self.assertIs(self.store().scoped_receipt_status("review", "lab-reader", reviewed,
                                                         **options), Publication.PUBLISHED)
        self.assertIsNone(self.store().receipt_status("review", "lab-reader", reviewed))
        self.assertEqual(self.reopen()._snapshot().seq, before.seq)

    def test_wrong_project_does_not_authorize_publication(self):
        reviewed, approved, options = self.reviewed_scope()
        before = self.reopen()._snapshot().seq
        self.assertIs(self.store().publish_scoped("review", "lab-reader", reviewed, approved,
                                                  **dict(options, project="other")), Publication.CONCEALED)
        self.assertEqual(self.reopen()._snapshot().seq, before)

    def test_conflicting_peer_is_outside_first_page_on_same_pinned_revision(self):
        a = self.put("rain", "conditions.weather")
        b = self.put("sun", "conditions.weather")
        other = self.put("east", "conditions.wind")
        hidden = self.put("fog", tags=self.tags + ["hidden"])
        snap = self.snapshot()
        scope = snap.department_inputs("fixture", "lab")
        ranked = retrieve(scope.records, (), "fixture", "weather", query="weather",
                          now=datetime(2026, 12, 17, tzinfo=timezone.utc))
        ids = [row["id"] for row in ranked["records"]]
        self.assertEqual(set(ids), {a, b, other})
        pages = [[i] for i in ids]
        weather_pages = [page for page in pages if page[0] in {a, b}]
        first_page, peer_page = weather_pages
        self.assertNotEqual(first_page, peer_page)
        self.assertNotIn(hidden, scope.refs)
        self.assertTrue(scope.scope_complete)
        first = [row for row in scope.records if row["id"] in first_page]
        one_page = plan_department(first, "fixture", "lab", scope.refs)
        self.assertEqual(one_page["candidates"], [])
        self.assertFalse(one_page["conflict_coverage_complete"])

        self.v.revise(b, "rain")
        self.assertNotEqual(snap.revision, self.snapshot().revision)
        old_scope = snap.department_inputs("fixture", "lab")
        self.assertEqual(old_scope, scope)
        plan = plan_department(old_scope.records, "fixture", "lab", old_scope.refs,
                               scope_complete=old_scope.scope_complete)
        self.assertEqual(plan["candidates"][0]["kind"], "possible_conflict")
        with self.assertRaisesRegex(ValueError, "unresolved disagreement"):
            propose_department(old_scope.records, "fixture", "lab", old_scope.refs,
                               first_page + [other], "draft", scope_complete=old_scope.scope_complete)

    def test_budget_and_unclassified_are_distinct(self):
        self.put("rain", "conditions.weather")
        self.put("east", "conditions.wind")
        old = self.put("old record")
        snap = self.snapshot()
        bounded = snap.department_inputs("fixture", "lab", limit=1)
        self.assertFalse(bounded.scope_complete)
        self.assertEqual(len(bounded.records), 1)
        all_inputs = snap.department_inputs("fixture", "lab")
        self.assertTrue(all_inputs.scope_complete)
        self.assertIn(old, all_inputs.refs)
        plan = plan_department(all_inputs.records, "fixture", "lab", all_inputs.refs,
                               scope_complete=all_inputs.scope_complete)
        self.assertTrue(plan["input_complete"])
        self.assertFalse(plan["conflict_coverage_complete"])
        self.assertEqual(plan["unclassified_records"], 1)

    def test_body_budget_is_utf8_and_only_counts_authorized_in_scope(self):
        for body, fact in (("é", "conditions.weather"), ("雪", "conditions.wind")):
            self.put(body, fact)
        self.put("far longer", "hidden.claim", self.tags + ["hidden"])
        self.put("also longer", "elsewhere.claim", ["project:fixture", "department:other"])
        snap = self.snapshot()
        exact = snap.department_inputs("fixture", "lab", max_body_bytes=5)
        self.assertTrue(exact.scope_complete)
        self.assertEqual(len(exact.records), 2)
        tight = snap.department_inputs("fixture", "lab", max_body_bytes=4)
        self.assertFalse(tight.scope_complete)
        self.assertEqual(len(tight.records), 1)
        plan = plan_department(tight.records, "fixture", "lab", tight.refs,
                               scope_complete=tight.scope_complete)
        self.assertFalse(plan["conflict_coverage_complete"])

    def test_fact_key_persists_across_reopen_and_revision(self):
        record = self.put("calm", "weather.wind")
        unclassified = self.put("no inferred key")
        self.v.revise(record, "still calm")
        self.assertEqual(self.reopen().read(record)["fact_key"], "weather.wind")
        self.assertNotIn("fact_key", self.reopen().read(unclassified))
        for bad in ("", " trailing ", "x"*129, "break\nline"):
            with self.assertRaisesRegex(VaultError, "invalid fact_key"):
                self.put("bad label", bad)
        self.assertEqual(self.reopen()._snapshot().seq, 3)


if __name__ == "__main__":
    unittest.main()
