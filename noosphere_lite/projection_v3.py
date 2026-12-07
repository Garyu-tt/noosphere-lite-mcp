"""Owner-local, bounded GPU projection of one encrypted Noosphere journal."""
from .vault import VaultError
import heapq

MAX_NODES = 10000
MAX_LINKS = 40000

def project(vault, limit=2000, query="", include_stale=True):
    if type(limit) is not int or not 1<=limit<=MAX_NODES:
        raise VaultError("projection node limit out of range")
    if not isinstance(query,str) or len(query)>300 or type(include_stale) is not bool:
        raise VaultError("invalid projection filter")
    state=vault._snapshot()
    q=query.casefold().strip()
    def allowed(n):
        kind=str(n.get("kind",""))
        return (not n.get("archived") and not kind.startswith("evidence_") and kind!="git_anchor"
                and (include_stale or n.get("status")!="stale")
                and (not q or q in (n["title"]+" "+" ".join(n.get("tags",[]))).casefold()))
    candidates=(n for n in state.nodes.values() if allowed(n))
    chosen=heapq.nsmallest(limit+1,candidates,key=lambda n:n["id"])
    truncated=len(chosen)>limit
    nodes=[{k:n.get(k) for k in ("id","title","kind","status","updated")} for n in chosen[:limit]]
    ids={n["id"] for n in nodes}
    edges=heapq.nsmallest(MAX_LINKS+1,(key for key in state.links if key[0] in ids and key[1] in ids))
    return {"schema":"noosphere.graph.v3","revision":state.seq,"truth_guaranteed":False,
            "truncated":truncated or len(edges)>MAX_LINKS,
            "nodes":nodes,"links":[{"source":a,"target":b,"relation":rel} for a,b,rel in edges[:MAX_LINKS]]}
