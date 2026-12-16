import copy
import unittest

from noosphere_lite.department_r08 import plan_department, propose_department
from noosphere_lite.provenance_r08 import SourceRef


def record(i, body, department="eng", **fields):
    return dict(id=i, title=f"Title {i}", body=body, kind="note",
                tags=["project:test", f"department:{department}"], **fields)


class DepartmentTests(unittest.TestCase):
    def setUp(self):
        self.items = [
            record("a", "cold generation restored", fact_key="recovery"),
            record("b", "cold generation not restored", fact_key="recovery"),
            record("c", "unrelated"),
            record("d", "checked after remediation", fact_key="recovery", valid_from="2026-12-01"),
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
