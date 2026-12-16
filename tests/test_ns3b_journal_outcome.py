"""Regression baseline for ambiguous appends to the encrypted test journal."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from noosphere_lite.vault import MemoryVault


class JournalOutcomeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ns3b-journal-outcome-")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.paths = (home / "primary", home / "mirror", home / "keys" / "secret")
        self.vault = self.reopen()
        self.vault.initialize()
        self.primary = self.paths[0] / "journal.nlv"
        self.mirror = self.paths[1] / "journal.nlv"
        self.empty = self.primary.read_bytes()
        self.assertEqual(self.mirror.read_bytes(), self.empty)

    def reopen(self):
        return MemoryVault(*self.paths, allow_same_device=True)

    def append_with_unwritable_copy(self, destination):
        original_open = os.open

        def open_fault(path, flags, *args, **kwargs):
            if flags & os.O_APPEND and Path(path) == destination:
                raise OSError("synthetic append open failure")
            return original_open(path, flags, *args, **kwargs)

        with patch("noosphere_lite.vault.os.open", open_fault):
            with self.assertRaisesRegex(OSError, "synthetic append open failure"):
                self.vault.add("fixture", "synthetic input")

    def test_primary_refusal_before_any_write_leaves_no_event(self):
        self.append_with_unwritable_copy(self.primary)
        self.assertEqual(self.primary.read_bytes(), self.empty)
        self.assertEqual(self.mirror.read_bytes(), self.empty)
        snapshot = self.reopen()._snapshot()
        self.assertEqual(snapshot.seq, 0)
        self.assertEqual(snapshot.nodes, {})

    def test_mirror_refusal_after_primary_write_recovers_one_event(self):
        self.append_with_unwritable_copy(self.mirror)
        self.assertEqual(self.mirror.read_bytes(), self.empty)
        self.assertNotEqual(self.primary.read_bytes(), self.empty)
        snapshot = self.reopen()._snapshot()
        self.assertEqual(snapshot.seq, 1)
        self.assertEqual([row["title"] for row in snapshot.nodes.values()], ["fixture"])
        self.assertEqual(self.primary.read_bytes(), self.mirror.read_bytes())
        self.assertEqual(self.reopen()._snapshot().seq, 1)
