"""Bounded deterministic associative recall; layout coordinates are never memory truth."""
from collections import defaultdict
from .projection_v3 import project
from .vault import VaultError

WEIGHTS={"derived_from":0.85,"supports":0.8,"related":0.55,"blocks":0.45}

def activate(vault, seed_id, depth=3, limit=30):
    if not isinstance(seed_id,str) or type(depth) is not int or not 0<=depth<=5 or type(limit) is not int or not 1<=limit<=100:
        raise VaultError("invalid activation bounds")
    # One coherent snapshot; bounded graph, no writes or automatic evidence promotion.
    data=project(vault,limit=10000)
    nodes={n["id"]:n for n in data["nodes"] if n["status"]!="stale"}
    if seed_id not in nodes:
        raise VaultError("seed unavailable in current projection")
    adj=defaultdict(list)
    for edge in data["links"]:
        a,b=edge["source"],edge["target"]
        if a not in nodes or b not in nodes:
            continue
        weight=WEIGHTS.get(edge["relation"],0.35)
        adj[a].append((b,weight))
        adj[b].append((a,weight*0.8))
    best={seed_id:1.0}
    frontier=best.copy()
    for _ in range(depth):
        nxt={}
        for src,score in frontier.items():
            for dst,weight in adj[src]:
                value=score*weight
                if value>best.get(dst,0):
                    best[dst]=value
                    nxt[dst]=value
        frontier=nxt
        if not frontier:break
    order=sorted(best,key=lambda n:(-best[n],n))[:limit]
    return {"revision":data["revision"],"partial":data["truncated"],"truth_guaranteed":False,
            "matches":[{"id":i,"title":nodes[i]["title"],"activation":round(best[i],6)} for i in order]}
