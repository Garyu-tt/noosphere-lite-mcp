import unittest
from noosphere_lite.router_v3 import route, retrieve
from noosphere_lite.curation_v3 import size
from noosphere_lite.vault import VaultError


def node(i, kind="fact", **kw):
    n = dict(id=i, title=i, body="power failure", kind=kind,
             tags=["project:p"], source="fixture")
    n.update(kw)
    return n


class RouterTests(unittest.TestCase):
    def test_russian_and_english_cues(self):
        self.assertEqual(route("Почему отказал сервер?")[0]["view"], "causal")
        self.assertEqual(route("How to restore?")[0]["view"], "procedural")
        self.assertEqual(route("power")[0]["reason"], "fallback")
        self.assertEqual(route("somewhere")[0]["view"], "semantic")

    def test_explicit_override(self):
        self.assertEqual(route("why", ["temporal"])[0]["reason"], "explicit")
        for views in ([], ["causal", "causal"], ["unknown"]):
            with self.assertRaises(VaultError):
                route("why", views)
        with self.assertRaises(VaultError):
            route("why", max_views=True)

    def test_multi_view_dedup_and_direction(self):
        rows = [node("a"), node("b"), node("c", "skill")]
        links = [("a", "b", "causes"), ("c", "b", "requires")]
        r = retrieve(rows, links, "p", "why and how", query="power",
                     views=["causal", "procedural", "semantic"])
        ids = [n["id"] for n in r["records"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), {"a", "b", "c"})
        b = next(n for n in r["records"] if n["id"] == "b")
        self.assertEqual(set(b["views"]), {"causal", "procedural", "semantic"})
        self.assertIn(("a", "b", "causes"),
                      [(e["from"], e["to"], e["relation"]) for e in r["links"]])
        self.assertFalse(r["truth_guaranteed"])

    def test_global_budget(self):
        rows = [node(str(i), title="power " * 30) for i in range(40)]
        links = [("0", str(i), "causes") for i in range(1, 40)]
        r = retrieve(rows, links, "p", "why power", limit=2, max_bytes=1000)
        self.assertLessEqual(size(r), 1000)
        self.assertLessEqual(len(r["records"]), 2)
        self.assertGreater(r["omitted_records"], 0)
        ids = {n["id"] for n in r["records"]}
        self.assertTrue(all(e["from"] in ids and e["to"] in ids for e in r["links"]))

    def test_scope_filter_and_callback_cached(self):
        rows = [node("a"), node("b"), node("q", tags=["project:q"])]
        links = [("a", "b", "causes"), ("a", "q", "causes")]
        calls = []
        def allow(i):
            calls.append(i)
            return i != "b"
        r = retrieve(rows, links, "p", "why power", allow=allow)
        self.assertEqual([n["id"] for n in r["records"]], ["a"])
        self.assertEqual(r["links"], [])
        self.assertEqual(len(calls), len(set(calls)))

    def test_deterministic_iterators(self):
        rows = [node("a"), node("b")]
        links = [("a", "b", "causes")]
        a = retrieve(rows, links, "p", "why power")
        b = retrieve(iter(reversed(rows)), iter(reversed(links)), "p", "why power")
        self.assertEqual(a, b)

    def test_empty_and_scan_limit(self):
        r = retrieve([], [], "p", "why")
        self.assertEqual(r["records"], [])
        with self.assertRaises(VaultError):
            retrieve((node(str(i)) for i in range(10001)), [], "p", "why")
        with self.assertRaises(VaultError):
            retrieve([], [], "p", "why", max_bytes=999)


if __name__ == "__main__":
    unittest.main()
