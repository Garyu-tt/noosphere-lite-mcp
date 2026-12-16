from datetime import datetime, timezone
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from benchmarks.ns3b.cursor_fixture import CursorFixture
from benchmarks.ns3b.migration_fixture import Node, _cold, build, publish
from noosphere_lite.curation_v3 import size


class CursorFixtureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ns3b-cursor-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.root, self.key = home / "package", home / "fixture.key"
        self.key.touch(mode=0o600)
        self.key.write_bytes(secrets.token_bytes(32))
        self.rows = [Node(i, "p", i, "power failure", 7) for i in ("a", "b", "c", "secret")]
        self.edges = [("a", "b", "causes"), ("a", "secret", "causes")]
        build(self.root, "g000001", self.key, self.rows, self.edges)
        publish(self.root, "g000001")
        self.fixture = CursorFixture(self.root, self.key)

    def page(self, cursor=None, **options):
        inputs = dict(principal="sample", policy_revision=0, allowed=lambda i: i != "secret",
                      current=lambda i, v: True, now=datetime(2026, 12, 16, tzinfo=timezone.utc),
                      page_size=1, views=["causal", "semantic"], max_bytes=1900)
        inputs.update(options)
        return self.fixture.page("p", "power", cursor=cursor, **inputs)

    @staticmethod
    def ids(page):
        return [r["id"] for r in page["records"]]

    def test_continuation_does_not_mix_published_generations(self):
        first = self.page()
        self.assertRegex(first["cursor"], r"^[0-9a-f]{32}$")
        self.assertEqual(self.ids(first), ["a"])
        self.assertEqual([(edge["from"], edge["to"]) for edge in first["links"]], [("a", "b")])
        build(self.root, "g000002", self.key, [Node("z", "p", "next", "power", 33)], [])
        publish(self.root, "g000002")
        second = self.page(first["cursor"])
        third = self.page(second["cursor"])
        self.assertEqual(self.ids(second) + self.ids(third), ["b", "c"])
        self.assertIsNone(third["cursor"])
        self.assertEqual(self.ids(self.page()), ["z"])
        for page in [first, second, third]:
            self.assertLessEqual(size(page), 1900)
            self.assertFalse(page["partial"])
            self.assertFalse(page["restart_required"])

    def test_unavailable_snapshot_requires_restart_not_partial(self):
        token = self.page()["cursor"]
        (self.root / "g000001").rename(self.root / "offline-fixture")
        got = self.page(token)
        self.assertTrue(got["restart_required"])
        self.assertFalse(got["partial"])
        self.assertEqual(self.ids(got), [])
        self.assertIsNone(got["cursor"])

    def test_changed_scope_is_rejected_before_authorized_data_is_loaded(self):
        token = self.page()["cursor"]

        def unexpected(_):
            self.fail("mismatched cursor scope read a candidate")

        for options in [dict(principal="other"), dict(policy_revision=1), dict(page_size=2),
                        dict(views=["causal"]), dict(max_bytes=2000)]:
            with self.subTest(options=options):
                self.assertTrue(self.page(token, allowed=unexpected, **options)["restart_required"])
        self.assertTrue(self.page("f" * 32, allowed=unexpected)["restart_required"])

    def test_authorized_read_failure_is_not_an_empty_final_page(self):
        token = self.page()["cursor"]
        index = _cold(self.root / "g000001", self.key)
        victim = next(row["object_id"] for row in index._load().values() if row["source"] == "b")
        (index.backend.root / victim).write_bytes(b"fixture damage")
        got = self.page(token)
        self.assertTrue(got["restart_required"])
        self.assertTrue(got["partial"])
        self.assertEqual(self.ids(got), [])
        start = self.page()
        self.assertTrue(start["partial"])
        self.assertIsNone(start["cursor"])

    def test_access_change_without_revision_does_not_replay_stale_records(self):
        token = self.page()["cursor"]
        got = self.page(token, allowed=lambda i: i not in {"b", "secret"})
        self.assertTrue(got["restart_required"])
        self.assertFalse(got["partial"])
        self.assertEqual(self.ids(got), [])


    def test_expired_handle_does_not_fall_back_to_current(self):
        with patch("benchmarks.ns3b.cursor_fixture.MAX_HANDLES", 1):
            oldest = self.page()["cursor"]
            active = self.page()["cursor"]
            self.assertTrue(self.page(oldest)["restart_required"])
            self.assertEqual(self.ids(self.page(active)), ["b"])
