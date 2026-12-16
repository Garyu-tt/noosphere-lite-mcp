"""Synthetic NS3-B baseline. Run each case in a fresh Linux process."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import resource
import statistics
import tempfile
from time import perf_counter_ns

from noosphere_lite import router_v3
from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects, MAX_OBJECT
from noosphere_lite.curation_v3 import size
from noosphere_lite.vault import MemoryVault

SEED = 903
NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)

def rss():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

def measure(fn, repetitions=9):
    fn()
    samples = []
    for _ in range(repetitions):
        start = perf_counter_ns()
        fn()
        samples.append((perf_counter_ns() - start) / 1e6)
    return dict(median_ms=round(statistics.median(samples), 3),
                min_ms=round(min(samples), 3), max_ms=round(max(samples), 3),
                queries=repetitions, process_peak_rss_kib=rss())

def router(count):
    rng = random.Random(SEED)
    ids = [f"n{i:05}" for i in range(5000)]
    rows = [dict(id=i, title="power " + i, body=f"power failure {rng.randrange(500)}",
                 kind="skill" if j % 3 == 0 else "fact", tags=["project:p"],
                 source=f"source:{j % 7}") for j, i in enumerate(ids)]
    links = [(ids[i], ids[i + step], relation)
             for i in range(len(ids) - 4)
             for step, relation in enumerate(("causes", "requires", "supports", "related"), 1)]
    views = ["causal", "procedural", "semantic", "temporal"][:count]
    kw = dict(views=views, max_views=count, max_bytes=8000, limit=32, now=NOW)
    calls = 0
    original = router_v3.project_view

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    def query():
        return router_v3.retrieve(rows, links, "p", "power", **kw)

    expected = query()
    assert expected == router_v3.retrieve(reversed(rows), reversed(links), "p", "power", **kw)
    assert 0 < len(expected["records"]) <= 32 and size(expected) <= 8000
    assert len({row["id"] for row in expected["records"]}) == len(expected["records"])
    by_id = {row["id"]: row for row in rows}
    assert all(row["source"] == by_id[row["id"]]["source"] for row in expected["records"])
    edges = set(links)
    assert all((e["from"], e["to"], e["relation"]) in edges for e in expected["links"])
    router_v3.project_view = counted
    try:
        stats = measure(query)
    finally:
        router_v3.project_view = original
    assert calls == count * (stats["queries"] + 1)
    return dict(**stats, fixture_seed=SEED, nodes=len(rows), edges=len(links), views=count,
                projections_per_query=count, records_returned=len(expected["records"]),
                edges_returned=len(expected["links"]), response_bytes=size(expected),
                result_sha256=hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest())

class CountingObjects(DirectoryObjects):
    def __init__(self, path):
        super().__init__(path)
        self.reads = self.bytes = 0

    def get(self, key, max_bytes):
        data = super().get(key, max_bytes)
        self.reads += 1
        self.bytes += len(data)
        return data

def cold(body_size, pages):
    with tempfile.TemporaryDirectory(prefix="ns3b-bench-") as raw:
        path = Path(raw)
        vault = MemoryVault(path/"a", path/"b", path/"key", allow_same_device=True)
        vault.initialize()
        backend = CountingObjects(path/"objects")
        index = ColdIndex(vault, backend)
        pattern = random.Random(SEED).choices("abcdefghijklmnopqrstuvwxyz", k=4096)
        body = ("".join(pattern) * ((body_size + 4095) // 4096))[:body_size]
        row_a = index.store("p", "title", body, source="one")
        row_b = index.store("p", "title", body, source="two")
        assert row_a["id"] != row_b["id"] and row_a["object_id"] == row_b["object_id"]
        assert {i["source"] for i in index.search("p")["records"]} == {"one", "two"}
        chunk = 32000 // pages
        text = body[:32000].encode()
        backend.reads = backend.bytes = 0

        def query():
            payload = b"".join(base64.b64decode(index.fetch("p", row_a["id"], i, chunk)["data_base64"])
                               for i in range(0, 32000, chunk))
            assert payload == text

        stats = measure(query)
        samples = stats["queries"] + 1
        assert backend.reads == samples * pages
        objects = sum(f.stat().st_size for f in backend.root.iterdir() if f.is_file())
        assert backend.bytes == objects * backend.reads
        return dict(**stats, fixture_seed=SEED, body_bytes=body_size, pages=pages,
                    returned_bytes=32000, object_reads_per_query=pages,
                    backend_bytes_per_query=backend.bytes // samples,
                    index_disk_bytes=index.path.stat().st_size, object_disk_bytes=objects)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["router-1", "router-4", "cold-small-1",
                                        "cold-small-4", "cold-large-1", "cold-large-4"])
    args = parser.parse_args()
    pages = int(args.case[-1])
    result = router(pages) if args.case.startswith("router") else cold(
        65536 if "small" in args.case else MAX_OBJECT - 4096, pages)
    print(json.dumps(dict(case=args.case, **result), sort_keys=True))
