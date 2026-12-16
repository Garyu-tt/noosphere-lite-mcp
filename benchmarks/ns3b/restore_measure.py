"""Time synthetic R09 restore into an empty directory on a warm filesystem."""
import hashlib
import json
from pathlib import Path
import resource
import secrets
import shutil
import sqlite3
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from benchmarks.ns3b import migration_fixture as m

DEPARTMENTS, WIDTH, REPEATS = 8, 40, 7


def digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def verify(root, key):
    start = perf_counter_ns()
    rows, edges = [], []
    for d in range(DEPARTMENTS):
        result = m.read(root, key, f"dept{d:02}")
        if result["generation"] != "g000001":
            raise ValueError("unpublished generation was exposed")
        rows.extend(result["records"])
        edges.extend(result["edges"])
    elapsed = (perf_counter_ns() - start) / 1e6
    return {"read_ms": elapsed, "rows": len(rows), "edges": len(edges),
            "receipt": digest([rows, edges]), "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}


def benchmark():
    with tempfile.TemporaryDirectory(prefix="ns3b-restore-measure-") as raw:
        home, total_times, verify_times, copy_times, rss = Path(raw), [], [], [], []
        root, key = home / "source", home / "source.key"
        key.touch(mode=0o600)
        key.write_bytes(secrets.token_bytes(32))
        nodes = [
            m.Node(f"id{d:02}-{i:03}", f"dept{d:02}", f"source{i:03}",
                   hashlib.shake_256(f"ns3b-903/{d}/{i%8}".encode()).hexdigest(32768), i+1)
            for d in range(DEPARTMENTS) for i in range(WIDTH)
        ]
        edges = [[f"id{d:02}-{i:03}", f"id{d:02}-{i+1:03}", "causes"]
                 for d in range(DEPARTMENTS) for i in range(WIDTH-1)]
        m.build(root, "g000001", key, nodes, edges)
        m.publish(root, "g000001")
        (root / "g000002").mkdir(mode=0o700)  # partial generation; never publish
        expected = digest([[dict(id=n.id, source=n.source, body=n.body, version=n.version)
                            for n in nodes], edges])
        for i in range(REPEATS):
            target, new_key = home / f"restore-{i}", home / f"restore-{i}.key"
            start = perf_counter_ns()
            shutil.copytree(root, target)
            shutil.copy2(key, new_key)
            copied = perf_counter_ns()
            got = json.loads(subprocess.check_output([sys.executable, "-m",
                "benchmarks.ns3b.restore_measure", str(target), str(new_key)], text=True))
            if got["receipt"] != expected or got["rows"] != len(nodes) or got["edges"] != len(edges):
                raise ValueError("restored IDs, versions, provenance, bodies, or edges differ")
            total_times.append((perf_counter_ns() - start) / 1e6)
            copy_times.append((copied - start) / 1e6)
            verify_times.append(got["read_ms"])
            rss.append(got["peak_rss_kib"])
        print(json.dumps({"nodes": len(nodes), "edges": len(edges), "departments": DEPARTMENTS,
              "repeats": REPEATS, "scope": "warm local copies with a fresh reader process",
              "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
              "artifact_bytes": sum(p.stat().st_size for p in root.rglob("*") if p.is_file()),
              "copy_median_ms": round(median(copy_times), 3),
              "child_read_median_ms": round(median(verify_times), 3),
              "restore_copy_process_verify_median_ms": round(median(total_times), 3),
              "child_peak_rss_kib_max": max(rss), "receipt": expected}, sort_keys=True))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        benchmark()
    else:
        print(json.dumps(verify(*map(Path, sys.argv[1:]))))
