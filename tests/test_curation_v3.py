import tempfile
import unittest
from pathlib import Path
from noosphere_lite.vault import MemoryVault, VaultError
from noosphere_lite.curation_v3 import Curator, AgentDesktops, size

class DesktopTests(unittest.TestCase):
    def test_isolation_ttl_and_focus(self):
        now=[0]
        d=AgentDesktops(clock=lambda: now[0])
        a=d.open("a")["passport"]; b=d.open("b")["passport"]
        i=d.remember(a,"private",ttl=2)["id"]
        self.assertEqual(d.view(b)["short"],[])
        with self.assertRaises(VaultError): d.focus(b,[i])
        d.focus(a,[i])
        now[0]=3
        self.assertEqual(d.view(a)["working"],[])
        self.assertEqual(d.view(a)["short"],[])
        d.remember(a,"next"); d.clear(a)
        self.assertEqual(d.view(a)["short"],[])
        now[0]=3601
        with self.assertRaises(VaultError): d.view(a)

    def test_capacity(self):
        d=AgentDesktops(); a=d.open("a")["passport"]
        for i in range(40): d.remember(a,str(i))
        self.assertEqual(len(d.view(a)["short"]),32)

class CurationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p=Path(self.tmp.name)
        self.v=MemoryVault(p/"a",p/"b",p/"key",allow_same_device=True)
        self.v.initialize()
        self.c=Curator(self.v)

    def add(self,kind="note",body="original important detail",title="project"):
        return self.v.add(title,body,["project:test"],kind)["id"]

    def test_mark_before_extract_and_replay(self):
        i=self.add(); f=self.c.inspect(i)["fingerprint"]
        with self.assertRaises(VaultError): self.c.compress(i,"important",f)
        self.c.mark(i,3,"routine",f)
        self.c.compress(i,"important",f)
        result=self.c.context("project","test")
        self.assertEqual(result["records"][0]["text"],"important")
        self.assertEqual(self.v.read(i)["body"],"original important detail")
        self.v.revise(i,"new original")
        with self.assertRaises(VaultError): self.c.compress(i,"new",f)
        self.assertEqual(self.c.context("project","test")["records"][0]["text"],"new original")

    def test_protected_and_noise(self):
        i=self.add("invariant"); f=self.c.inspect(i)["fingerprint"]
        with self.assertRaises(VaultError): self.c.mark(i,4,"noise",f)
        self.add("heartbeat")
        r=self.c.context("project","test")
        self.assertEqual([x["id"] for x in r["records"]],[i])
        self.assertIn("procedural",r["records"][0]["systems"])

    def test_budget_dedupe_stale(self):
        i=self.add("fact","точный факт"); self.add("fact","точный факт")
        self.add("note","x"*2000)
        r=self.c.context("project","test",500)
        self.assertLessEqual(size(r),500)
        self.assertEqual(len(r["records"]),1)
        self.v.invalidate(i)
        self.assertNotIn(i,[x["id"] for x in self.c.context("project","test")["records"]])

if __name__=="__main__": unittest.main()
