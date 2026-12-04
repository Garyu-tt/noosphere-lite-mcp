import base64
import tempfile
import unittest
from pathlib import Path
from noosphere_lite.vault import MemoryVault, VaultError
from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects

class ColdTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p=Path(self.tmp.name)
        self.v=MemoryVault(p/"a",p/"b",p/"key",allow_same_device=True)
        self.v.initialize()
        self.backend=DirectoryObjects(p/"objects")
        self.c=ColdIndex(self.v,self.backend)

    def test_dedup_and_provenance(self):
        a=self.c.store("p","title","private body",source="one")
        b=self.c.store("p","title","private body",source="two")
        self.assertEqual(a["object_id"],b["object_id"])
        self.assertNotEqual(a["id"],b["id"])
        self.assertTrue(self.c.store("p","title","private body",source="one")["deduplicated"])
        self.assertEqual(len(list(self.backend.root.iterdir())),1)
        self.assertNotIn(b"private body",self.c.path.read_bytes())
        self.assertNotIn(b"private body",(self.backend.root/a["object_id"]).read_bytes())
        self.assertEqual(self.v.status()["events"],0)
        self.assertNotEqual(a["object_id"],self.c.store("q","title","private body")["object_id"])

    def test_search_offline_and_paged_fetch(self):
        a=self.c.store("p","title","тест1234")
        b=self.c.store("p","archive","text",priority=4)
        self.assertEqual(len(self.c.search("p")["records"]),1)
        parts=[]; offset=0
        while offset is not None:
            row=self.c.fetch("p",a["id"],offset,3)
            parts.append(base64.b64decode(row["data_base64"]))
            offset=row["next_offset"]
        self.assertEqual(b"".join(parts).decode(),"тест1234")
        with self.assertRaises(VaultError): self.c.fetch("q",a["id"])
        (self.backend.root/a["object_id"]).unlink()
        self.assertEqual(self.c.search("p")["records"][0]["id"],a["id"])
        with self.assertRaises(VaultError): self.c.fetch("p",a["id"])
        self.assertEqual(base64.b64decode(self.c.fetch("p",b["id"])["data_base64"]),b"text")

    def test_corruption(self):
        a=self.c.store("p","title","test")
        (self.backend.root/a["object_id"]).write_bytes(b"corrupt")
        with self.assertRaises(VaultError): self.c.fetch("p",a["id"])
        self.c.path.write_bytes(b"corrupt")
        with self.assertRaises(VaultError): self.c.search("p")
        self.assertEqual(self.c.path.read_bytes(),b"corrupt")
