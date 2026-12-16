import hashlib, json, resource, secrets, sqlite3, statistics, tempfile
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch
from benchmarks.ns3b import migration_fixture as m

def ms(start):
    return round((perf_counter_ns()-start)/1e6, 3)

def median(fn, runs):
    fn()
    samples=[]
    for _ in range(runs):
        start=perf_counter_ns()
        fn()
        samples.append((perf_counter_ns()-start)/1e6)
    return round(statistics.median(samples), 3)

with tempfile.TemporaryDirectory(prefix="ns3b-catalog-") as raw:
    home=Path(raw); root=home/"archive"; key=home/"key"
    key.touch(mode=0o600); key.write_bytes(secrets.token_bytes(32))
    width=40
    all_nodes=[m.Node(f"id{d:02}-{i:03}",f"dept{d:02}",f"source{i:03}",
                      hashlib.shake_256(f"ns3b-903/{d}/{i%8}".encode()).hexdigest(32768),i+1)
               for d in range(8) for i in range(width)]
    all_edges=[(f"id{d:02}-{i:03}",f"id{d:02}-{i+1:03}","causes")
               for d in range(8) for i in range(width-1)]
    start=perf_counter_ns()
    m.build(root,"g000001",key,all_nodes,all_edges)
    build_ms=ms(start)
    start=perf_counter_ns()
    m.publish(root,"g000001")
    publish_ms=ms(start)
    gen=root/"g000001"; catalog=gen/"catalog.sqlite3"
    query="SELECT id,department,source,logical_version,cold_row FROM node WHERE department=? ORDER BY id"
    params=("dept03",)
    with sqlite3.connect(catalog.as_uri()+"?mode=ro",uri=True) as db:
        rows=db.execute("SELECT id,department,source,logical_version,cold_row FROM node ORDER BY id").fetchall()
        edges=db.execute("SELECT src,dst,relation FROM edge ORDER BY src,dst,relation").fetchall()
        payload=json.dumps({"nodes":rows,"edges":edges},separators=(",",":")).encode()
        plan=db.execute("EXPLAIN QUERY PLAN "+query,params).fetchall()
        expected=db.execute(query,params).fetchall()
        def indexed():
            assert db.execute(query,params).fetchall()==expected
        def json_scan():
            assert [tuple(x) for x in json.loads(payload)["nodes"] if x[1]==params[0]]==expected
        sqlite_ms=median(indexed,101)
        json_ms=median(json_scan,101)
    counts={}
    def track(path):
        category="manifest_object_hash_bytes" if path.parent.name=="objects" else "manifest_metadata_hash_bytes"
        counts[category]=counts.get(category,0)+path.stat().st_size
        return digest(path)
    def get(self, object_id, limit):
        result=orig_get(self,object_id,limit)
        counts["cold_object_payload_bytes"]=counts.get("cold_object_payload_bytes",0)+len(result)
        counts["cold_object_reads"]=counts.get("cold_object_reads",0)+1
        return result
    digest=m._digest; orig_get=m.DirectoryObjects.get
    with patch.object(m,"_digest",track),patch.object(m.DirectoryObjects,"get",get):
        result=m.read(root,key,"dept03")
    assert [r["id"] for r in result["records"]]==[r[0] for r in expected]
    assert len(result["edges"])==width-1
    end_to_end=median(lambda:m.read(root,key,"dept03"),7)
    print(json.dumps(dict(nodes=len(rows),edges=len(edges),departments=8,
        sqlite_catalog_bytes=catalog.stat().st_size,equivalent_metadata_json_bytes=len(payload),
        index_disk_bytes=(gen/"primary"/"cold-index-v3.enc").stat().st_size,
        objects_disk_bytes=sum(f.stat().st_size for f in (gen/"objects").iterdir()),
        population_ms=build_ms,publication_verify_ms=publish_ms,sqlite_catalog_median_ms=sqlite_ms,
        equivalent_json_scan_median_ms=json_ms,full_department_read_median_ms=end_to_end,
        process_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        sqlite_plan=plan,**counts),sort_keys=True))
