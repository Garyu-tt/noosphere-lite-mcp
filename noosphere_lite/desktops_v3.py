"""Owner-provisioned persistent desktops. Short-lived data is not journaled.
Single primary encrypted atomic state; loss of that disk loses desktops only.
MCP stdio owner boundary remains unchanged; no multi-tenant vault ACL.
"""
from __future__ import annotations
import hashlib
import hmac
import json
import re
import secrets
import time
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from .vault import VaultError, _atomic_write, _read_secure, _stamp

AGENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
AAD = b"Noosphere/desktop/v3/1"
MAX_STATE = 20 * 1024 * 1024

class PersistentDesktops:
    def __init__(self, vault, clock=time.time):
        self.vault, self.clock = vault, clock
        self.path = vault.primary / "desktops-v3.enc"

    def _key(self):
        return hmac.digest(self.vault._key(), AAD, "sha256")

    def _load(self):
        if not self.path.exists() and not self.path.is_symlink(): return {}
        try:
            if self.path.stat().st_size > MAX_STATE: raise VaultError("desktop state too large")
            raw = _read_secure(self.path)
            return json.loads(AESGCM(self._key()).decrypt(raw[:12], raw[12:], AAD))
        except Exception as e:
            raise VaultError("desktop state unreadable; refusing reset") from e

    def _save(self, state):
        raw = json.dumps(state, ensure_ascii=False, separators=(",",":")).encode()
        if len(raw)+28 > MAX_STATE: raise VaultError("desktop storage budget exceeded")
        nonce = secrets.token_bytes(12)
        _atomic_write(self.path, nonce+AESGCM(self._key()).encrypt(nonce,raw,AAD))

    @staticmethod
    def _hash(passport):
        if not isinstance(passport,str) or not 32<=len(passport)<=128:
            raise VaultError("invalid passport")
        return hashlib.sha256(passport.encode()).hexdigest()

    def _prune(self, state):
        now=self.clock()
        for d in state.values():
            d["short"]=[x for x in d["short"] if x["expires"]>now]
            ids={x["id"] for x in d["short"]}
            d["focus"]=[i for i in d["focus"] if i in ids]

    def _get(self,state,passport):
        digest=self._hash(passport)
        for agent,d in state.items():
            if d["credential"] and hmac.compare_digest(d["credential"],digest):
                return agent,d
        raise VaultError("unknown or revoked passport")

    def provision(self,agent,rotate=False):
        if not isinstance(agent,str) or not AGENT.fullmatch(agent): raise VaultError("invalid agent ID")
        with self.vault._lock():
            state=self._load(); self._prune(state)
            if agent in state and not rotate: raise VaultError("agent exists; explicit rotation required")
            if agent not in state and len(state)>=128: raise VaultError("agent capacity reached")
            token=secrets.token_urlsafe(32)
            d=state.setdefault(agent,{"short":[],"focus":[]})
            d["credential"]=self._hash(token)
            self._save(state)
            return {"agent":agent,"passport":token}

    def revoke(self,agent):
        with self.vault._lock():
            state=self._load()
            if agent not in state: raise VaultError("unknown agent")
            state[agent]={"credential":None,"short":[],"focus":[]}
            self._save(state)
            return {"revoked":True}

    def remember(self,passport,text,ttl=600):
        if not isinstance(text,str) or not 1<=len(text.encode())<=4096 or type(ttl) is not int or not 1<=ttl<=86400:
            raise VaultError("invalid temporary memory or TTL")
        with self.vault._lock():
            state=self._load(); self._prune(state); _,d=self._get(state,passport)
            i=hashlib.sha256(text.encode()).hexdigest()
            d["short"]=[x for x in d["short"] if x["id"]!=i]+[{"id":i,"text":text,"expires":self.clock()+ttl}]
            d["short"]=d["short"][-32:]
            self._prune(state); self._save(state)
            return {"id":i}

    def focus(self,passport,ids):
        with self.vault._lock():
            state=self._load(); self._prune(state); _,d=self._get(state,passport)
            if not isinstance(ids,list) or len(ids)>8 or any(not isinstance(i,str) or i not in {x["id"] for x in d["short"]} for i in ids):
                raise VaultError("invalid desktop references")
            d["focus"]=list(dict.fromkeys(ids)); self._save(state)
            return {"working":d["focus"]}

    def view(self,passport):
        with self.vault._lock():
            state=self._load(); self._prune(state); agent,d=self._get(state,passport)
            self._save(state)
            return {"agent":agent,"short":d["short"],"working":d["focus"]}

    def clear(self,passport):
        with self.vault._lock():
            state=self._load(); _,d=self._get(state,passport)
            d["short"]=[]; d["focus"]=[]; self._save(state)
            return {"cleared":True}

    def proposal(self,passport,entry_id,project,title,kind="observation"):
        """Read-only proposal, never silently commits or upgrades trust."""
        if not isinstance(project,str) or not AGENT.fullmatch(project) or not isinstance(title,str) or not 1<=len(title.strip())<=256 or kind not in ("observation","note","skill"):
            raise VaultError("invalid consolidation proposal")
        d=self.view(passport)
        entry=next((x for x in d["short"] if x["id"]==entry_id),None)
        if entry is None: raise VaultError("temporary entry missing")
        return {"schema":"desktop-consolidation-v1","agent":d["agent"],"entry_id":entry_id,
                "title":title.strip(),"body":entry["text"],"kind":kind,"tags":["project:"+project],
                "source":"desktop:"+d["agent"]+":"+entry_id,"trust":"unreviewed","requires_owner_review":True}
