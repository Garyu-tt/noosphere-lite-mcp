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
MAX_TASKS = 8
MAX_TASK_BYTES = 64 * 1024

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

    def _prune(self, state, now):
        def prune(d):
            d["short"] = [x for x in d["short"] if x["expires"] > now]
            ids = {x["id"] for x in d["short"]}
            d["focus"] = [i for i in d["focus"] if i in ids]

        for desktop in state.values():
            prune(desktop)
            tasks = desktop.get("tasks", {})
            for key, task in list(tasks.items()):
                prune(task)
                if not task["short"]:
                    del tasks[key]

    @staticmethod
    def _scope(desktop, task, create=False):
        if task is None:
            return desktop
        if not isinstance(task, str) or not AGENT.fullmatch(task):
            raise VaultError("invalid task ID")
        empty = {"short": [], "focus": []}
        tasks = desktop.setdefault("tasks", {})
        if task not in tasks and create:
            if len(tasks) >= MAX_TASKS:
                raise VaultError("task workspace capacity reached")
            tasks[task] = empty
        return tasks.get(task, empty)

    def _get(self,state,passport):
        digest=self._hash(passport)
        for agent,d in state.items():
            if d["credential"] and hmac.compare_digest(d["credential"],digest):
                return agent,d
        raise VaultError("unknown or revoked passport")

    def provision(self,agent,rotate=False):
        if not isinstance(agent,str) or not AGENT.fullmatch(agent): raise VaultError("invalid agent ID")
        with self.vault._lock():
            state=self._load(); self._prune(state, self.clock())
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

    def remember(self, passport, text, ttl=600, task=None):
        if not isinstance(text,str) or not 1<=len(text.encode())<=4096 or type(ttl) is not int or not 1<=ttl<=86400:
            raise VaultError("invalid temporary memory or TTL")
        with self.vault._lock():
            state = self._load()
            now = self.clock()
            self._prune(state, now)
            _, desktop = self._get(state, passport)
            d = self._scope(desktop, task, create=True)
            i = hashlib.sha256(text.encode()).hexdigest()
            entries = [x for x in d["short"] if x["id"] != i]
            entries.append({"id": i, "text": text, "expires": now + ttl})
            if task is None:
                d["short"] = entries[-32:]
            else:
                protected = set(d["focus"]) | {i}
                while len(entries) > 32 or sum(len(x["text"].encode()) for x in entries) > MAX_TASK_BYTES:
                    victim = next((j for j, x in enumerate(entries) if x["id"] not in protected), None)
                    if victim is None:
                        raise VaultError("task memory budget exceeded")
                    entries.pop(victim)
                d["short"] = entries
            self._prune(state, now)
            self._save(state)
            return {"id": i}

    def focus(self, passport, ids, task=None):
        with self.vault._lock():
            state = self._load()
            self._prune(state, self.clock())
            _, desktop = self._get(state, passport)
            d = self._scope(desktop, task)
            available = {x["id"] for x in d["short"]}
            if not isinstance(ids,list) or len(ids)>8 or any(not isinstance(i,str) or i not in available for i in ids):
                raise VaultError("invalid desktop references")
            d["focus"] = list(dict.fromkeys(ids))
            self._save(state)
            return {"working": d["focus"]}

    def view(self, passport, task=None):
        return self._view(passport, task, persist_pruning=False)

    def _view(self, passport, task, *, persist_pruning):
        with self.vault._lock():
            state = self._load()
            self._prune(state, self.clock())
            agent, desktop = self._get(state, passport)
            d = self._scope(desktop, task)
            if persist_pruning:
                self._save(state)
            result = {"agent": agent, "short": d["short"], "working": d["focus"]}
            if task is not None:
                result["task"] = task
            return result

    def clear(self, passport, task=None):
        with self.vault._lock():
            state = self._load()
            _, desktop = self._get(state, passport)
            if task is None:
                desktop["short"] = []
                desktop["focus"] = []
            else:
                self._scope(desktop, task)
                desktop["tasks"].pop(task, None)
            self._save(state)
            return {"cleared": True}

    def proposal(self,passport,entry_id,project,title,kind="observation", task=None):
        """Read-only proposal, never silently commits or upgrades trust."""
        if not isinstance(project,str) or not AGENT.fullmatch(project) or not isinstance(title,str) or not 1<=len(title.strip())<=256 or kind not in ("observation","note","skill"):
            raise VaultError("invalid consolidation proposal")
        d=self._view(passport, task, persist_pruning=False)
        entry=next((x for x in d["short"] if x["id"]==entry_id),None)
        if entry is None: raise VaultError("temporary entry missing")
        result = {"schema":"desktop-consolidation-v1","agent":d["agent"],"entry_id":entry_id,
                "title":title.strip(),"body":entry["text"],"kind":kind,"tags":["project:"+project],
                "source":"desktop:"+d["agent"]+":"+entry_id,"trust":"unreviewed","requires_owner_review":True}
        if task is not None:
            result["task"] = task
            result["source"] = f"desktop:{d['agent']}:{task}:{entry_id}"
        return result
