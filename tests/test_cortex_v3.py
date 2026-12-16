import copy
import unittest
from datetime import datetime, timezone
from noosphere_lite.cortex_v3 import project_view, VIEWS
from noosphere_lite.curation_v3 import size
from noosphere_lite.vault import VaultError


def node(i, kind="fact", **kw):
    n = dict(id=i, title=i, body="original detail", kind=kind,
             source="fixture", tags=["project:p"])
    n.update(kw)
    return n


class CortexTests(unittest.TestCase):
    def test_same_id_different_perspectives(self):
        rows = [node("failure"), node("power"), node("repair", "skill")]
        links = [("power", "failure", "causes"),
                 ("repair", "failure", "related")]
        causal = project_view(rows, links, "p", "causal", "failure")
        associative = project_view(rows, links, "p", "associative", "failure")
        self.assertEqual({n["id"] for n in causal["records"]}, {"power", "failure"})
        self.assertEqual({n["id"] for n in associative["records"]}, {"repair", "failure"})
        self.assertEqual(causal["links"][0]["from"], "power")
        self.assertEqual(causal["links"][0]["to"], "failure")

    def test_no_causal_inference_from_text(self):
        r = project_view([node("a", body="A causes B")], [], "p", "causal")
        self.assertEqual(r["records"], [])
        self.assertFalse(r["truth_guaranteed"])

    def test_no_body_copy_and_no_mutation(self):
        rows = [node("a")]
        before = copy.deepcopy(rows)
        r = project_view(rows, [], "p", "semantic")
        self.assertEqual(rows, before)
        self.assertNotIn("body", r["records"][0])
        self.assertNotIn("text", r["records"][0])
        self.assertEqual(r["records"][0]["trust"], "unreviewed")

    def test_filtered_endpoints(self):
        rows = [node("a"), node("other", tags=["project:q"]),
                node("stale", status="stale"), node("gone", archived=True),
                node("future", valid_from="2099-01-01T00:00:00+00:00"),
                node("noise", "heartbeat")]
        links = [("a", n["id"], "causes") for n in rows[1:]]
        r = project_view(rows, links, "p", "causal",
                         now=datetime(2026, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(r["records"], [])
        self.assertEqual(r["links"], [])

    def test_budget_and_no_dangling_edges(self):
        rows = [node(str(i), title="long " * 30) for i in range(20)]
        links = [("0", str(i), "related") for i in range(1, 20)]
        r = project_view(rows, links, "p", "associative", max_bytes=500)
        self.assertLessEqual(size(r), 500)
        ids = {n["id"] for n in r["records"]}
        self.assertTrue(all(e["from"] in ids and e["to"] in ids for e in r["links"]))
        self.assertGreater(r["omitted_records"], 0)

    def test_order_deterministic_and_allow_filter(self):
        rows = [node("a"), node("b"), node("c")]
        links = [("a", "b", "causes"), ("a", "c", "causes")]
        kwargs = dict(allow=lambda i: i != "c")
        a = project_view(rows, links, "p", "causal", **kwargs)
        b = project_view(reversed(rows), reversed(links), "p", "causal", **kwargs)
        self.assertEqual(a, b)
        self.assertNotIn("c", [n["id"] for n in a["records"]])
        self.assertEqual(len(a["links"]), 1)

    def test_every_view_and_invalid_input(self):
        self.assertEqual(len(VIEWS), 16)
        for view in VIEWS:
            self.assertEqual(project_view([], [], "p", view)["view"], view)
        with self.assertRaises(VaultError):
            project_view([], [], "p", "bad")
        with self.assertRaises(VaultError):
            project_view([], [], "p", "semantic", limit=True)

    def test_scan_budget(self):
        with self.assertRaises(VaultError):
            project_view((node(str(i)) for i in range(10001)), [], "p", "semantic")
        with self.assertRaises(VaultError):
            project_view([], (("x", "y", "related") for _ in range(50001)),
                         "p", "associative")


if __name__ == "__main__":
    unittest.main()
