"""Opt-in acceptance on the exact R08 + R09 merge tree (synthetic vault)."""
from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects
from noosphere_lite.cold_placement_r09 import LocalColdPlacement
from noosphere_lite.department_r08 import plan_department, propose_department, review_scope_version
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

    def store(self, placement=None):
        def policy_at(state, principal):
            revoked = any(node.get("title") == "Fixture revocation" for node in state.nodes.values())

            class Policy:
                def access_stamp(self, node):
                    project = {"lab-reader": "fixture", "other-reader": "other"}.get(principal)
                    if project is None or "hidden" in node["tags"]:
                        return None
                    if node.get("review_project") is not None:
                        return "test-policy" if node["review_project"] == project else None
                    return "test-policy" if "project:" + project in node["tags"] else None

                def allows_publication(self, department):
                    return principal == "lab-reader" and department == "lab"

                def allows_scoped_read(self, project, department):
                    return not revoked and department == "lab" and (
                        (principal, project) in (("lab-reader", "fixture"), ("other-reader", "other"))
                    )

                def allows_scoped_publication(self, project, department):
                    return self.allows_scoped_read(project, department) and principal == "lab-reader"
            return Policy()
        vault = self.reopen() if placement is None else placement.vault
        return JournalReviewedStore(vault, policy_at, placement=placement)

    def snapshot(self, principal="lab-reader"):
        return self.store().snapshot(principal)

    def reviewed_scope(self, project="fixture", principal="lab-reader"):
        tags = ["project:" + project, "department:lab"]
        a = self.put("rain", "conditions.weather", tags)
        b = self.put("east", "conditions.wind", tags)
        scope = self.snapshot(principal).department_inputs(project, "lab")
        proposal = propose_department(scope.records, project, "lab", scope.refs,
                                      (a, b), "draft", scope_complete=scope.scope_complete)
        refs = tuple(SourceRef(**item) for item in proposal["sources"])
        reviewed = ReviewedAbstraction(DerivedRef("result", refs), "lab", proposal["text"])
        options = dict(project=project, scope_version=proposal["review_scope_version"])
        approved = scoped_approval_digest("review", principal, reviewed, **options)
        return reviewed, approved, options

    def test_local_cold_reads_keep_logical_scope_and_preserve_known_conflicts(self):
        a = self.put("rain", "conditions.weather")
        b = self.put("sun", "conditions.weather")
        c = self.put("east", "conditions.wind")
        hidden_id = self.put("west", "conditions.wind", self.tags + ["hidden"])
        hot = self.snapshot()
        hot_rows = hot.department_inputs("fixture", "lab")
        v0 = review_scope_version(hot_rows.records, "fixture", "lab", hot_rows.refs,
                                  scope_complete=hot_rows.scope_complete)
        objects = self.paths[0].parent / "objects"
        index = ColdIndex(self.v, DirectoryObjects(objects))
        placement = LocalColdPlacement(index)
        c_ticket = placement.stage("fixture", c)
        hidden_ticket = placement.stage("fixture", hidden_id)
        self.assertTrue(placement.attach(c_ticket))
        self.assertTrue(placement.attach(hidden_ticket))
        with patch.object(index.backend, "get", wraps=index.backend.get) as read:
            cold = self.store(placement).snapshot("lab-reader")
            rows = cold.department_inputs("fixture", "lab")
            self.assertEqual(read.call_count, 1)
        self.assertEqual(cold.revision, hot.revision)
        self.assertEqual(rows.refs, hot_rows.refs)
        self.assertEqual(review_scope_version(rows.records, "fixture", "lab", rows.refs,
                                              scope_complete=rows.scope_complete), v0)
        self.assertNotIn(hidden_id, rows.refs)

        body = objects / c_ticket.pointer.object_id
        body.rename(body.with_suffix(".offline"))
        with patch.object(index.backend, "get", wraps=index.backend.get) as read:
            partial = self.store(placement).snapshot("lab-reader")
            c_meta = partial.lookup(c, "lab-reader")
            partial_rows = partial.department_inputs("fixture", "lab")
            self.assertEqual(read.call_count, 1)
        self.assertEqual(c_meta.ref, hot_rows.refs[c])
        self.assertFalse(c_meta.payload_available)
        self.assertFalse(partial_rows.scope_complete)
        self.assertEqual({r["id"] for r in partial_rows.records}, {a, b})
        plan = plan_department(partial_rows.records, "fixture", "lab", partial_rows.refs,
                               scope_complete=partial_rows.scope_complete)
        self.assertEqual(plan["candidates"][0]["kind"], "possible_conflict")
        self.assertFalse(plan["conflict_coverage_complete"])
        with self.assertRaisesRegex(ValueError, "complete authorized"):
            review_scope_version(partial_rows.records, "fixture", "lab", partial_rows.refs,
                                 scope_complete=partial_rows.scope_complete)

    def test_cold_placement_adapter_cannot_publish_through_retained_hot_source(self):
        reviewed, approved, options = self.reviewed_scope()
        objects = self.paths[0].parent / "objects"
        index = ColdIndex(self.v, DirectoryObjects(objects))
        placement = LocalColdPlacement(index)
        ticket = placement.stage("fixture", reviewed.provenance.sources[0].record_id)
        self.assertTrue(placement.attach(ticket))
        before = self.reopen()._snapshot().seq
        self.assertIs(self.store(placement).publish_scoped("review", "lab-reader", reviewed,
                                                             approved, **options),
                      Publication.UNAVAILABLE)
        self.assertEqual(self.reopen()._snapshot().seq, before)
        self.assertFalse(self.reopen()._snapshot().publication_receipts)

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

    def test_result_persists_project_but_is_not_an_input_fact(self):
        reviewed, approved, options = self.reviewed_scope()
        self.assertIs(self.store().publish_scoped("review", "lab-reader", reviewed,
                                                  approved, **options), Publication.PUBLISHED)
        state = self.reopen()._snapshot()
        self.assertEqual(state.nodes["result"]["review_project"], "fixture")
        self.assertEqual(state.nodes["result"]["review_department"], "lab")
        read = self.snapshot().read_scoped_result
        self.assertEqual(read("fixture", "lab", "result"),
                         {"id": "result", "project": "fixture", "department": "lab", "body": "draft"})
        self.assertIsNone(read("other", "lab", "result"))
        self.assertIsNone(self.snapshot("other-reader").read_scoped_result("fixture", "lab", "result"))
        self.assertNotIn("result", self.snapshot().department_inputs("fixture", "lab").refs)
        self.v.revise(reviewed.provenance.sources[0].record_id, "snow")
        self.assertIsNone(self.snapshot().read_scoped_result("fixture", "lab", "result"))

    def test_scoped_receipt_survives_mirror_error_but_not_scope_revocation(self):
        reviewed, approved, options = self.reviewed_scope()
        normal_open = os.open

        def mirror_fault(path, flags, *args, **kwargs):
            if flags & os.O_APPEND and Path(path) == self.paths[1] / "journal.nlv":
                raise OSError("test mirror unavailable")
            return normal_open(path, flags, *args, **kwargs)

        with patch("noosphere_lite.vault.os.open", side_effect=mirror_fault):
            with self.assertRaisesRegex(OSError, "test mirror unavailable"):
                self.store().publish_scoped("review", "lab-reader", reviewed, approved, **options)
        self.assertIs(self.store().publish_scoped("review", "lab-reader", reviewed,
                                                  approved, **options), Publication.PUBLISHED)
        state = self.reopen()._snapshot()
        self.assertEqual((state.seq, len(state.publication_receipts)), (3, 1))
        self.assertEqual(state.nodes["result"]["review_project"], "fixture")
        self.v.add("Fixture revocation", "deny scoped access")
        self.assertIsNone(self.snapshot().read_scoped_result("fixture", "lab", "result"))
        self.assertIsNone(self.store().scoped_receipt_status("review", "lab-reader",
                                                            reviewed, **options))
        self.assertIs(self.store().publish_scoped("review", "lab-reader", reviewed,
                                                  approved, **options), Publication.CONCEALED)
        after = self.reopen()._snapshot()
        self.assertEqual((after.seq, len(after.publication_receipts)), (4, 1))

    def test_scoped_read_permission_does_not_authorize_write_in_same_named_department(self):
        reviewed, approved, options = self.reviewed_scope("other", "other-reader")
        before = self.reopen()._snapshot().seq
        self.assertIs(self.store().publish_scoped("review", "other-reader", reviewed, approved,
                                                  **options), Publication.CONCEALED)
        after = self.reopen()._snapshot()
        self.assertEqual(after.seq, before)
        self.assertFalse(after.publication_receipts)
        self.assertNotIn("result", after.nodes)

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
