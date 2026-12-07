"""Bounded associative recall independent of the GPU projection."""
from collections import defaultdict
from .vault import VaultError

WEIGHTS={"derived_from":0.85,"supports":0.8,"related":0.55,"blocks":0.45}
MAX_TRANSITIONS=100000
MAX_FOCUS_LINKS=4000

def eligible(n):
    kind=str(n.get("kind",""))
    return not n.get("archived") and n.get("status")!="stale" and not kind.startswith("evidence_") and kind!="git_anchor"

def recall(state, seed_id, depth, limit):
    if not isinstance(seed_id,str) or type(depth) is not int or not 0<=depth<=5 or type(limit) is not int or not 1<=limit<=100:
        raise VaultError("invalid activation bounds")
    if seed_id not in state.nodes or not eligible(state.nodes[seed_id]):
        raise VaultError("seed unavailable in current memory")
    adj=defaultdict(list)
    for a,b,rel in sorted(state.links):
        if a not in state.nodes or b not in state.nodes or not eligible(state.nodes[a]) or not eligible(state.nodes[b]):
            continue
        w=WEIGHTS.get(rel,0.35)
        adj[a].append((b,w,rel,False))
        adj[b].append((a,w*0.8,rel,True))
    # Keep best score at each exact hop count, not just best overall:
    # a weaker shorter path may reach nodes a stronger longer path cannot.
    best={seed_id:(1.0,())}
    frontier=best.copy()
    transitions=0
    partial=False
    for _ in range(depth):
        nxt={}
        for src,(score,path) in sorted(frontier.items()):
            for dst,w,rel,reverse in adj[src]:
                if transitions>=MAX_TRANSITIONS:
                    partial=True
                    break
                transitions+=1
                value=score*w
                route=path+((src,dst,rel,reverse),)
                if dst not in nxt or value>nxt[dst][0]:
                    nxt[dst]=(value,route)
            if partial:break
        for dst,entry in nxt.items():
            if dst not in best or entry[0]>best[dst][0]:
                best[dst]=entry
        frontier=nxt
        if partial or not frontier:break
    order=sorted(best,key=lambda n:(-best[n][0],n))[:limit]
    return {"revision":state.seq,"partial":partial or len(best)>limit,"truth_guaranteed":False,
            "transitions":transitions,"matches":[{"id":i,"title":state.nodes[i]["title"],"activation":round(best[i][0],6),
              "path":[{"from":a,"to":b,"relation":rel,"reverse":rev} for a,b,rel,rev in best[i][1]]} for i in order]}

def activate(vault, seed_id, depth=3, limit=30):
    return recall(vault._snapshot(),seed_id,depth,limit)

def focus(vault, seed_id, depth=3, limit=30):
    state=vault._snapshot()
    result=recall(state,seed_id,depth,limit)
    ids={m["id"] for m in result["matches"]}
    # Include all explanation path nodes even if their rank is outside top-k.
    for m in result["matches"]:
        for step in m["path"]:
            ids.update((step["from"],step["to"]))
    scores={m["id"]:m["activation"] for m in result["matches"]}
    nodes=[dict({k:state.nodes[i].get(k) for k in ("id","title","kind","status","updated")},
                activation=scores.get(i,0.0)) for i in sorted(ids)]
    links=[]
    for a,b,rel in sorted(state.links):
        if a in ids and b in ids:
            if len(links)==MAX_FOCUS_LINKS:
                result["partial"]=True
                break
            links.append({"source":a,"target":b,"relation":rel})
    return {"schema":"noosphere.graph.v3","revision":state.seq,"truth_guaranteed":False,
            "truncated":result["partial"],"seed":seed_id,"nodes":nodes,"links":links,"recall":result}
