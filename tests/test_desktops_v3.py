import tempfile
import unittest
from pathlib import Path
from noosphere_lite.vault import MemoryVault, VaultError
from noosphere_lite.desktops_v3 import PersistentDesktops

class PersistentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p=Path(self.tmp.name)
        self.v=MemoryVault(p/"a",p/"b",p/"key",allow_same_device=True)
        self.v.initialize()
        self.now=100
        self.d=PersistentDesktops(self.v,lambda:self.now)
        self.a=self.d.provision("agent-a")["passport"]
        self.b=self.d.provision("agent-b")["passport"]

    def test_restart_expiry_and_isolation(self):
        i=self.d.remember(self.a,"temporary private text",ttl=2)["id"]
        self.d.focus(self.a,[i])
        r=PersistentDesktops(self.v,lambda:self.now)
        self.assertEqual(r.view(self.a)["working"],[i])
        self.assertEqual(r.view(self.b)["short"],[])
        with self.assertRaises(VaultError): r.focus(self.b,[i])
        self.assertNotIn(b"temporary private text",r.path.read_bytes())
        self.now+=3
        self.assertEqual(r.view(self.a)["short"],[])
        self.assertEqual(r.view(self.a)["working"],[])
        self.assertEqual(self.v.status()["events"],0)

    def test_view_hides_expiry_without_rewriting_storage(self):
        for task in (None, "task-a"):
            with self.subTest(task=task):
                entry = self.d.remember(self.a, "expires", ttl=1, task=task)["id"]
                self.d.focus(self.a, [entry], task=task)
                before = self.d.path.read_bytes()
                fresh = PersistentDesktops(self.v, lambda: self.now)
                self.assertEqual(fresh.view(self.a, task=task)["working"], [entry])
                first_read = fresh.path.read_bytes()
                self.now += 2
                expired = fresh.view(self.a, task=task)
                self.assertEqual(expired["short"], [])
                self.assertEqual(expired["working"], [])
                self.assertTrue(first_read == before)
                self.assertTrue(fresh.path.read_bytes() == before)
                fresh.remember(self.b, "other agent write", task=task)
                self.assertNotEqual(fresh.path.read_bytes(), before)
                self.assertEqual(fresh.view(self.a, task=task)["short"], [])
                self.assertEqual(fresh.view(self.b, task=task)["short"][0]["text"],
                                 "other agent write")

    def test_rotation_and_revocation(self):
        self.d.remember(self.a,"retained")
        with self.assertRaises(VaultError): self.d.provision("agent-a")
        p=self.d.provision("agent-a",rotate=True)["passport"]
        with self.assertRaises(VaultError): self.d.view(self.a)
        self.assertEqual(self.d.view(p)["short"][0]["text"],"retained")
        self.d.revoke("agent-a")
        with self.assertRaises(VaultError): self.d.view(p)

    def test_proposal_and_clear(self):
        i=self.d.remember(self.a,"new observation")["id"]
        p=self.d.proposal(self.a,i,"test","A finding")
        self.assertTrue(p["requires_owner_review"])
        self.assertEqual(p["body"],"new observation")
        self.assertEqual(self.v.status()["events"],0)
        self.d.clear(self.a)
        with self.assertRaises(VaultError): self.d.proposal(self.a,i,"test","A finding")

    def test_corruption_fails_closed(self):
        self.d.path.write_bytes(b"corrupt")
        with self.assertRaises(VaultError): self.d.view(self.a)
        self.assertEqual(self.d.path.read_bytes(),b"corrupt")

    def test_task_scope_isolated_and_persistent(self):
        default = self.d.remember(self.a, "legacy")["id"]
        item = self.d.remember(self.a, "private test", task="task-a")["id"]
        self.d.focus(self.a, [item], task="task-a")
        restart = PersistentDesktops(self.v, lambda: self.now)
        self.assertEqual(restart.view(self.a, task="task-a")["working"], [item])
        for passport, task in ((self.a, "task-b"), (self.b, "task-a")):
            self.assertEqual(restart.view(passport, task=task)["short"], [])
            with self.assertRaises(VaultError):
                restart.proposal(passport, item, "sandbox", "Observation", task=task)
        proposal = restart.proposal(self.a, item, "sandbox", "Observation", task="task-a")
        self.assertEqual(proposal["source"], "desktop:agent-a:task-a:" + item)
        with self.assertRaises(VaultError):
            restart.remember(self.a, "text", task="../other")
        restart.clear(self.a, task="task-a")
        self.assertEqual(restart.view(self.a, task="task-a")["short"], [])
        self.assertEqual(restart.view(self.a)["short"][0]["id"], default)
        self.assertEqual(self.v.status()["events"], 0)

    def test_task_eviction_keeps_focus_until_ttl(self):
        pinned = self.d.remember(self.a, "pinned", 2, task="task")["id"]
        self.d.focus(self.a, [pinned], task="task")
        oldest = self.d.remember(self.a, "oldest", task="task")["id"]
        for i in range(34):
            self.d.remember(self.a, str(i), task="task")
        view = self.d.view(self.a, task="task")
        ids = [x["id"] for x in view["short"]]
        self.assertEqual(len(ids), 32)
        self.assertEqual(view["working"], [pinned])
        self.assertIn(pinned, ids)
        self.assertNotIn(oldest, ids)
        self.now += 2
        self.assertEqual(self.d.view(self.a, task="task")["working"], [])

    def test_task_byte_budget_and_expired_workspace_reuse(self):
        for i in range(17):
            self.d.remember(self.a, str(i % 10) + str(i // 10) + "я" * 2047, ttl=1, task="big")
        view = self.d.view(self.a, task="big")
        self.assertEqual(len(view["short"]), 16)
        self.assertEqual(sum(len(x["text"].encode()) for x in view["short"]), 65536)
        for i in range(7):
            self.d.remember(self.a, "short", ttl=1, task=f"t{i}")
        with self.assertRaises(VaultError):
            self.d.remember(self.a, "not saved", task="ninth")
        self.assertEqual(self.d.view(self.a, task="ninth")["short"], [])
        self.now += 1
        self.d.remember(self.a, "saved", task="ninth")
        self.assertEqual(self.d.view(self.a, task="big")["short"], [])
        self.assertEqual(self.d.view(self.a, task="ninth")["short"][0]["text"], "saved")

    def test_task_failed_save_preserves_previous_encrypted_state(self):
        from unittest.mock import patch
        old = self.d.remember(self.a, "before", task="task")["id"]
        previous = self.d.path.read_bytes()
        with patch("noosphere_lite.vault.os.replace", side_effect=OSError("synthetic failure")):
            with self.assertRaises(OSError):
                self.d.remember(self.a, "after", task="task")
        self.assertEqual(self.d.path.read_bytes(), previous)
        restored = PersistentDesktops(self.v, lambda: self.now)
        self.assertEqual([x["id"] for x in restored.view(self.a, task="task")["short"]], [old])

    def test_proposals_do_not_rewrite_desktop_even_when_pruning(self):
        entry = self.d.remember(self.a, "source", task="task")["id"]
        expired = self.d.remember(self.a, "expired", ttl=1, task="task")["id"]
        before = self.d.path.read_bytes()
        self.now += 1
        self.assertEqual(self.d.proposal(self.a, entry, "test", "Finding", task="task")["body"], "source")
        with self.assertRaises(VaultError):
            self.d.proposal(self.a, expired, "test", "Expired", task="task")
        self.assertEqual(self.d.path.read_bytes(), before)
