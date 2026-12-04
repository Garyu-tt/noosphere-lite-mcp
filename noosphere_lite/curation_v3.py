"""V3 priority-first curation and agent desktops over encrypted NLV1."""
from __future__ import annotations
import hashlib
import json
import secrets
import time
from collections import OrderedDict
from datetime import datetime, timezone
from threading import RLock
from .vault import VaultError, _stamp, _words
from .briefing import _validity

PROTECTED = {"invariant", "negative", "decision"}
NOISE = {"telemetry", "log", "heartbeat", "checkpoint", "event", "trace"}
KNOWN = {"fact", "skill", "experiment", "open_loop", "observation"} | PROTECTED
SYSTEMS = {"semantic", "episodic", "procedural", "metamemory"}

def fingerprint(n):
    fields = {k:n.get(k) for k in ("title","body","kind","source","tags","valid_from","valid_to","observed_at")}
    return hashlib.sha256(json.dumps(fields,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def eligible(n):
    k=n.get("kind","")
    return not n.get("archived") and not k.startswith("evidence_") and k!="git_anchor"

def systems(n):
    k=n.get("kind")
    s={"episodic"}
    if k in KNOWN-{"skill","open_loop"}: s.add("semantic")
    if k in {"skill","invariant"}: s.add("procedural")
    if k in PROTECTED or k=="open_loop": s.add("metamemory")
    return sorted(s)

def priority(n):
    if n.get("kind") in PROTECTED: return 0
    m=n.get("curation",{})
    if m.get("fingerprint")==fingerprint(n): return m["priority"]
    return 4 if n.get("kind") in NOISE else 2 if n.get("kind") in KNOWN else 3

def apply_event(nodes,e):
    n=nodes.get(e["id"])
    if not n or not eligible(n) or e["fingerprint"]!=fingerprint(n):
        raise VaultError("curation source changed or unavailable")
    if e["op"]=="curation_priority":
        p=e["priority"]
        if type(p) is not int or not 0<=p<=4 or (n.get("kind") in PROTECTED and p!=0):
            raise VaultError("invalid or protected priority")
        nodes[e["id"]]=dict(n,curation={"priority":p,"fingerprint":e["fingerprint"],"reason":e["reason"],"at":e["at"]})
    elif e["op"]=="curation_extract":
        m=n.get("curation",{}); x=e["extract"]
        if (m.get("fingerprint")!=e["fingerprint"] or m.get("priority") not in (3,4)
            or n.get("kind") in PROTECTED or n.get("status","current")!="current"
            or not isinstance(x,str) or not 1<=len(x)<=2000 or not x.strip()
            or x not in n["body"] or len(x)>=len(n["body"])):
            raise VaultError("explicit P3/P4 mark and shorter exact extract required")
        nodes[e["id"]]=dict(n,curation={**m,"extract":x,"extracted_at":e["at"]})
    else: raise VaultError("unknown curation event")

def size(x):
    return len(json.dumps(x,ensure_ascii=False,separators=(",",":")).encode())

class Curator:
    def __init__(self,vault,git_guard=None):
        self.vault,self.git_guard=vault,git_guard

    def inspect(self,memory_id):
        n=self.vault.read(memory_id)
        if not eligible(n): raise VaultError("reserved evidence record")
        d=fingerprint(n)
        return dict(id=memory_id,fingerprint=d,priority=priority(n),
                    explicit=n.get("curation",{}).get("fingerprint")==d,
                    systems=systems(n),protected=n.get("kind") in PROTECTED)

    def mark(self,memory_id,level,reason,expected_fingerprint):
        if not isinstance(reason,str) or not 1<=len(reason.strip())<=512:
            raise VaultError("reason required (1..512 chars)")
        def event(state):
            e=dict(op="curation_priority",id=memory_id,priority=level,reason=reason.strip(),fingerprint=expected_fingerprint,at=_stamp())
            apply_event(dict(state.nodes),e)
            return e
        self.vault._append(event)
        return self.inspect(memory_id)

    def compress(self,memory_id,extract,expected_fingerprint):
        def event(state):
            e=dict(op="curation_extract",id=memory_id,extract=extract,fingerprint=expected_fingerprint,at=_stamp())
            apply_event(dict(state.nodes),e)
            return e
        self.vault._append(event)
        return self.inspect(memory_id)

    def context(self,query,project,max_bytes=8000,system=None):
        if type(max_bytes) is not int or not 500<=max_bytes<=40000:
            raise VaultError("max_bytes must be 500..40000")
        if not isinstance(query,str) or len(query)>300 or not isinstance(project,str) or not 1<=len(project)<=48:
            raise VaultError("invalid query/project")
        if system is not None and system not in SYSTEMS: raise VaultError("invalid memory system")
        state=self.vault._snapshot(); now=datetime.now(timezone.utc); terms=_words(query)
        candidates=[]
        for n in state.nodes.values():
            if not eligible(n) or n.get("status","current")!="current": continue
            if "project:"+project not in n.get("tags",[]): continue
            if _validity(n,now,False)!="eligible": continue
            p=priority(n)
            if p==4 or (system and system not in systems(n)): continue
            score=len(terms&_words(n["title"]))*5+len(terms&_words(n["body"]))
            if terms and not score and p!=0: continue
            candidates.append((p,-score,n["id"],n))
        candidates.sort(key=lambda t:t[:3])
        out={"mode":"curated_unreviewed","project":project,"records":[],"omitted":len(candidates),"truth_guaranteed":False}
        seen=set()
        for p,_,i,n in candidates:
            if len(out["records"])>=50: break
            if self.git_guard and self.git_guard.status(i)["status"]=="stale_needs_review": continue
            d=fingerprint(n)
            if d in seen: continue
            m=n.get("curation",{})
            x=m.get("extract") if p==3 and m.get("fingerprint")==d else None
            row=dict(id=i,title=n["title"],text=x or n["body"],priority=p,systems=systems(n),source=n.get("source",""),excerpt=bool(x),trust="unreviewed")
            out["records"].append(row); out["omitted"]-=1
            if size(out)>max_bytes:
                out["records"].pop(); out["omitted"]+=1
                continue
            seen.add(d)
        return out

class AgentDesktops:
    """Process-local passports; no cross-process identity or OS security boundary.
    Bounded TTL short-term buffer; independent active work references.
    No implicit promotion of temporary material to durable knowledge.
    """
    def __init__(self,clock=time.monotonic):
        self.clock=clock; self.lock=RLock(); self.sessions={}

    def _expire(self):
        now=self.clock()
        for key,d in list(self.sessions.items()):
            if d["expires"]<=now: del self.sessions[key]

    def _get(self,passport):
        self._expire()
        d=self.sessions.get(passport)
        if d is None: raise VaultError("unknown or expired passport")
        return d

    def open(self,agent,ttl=3600):
        if not isinstance(agent,str) or not 1<=len(agent)<=128 or type(ttl) is not int or not 60<=ttl<=86400:
            raise VaultError("invalid agent or passport TTL")
        with self.lock:
            self._expire()
            if len(self.sessions)>=128: raise VaultError("desktop capacity reached")
            token=secrets.token_urlsafe(32)
            self.sessions[token]=dict(agent=agent,expires=self.clock()+ttl,short=OrderedDict(),working=[])
            return {"passport":token,"agent":agent,"ttl_seconds":ttl}

    def remember(self,passport,text,ttl=600):
        if not isinstance(text,str) or not 1<=len(text.encode())<=4096 or type(ttl) is not int or not 1<=ttl<=3600:
            raise VaultError("invalid temporary memory or TTL")
        with self.lock:
            d=self._get(passport); self._prune(d)
            i=hashlib.sha256(text.encode()).hexdigest()
            d["short"].pop(i,None)
            d["short"][i]=(text,min(d["expires"],self.clock()+ttl))
            while len(d["short"])>32: d["short"].popitem(last=False)
            return {"id":i}

    def _prune(self,d):
        for i,(_,expiry) in list(d["short"].items()):
            if expiry<=self.clock(): del d["short"][i]
        d["working"]=[i for i in d["working"] if i in d["short"]]

    def focus(self,passport,ids):
        with self.lock:
            d=self._get(passport); self._prune(d)
            if not isinstance(ids,list) or len(ids)>8 or any(not isinstance(i,str) or i not in d["short"] for i in ids):
                raise VaultError("working references must belong to this desktop (max 8)")
            d["working"]=list(dict.fromkeys(ids))
            return {"working":d["working"][:]}

    def view(self,passport):
        with self.lock:
            d=self._get(passport); self._prune(d)
            return {"agent":d["agent"],"short":[{"id":i,"text":v[0]} for i,v in d["short"].items()],"working":d["working"][:]}

    def clear(self,passport):
        with self.lock:
            d=self._get(passport); d["short"].clear(); d["working"].clear()
            return {"cleared":True}
