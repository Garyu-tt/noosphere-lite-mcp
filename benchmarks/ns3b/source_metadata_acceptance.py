"""Opt-in synthetic R10 check, requiring a local merge tree with R08 #23.

Run python -m benchmarks.ns3b.source_metadata_acceptance in that tree.
Not part of the standalone R09 suite. No live access service or vault.
"""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import secrets
import sqlite3
import tempfile
import unittest

from benchmarks.ns3b import migration_fixture as m
from noosphere_lite.provenance_r08 import DerivedRef, SourceMetadata, SourceRef, Verdict, validate
from noosphere_lite.vault import VaultError


class OfflineSnapshot:
    # Review metadata sidecar in memory: these policy stamps and review refs are
    # supplied by the test. The on-disk R09 catalog does not yet store them.
    def __init__(self, path, key, grants, stamps, reviewed):
        self.catalog = path / "catalog.sqlite3"
        self.index = m._cold(path, key, m._check_manifest(path, full=False))
        self.grants = frozenset(grants)
        self.stamps = dict(stamps)
        self.reviewed = dict(reviewed)
        self.lookups = []
        self.reads = []

    def lookup(self, record_id, principal):
        self.lookups.append(record_id)
        if (principal, record_id) not in self.grants:
            return None
        with closing(sqlite3.connect(self.catalog.absolute().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT department,source,logical_version,cold_row FROM node WHERE id=?",
                (record_id,),
            ).fetchone()
            if row is None:
                return None
            dept, source, version, pointer = row
            ids = [r[0] for r in db.execute(
                "SELECT dst FROM edge WHERE src=? AND relation=? ORDER BY dst",
                (record_id, "derived-from"),
            )]
        refs = tuple(self.reviewed[(record_id, i)] for i in ids)
        with self.index.vault._lock():
            entry = self.index._load().get(pointer)
            available = False
            if entry is not None and entry["project"] == dept and entry["source"] == source:
                try:
                    self.reads.append(record_id)
                    payload = self.index._read(dept, entry["object_id"])
                    available = len(payload) == entry["bytes"]
                except VaultError:
                    pass
        return SourceMetadata(SourceRef(record_id, str(version), self.stamps[record_id]),
                              refs, payload_available=available)


class Acceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="r10-body-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.root, self.key = home / "package", home / "fixture.key"
        self.key.touch(mode=0o600)
        self.key.write_bytes(secrets.token_bytes(32))
        self.nodes = [m.Node("intermediate", "p", "derived", "middle payload", 10),
                      m.Node("leaf", "q", "origin", "leaf payload", 4)]
        self.edges = [("intermediate", "leaf", "derived-from")]
        self.middle = SourceRef("intermediate", "10", "mp")
        self.leaf = SourceRef("leaf", "4", "lp")
        self.derived = DerivedRef("root", (self.middle,))
        m.build(self.root, "g000001", self.key, self.nodes, self.edges)
        m.publish(self.root, "g000001")

    def snapshot(self, *, generation="g000001", allow_leaf=True, leaf_policy="lp"):
        grants = {("owner", "intermediate")}
        if allow_leaf:
            grants.add(("owner", "leaf"))
        return OfflineSnapshot(self.root / generation, self.key, grants,
                               {"intermediate": "mp", "leaf": leaf_policy},
                               {("intermediate", "leaf"): self.leaf})

    def damage_middle(self):
        index = m._cold(self.root / "g000001", self.key)
        victim = next(row["object_id"] for row in index._load().values() if row["source"] == "derived")
        (index.backend.root / victim).write_bytes(b"synthetic missing body")

    def test_allowed_metadata_survives_payload_failure(self):
        self.damage_middle()
        snap = self.snapshot()
        mid = snap.lookup("intermediate", "owner")
        self.assertFalse(mid.payload_available)
        self.assertEqual(mid.sources, (self.leaf,))
        self.assertEqual(validate(self.derived, snap, "owner"), Verdict.UNAVAILABLE)
        self.assertIn("leaf", snap.reads)

    def test_denied_source_is_not_read(self):
        self.damage_middle()
        snap = self.snapshot(allow_leaf=False)
        self.assertEqual(validate(self.derived, snap, "owner"), Verdict.CONCEALED)
        self.assertEqual(snap.lookups, ["intermediate", "leaf"])
        self.assertEqual(snap.reads, ["intermediate"])

    def test_changed_policy_stamp_is_stale_while_record_is_still_allowed(self):
        snap = self.snapshot(leaf_policy="lp2")
        self.assertEqual(validate(self.derived, snap, "owner"), Verdict.STALE)
        self.assertIn("leaf", snap.reads)

    def test_switching_current_does_not_mix_policies_or_versions(self):
        previous = self.snapshot()
        m.build(self.root, "g000002", self.key,
                [self.nodes[0], replace(self.nodes[1], version=5)], self.edges)
        m.publish(self.root, "g000002")
        self.assertEqual(validate(self.derived, previous, "owner"), Verdict.CURRENT)
        newer = self.snapshot(generation="g000002")
        self.assertEqual(validate(self.derived, newer, "owner"), Verdict.STALE)


if __name__ == "__main__":
    unittest.main()
