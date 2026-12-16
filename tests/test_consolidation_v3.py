import copy
import unittest

from noosphere_lite.consolidation_v3 import plan_consolidation, propose_abstraction


def record(i, **overrides):
    return dict(id=i, title="Claim", body="Same observation", kind="fact",
                tags=["project:p"], source="source:" + i, **overrides)


class ConsolidationTests(unittest.TestCase):
    def test_exact_dedup_preserves_provenance_and_is_read_only(self):
        rows = [record("b"), record("a")]
        before = copy.deepcopy(rows)
        plan = plan_consolidation(rows, "p")
        self.assertEqual(plan, plan_consolidation(reversed(rows), "p"))
        self.assertEqual(rows, before)
        candidate = plan["candidates"][0]
        self.assertEqual(candidate["kind"], "exact_duplicate")
        self.assertEqual([x["id"] for x in candidate["sources"]], ["a", "b"])
        self.assertEqual([x["source"] for x in candidate["sources"]], ["source:a", "source:b"])
        self.assertTrue(candidate["requires_review"])
        self.assertFalse(candidate["mutates_vault"])

    def test_conflict_precedes_and_suppresses_duplicate(self):
        a, b, c = [record(i, fact_key="claim") for i in "abc"]
        c["body"] = "Contradictory observation"
        plan = plan_consolidation([a, b, c], "p")
        self.assertEqual([x["kind"] for x in plan["candidates"]], ["possible_conflict"])

    def test_scope_time_and_stale_are_not_merged(self):
        a, b, c, d, e = [record(i) for i in "abcde"]
        b["tags"] = ["project:q"]
        c["status"] = "stale"
        d["valid_from"] = "2026-01-01"
        e["kind"] = "evidence_fact"
        self.assertEqual(plan_consolidation([a, b, c, d, e], "p")["candidates"], [])

    def test_protected_and_revised_fingerprints(self):
        a, b = record("a"), record("b")
        a["kind"] = b["kind"] = "decision"
        plan = plan_consolidation([a, b], "p")
        self.assertTrue(plan["candidates"][0]["protected"])
        a["source"] = "new"
        self.assertNotEqual(plan, plan_consolidation([a, b], "p"))

    def test_abstraction_is_proposal_and_requires_sources(self):
        rows = [record("a"), record("b")]
        p = propose_abstraction(rows, "p", ["b", "a"], "A generalization")
        self.assertEqual(p["trust"], "unreviewed")
        self.assertFalse(p["mutates_vault"])
        self.assertEqual(len(p["sources"]), 2)
        with self.assertRaises(ValueError):
            propose_abstraction(rows, "p", ["a", "missing"], "Invalid")
        with self.assertRaises(ValueError):
            propose_abstraction(rows, "p", ["a", "a"], "Invalid")

    def test_group_and_input_budget(self):
        rows = [record(str(i)) for i in range(65)]
        p = plan_consolidation(rows, "p")
        self.assertFalse(p["complete"])
        self.assertEqual(p["omitted_groups"], 1)
        self.assertEqual(p["candidates"], [])
        with self.assertRaises(ValueError):
            plan_consolidation((record(str(i)) for i in range(10001)), "p")

    def test_duplicate_id_rejected(self):
        with self.assertRaises(ValueError):
            plan_consolidation([record("a"), record("a")], "p")


if __name__ == "__main__":
    unittest.main()
