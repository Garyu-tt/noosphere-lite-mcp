from datetime import datetime, timezone
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from benchmarks.ns3b.migration_fixture import Node, _cold, build, publish
from benchmarks.ns3b.router_fixture import PARTIAL_BYTES, candidate, retrieve_cold
from noosphere_lite.cold_index_v3 import DirectoryObjects
from noosphere_lite.curation_v3 import size
from noosphere_lite.router_v3 import retrieve

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)
ROUTE = dict(views=["causal", "semantic"], max_views=2, limit=32, max_bytes=1900, now=NOW)


class RouterFixtureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ns3b-router-")
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name)
        self.root, self.key = home / "package", home / "fixture.key"
        self.key.touch(mode=0o600)
        self.key.write_bytes(secrets.token_bytes(32))
        self.rows = [
            Node("a", "p", "one", "power failure one", 7),
            Node("b", "p", "two", "power failure two", 8),
            Node("hidden", "p", "held", "power failure secret", 9),
            Node("stale", "p", "old", "power failure previous", 1),
        ]
        self.edges = [("a", "b", "causes"), ("a", "hidden", "causes"), ("stale", "b", "causes")]
        build(self.root, "g000001", self.key, self.rows, self.edges)
        publish(self.root, "g000001")

    @staticmethod
    def allowed(record_id):
        return record_id != "hidden"

    @staticmethod
    def current(record_id, version):
        return record_id != "stale"

    def query(self, allowed=None):
        return retrieve_cold(self.root, self.key, "p", "power", allowed=allowed or self.allowed,
                             current=self.current, **ROUTE)

    def test_hot_and_cold_visible_results_match(self):
        rows = [candidate(n.id, n.department, n.source, n.body) for n in self.rows[:2]]
        expected = retrieve(rows, self.edges[:1], "p", "power",
                            **dict(ROUTE, max_bytes=ROUTE["max_bytes"]-PARTIAL_BYTES))
        expected["partial"] = False
        actual = self.query()
        self.assertEqual(actual, expected)
        self.assertTrue(actual["links"])
        self.assertEqual([x["id"] for x in actual["records"]], ["a","b"])
        self.assertLessEqual(size(actual), ROUTE["max_bytes"])

    def test_denied_and_stale_objects_are_not_read_and_do_not_signal_partial(self):
        expected = self.query()
        path = self.root / "g000001"
        index = _cold(path, self.key)
        records = {row["source"]:row["object_id"] for row in index._load().values()}
        for name in ("held","old"):
            (index.backend.root / records[name]).write_bytes(b"fixture damage")
        touched = []
        get = DirectoryObjects.get

        def counted(backend, object_id, max_bytes):
            touched.append(object_id)
            return get(backend, object_id, max_bytes)

        with patch.object(DirectoryObjects,"get",counted):
            self.assertEqual(self.query(), expected)
        self.assertEqual(set(touched), {records["one"], records["two"]})

    def test_authorized_unavailable_is_distinct_from_empty_knowledge(self):
        index = _cold(self.root / "g000001", self.key)
        missing = next(row["object_id"] for row in index._load().values() if row["source"]=="two")
        (index.backend.root / missing).write_bytes(b"fixture damage")
        got = self.query()
        self.assertTrue(got["partial"])
        self.assertEqual([x["id"] for x in got["records"]], ["a"])
        self.assertEqual(got["links"], [])
        self.assertFalse(self.query(allowed=lambda _: False)["partial"])

    def test_current_change_during_selection_does_not_mix_generations(self):
        original = self.query()
        build(self.root, "g000002", self.key, [Node("z","p","next","power",33)], [])
        done = False

        def switch_once(record_id):
            nonlocal done
            if not done:
                publish(self.root, "g000002")
                done = True
            return self.allowed(record_id)

        self.assertEqual(self.query(allowed=switch_once), original)
        self.assertEqual([x["id"] for x in self.query()["records"]], ["z"])


if __name__ == "__main__":
    unittest.main()
