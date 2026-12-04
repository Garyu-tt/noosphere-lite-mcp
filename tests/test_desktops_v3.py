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
