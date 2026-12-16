"""Opt-in R10 check with a temporary SQLite transaction, not a production store.

Requires a local merge tree with R08 #23 publication support. Run:
    python -m benchmarks.ns3b.publication_acceptance
"""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import tempfile
import unittest

from noosphere_lite.provenance_r08 import (
    DerivedRef, Publication, ReviewedAbstraction, SourceMetadata, SourceRef, publish_reviewed,
)


class FixtureStore:
    """Synthetic principal, policy, source and deferred-constraint receipts."""

    def __init__(self, path):
        self.path = path
        self.fail_commit = False
        self.competing_writer = None
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE source (
                    id TEXT PRIMARY KEY, version TEXT, policy TEXT, readable INTEGER,
                    principal TEXT
                );
                CREATE TABLE publication_gate (id INTEGER PRIMARY KEY);
                INSERT INTO publication_gate VALUES (1);
                CREATE TABLE derived (
                    id TEXT PRIMARY KEY, department TEXT, body TEXT, gate INTEGER,
                    FOREIGN KEY(gate) REFERENCES publication_gate(id)
                    DEFERRABLE INITIALLY DEFERRED
                );
                INSERT INTO source VALUES ('base', '1', 'p1', 1, 'sample');
            """)

    def connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=0)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def transaction(self):
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            store = self

            class Tx:
                def lookup(self, record, principal):
                    if store.competing_writer:
                        store.competing_writer()
                    row = db.execute(
                        "SELECT id,version,policy,readable FROM source WHERE id=? AND principal=?",
                        (record, principal),
                    ).fetchone()
                    return None if row is None else SourceMetadata(
                        SourceRef(*row[:3]), payload_available=bool(row[3]),
                    )

                def insert_new(self, reviewed):
                    return db.execute(
                        "INSERT INTO derived VALUES (?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
                        (reviewed.provenance.record_id, reviewed.department,
                         reviewed.text, 2 if store.fail_commit else 1),
                    ).rowcount == 1

            try:
                yield Tx()
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def rows(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT id,body FROM derived ORDER BY id").fetchall()

    def alter(self, version="1", policy="p1", readable=1, principal="sample"):
        with closing(self.connect()) as db:
            db.execute("UPDATE source SET version=?,policy=?,readable=?,principal=?",
                       (version, policy, readable, principal))


class TransactionAcceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="r10-atomic-fixture-")
        self.addCleanup(tmp.cleanup)
        self.store = FixtureStore(Path(tmp.name) / "fixture.sqlite3")
        self.reviewed = ReviewedAbstraction(
            DerivedRef("reviewed", (SourceRef("base", "1", "p1"),)), "fixture", "accepted fixture",
        )

    def publish(self):
        return publish_reviewed(self.reviewed, self.store, "sample")

    def test_deferrable_failure_leaves_no_row_on_reopen_and_allows_retry(self):
        self.store.fail_commit = True
        with self.assertRaises(sqlite3.IntegrityError):
            self.publish()
        self.assertEqual(self.store.rows(), [])
        self.store.fail_commit = False
        self.assertEqual(self.publish(), Publication.PUBLISHED)
        self.assertEqual(self.publish(), Publication.CONFLICT)
        self.assertEqual(self.store.rows(), [("reviewed", "accepted fixture")])

    def test_publication_mixed_failures_never_stage_a_record(self):
        for state, expected in (
            (dict(version="2", readable=0), Publication.CONFLICT),
            (dict(readable=0), Publication.UNAVAILABLE),
            (dict(version="2", readable=0, principal="another"), Publication.CONCEALED),
        ):
            with self.subTest(state=state):
                self.store.alter(**state)
                self.assertEqual(self.publish(), expected)
                self.assertEqual(self.store.rows(), [])

    def test_writer_cannot_change_source_inside_review_and_insert_boundary(self):
        def competing_writer():
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                self.store.alter(version="2")

        self.store.competing_writer = competing_writer
        self.assertEqual(self.publish(), Publication.PUBLISHED)
        self.store.competing_writer = None
        self.store.alter(version="2")  # Writer can proceed after publication completes.
        self.assertEqual(self.publish(), Publication.CONFLICT)
        self.assertEqual(self.store.rows(), [("reviewed", "accepted fixture")])


if __name__ == "__main__":
    unittest.main()
