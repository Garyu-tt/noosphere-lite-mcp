import copy
import unittest
from unittest.mock import patch

from noosphere_lite.department_r08 import plan_department, propose_department, review_scope_version
from noosphere_lite.provenance_r08 import SourceRef


def record(i, body, department="eng", **fields):
    return dict(id=i, title=f"Title {i}", body=body, kind="note",
                tags=["project:test", f"department:{department}"], **fields)


class DepartmentTests(unittest.TestCase):
    def setUp(self):
        self.items = [
            record("a", "cold generation restored", fact_key="recovery", valid_to="2026-12-01T00:00:00Z"),
            record("b", "cold generation not restored", fact_key="recovery", valid_to="2026-12-01T00:00:00Z"),
            record("c", "unrelated", fact_key="background"),
            record("d", "checked after remediation", fact_key="recovery", valid_from="2026-12-01T02:00:00+02:00"),
            record("e", "outside department", "ops", fact_key="recovery"),
        ]
        self.refs = {item["id"]: SourceRef(item["id"], "1", "p1") for item in self.items}

    def test_preserves_both_claims_across_titles_and_keeps_input_unchanged(self):
        initial = copy.deepcopy(self.items)
        p = plan_department(self.items, "test", "eng", self.refs)
        self.assertEqual([s["record_id"] for s in p["candidates"][0]["sources"]], ["a", "b"])
        self.assertEqual(len(p["candidates"]), 1)
        self.assertEqual(plan_department(reversed(self.items), "test", "eng", self.refs), p)
        self.assertEqual(self.items, initial)

    def test_abstraction_rejects_cherry_picking_disputed_claim(self):
        with self.assertRaisesRegex(ValueError, "unresolved disagreement"):
            propose_department(self.items, "test", "eng", self.refs, ["a", "c"], "hypothesis", scope_complete=True)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            propose_department(self.items, "test", "eng", self.refs, ["c", "e"], "hypothesis", scope_complete=True)

    def test_unreviewed_proposal_binds_logical_and_policy_versions(self):
        p = propose_department(self.items, "test", "eng", self.refs, ["d", "c"], "hypothesis", scope_complete=True)
        self.assertEqual(p["trust"], "unreviewed")
        self.assertFalse(p["mutates_vault"])
        self.assertEqual(p["sources"][0], dict(record_id="c", version="1", policy_version="p1"))
        self.refs["c"] = SourceRef("c", "1", "p2")
        next_p = propose_department(self.items, "test", "eng", self.refs, ["d", "c"], "hypothesis", scope_complete=True)
        self.assertNotEqual(p["candidate_id"], next_p["candidate_id"])

    def test_unavailable_version_fails_closed(self):
        del self.refs["b"]
        with self.assertRaisesRegex(ValueError, "missing versioned"):
            plan_department(self.items, "test", "eng", self.refs)


    def test_partial_scope_cannot_assert_no_disputes_or_propose(self):
        page = [self.items[0], self.items[2]]
        plan = plan_department(page, "test", "eng", self.refs)
        self.assertEqual(plan["candidates"], [])
        self.assertFalse(plan["complete"])
        with self.assertRaisesRegex(ValueError, "complete authorized"):
            propose_department(page, "test", "eng", self.refs, ["a", "c"], "hypothesis")

    def test_exact_duplicates_are_review_only_and_disputes_are_prioritized(self):
        dupe = dict(self.items[2], id="c2")
        self.refs["c2"] = SourceRef("c2", "1", "p1")
        items = self.items + [dupe]
        plan = plan_department(items, "test", "eng", self.refs, scope_complete=True)
        self.assertTrue(plan["complete"])
        self.assertEqual([x["kind"] for x in plan["candidates"]], ["possible_conflict", "exact_duplicate"])
        self.assertTrue(plan["candidates"][1]["requires_review"])
        limited = plan_department(items, "test", "eng", self.refs, limit=1, scope_complete=True)
        self.assertFalse(limited["complete"])
        self.assertTrue(limited["input_complete"])
        self.assertEqual(limited["omitted_groups"], 1)

    def test_overlapping_nonidentical_windows_and_half_open_boundary(self):
        self.items[1]["valid_to"] = "2026-12-02T00:00:00Z"
        plan = plan_department(self.items, "test", "eng", self.refs, scope_complete=True)
        self.assertEqual([s["record_id"] for s in plan["candidates"][0]["sources"]], ["a", "b", "d"])
        with self.assertRaisesRegex(ValueError, "unresolved"):
            propose_department(self.items, "test", "eng", self.refs,
                               ["c", "d"], "incomplete hypothesis", scope_complete=True)

    def test_legacy_scope_is_readable_but_cannot_prove_conflict_coverage(self):
        for key in (None, " ", 123):
            with self.subTest(key=key):
                items = self.items + [record("legacy", "maybe contradictory", fact_key=key)]
                refs = dict(self.refs, legacy=SourceRef("legacy", "1", "p1"))
                plan = plan_department(items, "test", "eng", refs, scope_complete=True)
                self.assertTrue(plan["input_complete"])
                self.assertFalse(plan["conflict_coverage_complete"])
                self.assertFalse(plan["complete"])
                self.assertEqual(plan["unclassified_records"], 1)
                self.assertEqual(plan["candidates"][0]["kind"], "possible_conflict")
                with self.assertRaisesRegex(ValueError, "unclassified"):
                    propose_department(items, "test", "eng", refs, ["c", "d"],
                                       "hypothesis", scope_complete=True)

    def test_unclassified_outside_scope_does_not_change_coverage(self):
        items = self.items + [record("other", "outside", "ops")]
        plan = plan_department(items, "test", "eng", self.refs, scope_complete=True)
        self.assertTrue(plan["conflict_coverage_complete"])
        self.assertEqual(plan["unclassified_records"], 0)

    def test_review_scope_version_ignores_order_and_other_departments(self):
        candidate = propose_department(self.items, "test", "eng", self.refs,
                                       ["c", "d"], "hypothesis", scope_complete=True)
        scope = candidate["review_scope_version"]
        self.assertEqual(scope, review_scope_version(reversed(self.items[:-1]),
                         "test", "eng", self.refs, scope_complete=True))
        with self.assertRaisesRegex(ValueError, "complete authorized"):
            review_scope_version(self.items, "test", "eng", self.refs)

    def test_new_visible_conflict_changes_scope_without_changing_sources(self):
        candidate = propose_department(self.items, "test", "eng", self.refs,
                                       ["c", "d"], "hypothesis", scope_complete=True)
        newer = self.items + [record("late", "different outcome", fact_key="recovery",
                                       valid_from="2026-12-01T00:00:00Z")]
        refs = dict(self.refs, late=SourceRef("late", "1", "p1"))
        self.assertNotEqual(candidate["review_scope_version"], review_scope_version(
                            newer, "test", "eng", refs, scope_complete=True))
        with self.assertRaisesRegex(ValueError, "unresolved"):
            propose_department(newer, "test", "eng", refs, ["c", "d"],
                               "hypothesis", scope_complete=True)

    def test_nonselected_source_and_policy_versions_bind_scope(self):
        def proposal(refs):
            return propose_department(self.items, "test", "eng", refs,
                                      ["c", "d"], "hypothesis", scope_complete=True)
        before = proposal(self.refs)
        for updated in (SourceRef("b", "2", "p1"), SourceRef("b", "1", "p2")):
            with self.subTest(updated=updated):
                after = proposal(dict(self.refs, b=updated))
                self.assertEqual(before["sources"], after["sources"])
                self.assertNotEqual(before["review_scope_version"], after["review_scope_version"])
                self.assertNotEqual(before["candidate_id"], after["candidate_id"])

    def test_reviewed_projections_do_not_enter_raw_department_evidence(self):
        before = plan_department(self.items, "test", "eng", self.refs, scope_complete=True)
        proposal = propose_department(self.items, "test", "eng", self.refs,
                                      ["c", "d"], "hypothesis", scope_complete=True)
        outputs = [
            dict(record("projection", "apparently contradicts d", fact_key="recovery"), kind="derived"),
            dict(record("older-output", "no classification"), kind="derived"),
        ]
        items = self.items + outputs
        self.assertEqual(before, plan_department(items, "test", "eng", self.refs, scope_complete=True))
        self.assertEqual(proposal, propose_department(items, "test", "eng", self.refs,
                         ["c", "d"], "hypothesis", scope_complete=True))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            propose_department(items, "test", "eng", self.refs, ["c", "projection"],
                               "hypothesis", scope_complete=True)

    def test_direct_input_byte_budget_only_counts_eligible_utf8_bodies(self):
        items = [record("a", "é", fact_key="a"), record("b", "雪", fact_key="b"),
                 record("other", "outside budget", "ops"),
                 dict(record("derived", "outside budget"), kind="derived")]
        with patch("noosphere_lite.department_r08.MAX_DEPARTMENT_BODY_BYTES", 5):
            self.assertTrue(plan_department(items, "test", "eng", self.refs,
                                            scope_complete=True)["complete"])
        with patch("noosphere_lite.department_r08.MAX_DEPARTMENT_BODY_BYTES", 4):
            for op in (plan_department, review_scope_version):
                with self.assertRaisesRegex(ValueError, "body budget"):
                    op(items, "test", "eng", self.refs, scope_complete=True)
            with self.assertRaisesRegex(ValueError, "body budget"):
                propose_department(items, "test", "eng", self.refs, ["a", "b"],
                                   "hypothesis", scope_complete=True)

    def test_partial_cold_read_keeps_findings_but_cannot_bind_review(self):
        prior = review_scope_version(self.items, "test", "eng", self.refs, scope_complete=True)
        readable = [row for row in self.items if row["id"] != "c"]
        plan = plan_department(readable, "test", "eng", self.refs, scope_complete=False)
        self.assertFalse(plan["conflict_coverage_complete"])
        self.assertEqual(plan["candidates"][0]["kind"], "possible_conflict")
        with self.assertRaisesRegex(ValueError, "complete authorized"):
            review_scope_version(readable, "test", "eng", self.refs, scope_complete=False)
        restored = [dict(row, physical_tier="cold") if row["id"] == "c" else row
                    for row in self.items]
        self.assertEqual(prior, review_scope_version(restored, "test", "eng", self.refs,
                                                    scope_complete=True))

    def test_sweep_matches_pairwise_oracle(self):
        import random
        rng = random.Random(1024)
        for _ in range(80):
            samples = [(i, s, rng.randint(s + 1, 24), rng.choice("abc"))
                       for i, s in enumerate(rng.randint(0, 23) for _ in range(25))]
            def instant(hour):
                return f"2026-12-{hour + 1:02d}T00:00:00Z"
            items = [record(str(i), body, fact_key="one",
                            valid_from=instant(s), valid_to=instant(e))
                     for i, s, e, body in samples]
            refs = {row["id"]: SourceRef(row["id"], "1", "p1") for row in items}
            plan = plan_department(items, "test", "eng", refs, scope_complete=True)
            actual = {ref["record_id"] for group in plan["candidates"] for ref in group["sources"]}
            expected = {str(i) for i, s, e, b in samples
                        if any(s < end and start < e and body != b
                               for _, start, end, body in samples)}
            self.assertEqual(actual, expected)
