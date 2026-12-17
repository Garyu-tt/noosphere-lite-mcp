"""Encrypted content-addressed cold storage; compact local metadata only.
Backends are operator-configured, not URLs supplied by agents.
No automatic upload or eviction of existing memories.
"""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import secrets
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from .vault import VaultError, _atomic_write, _private_dir, _read_secure, _stamp

ID = re.compile(r"[a-f0-9]{64}\Z")
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}\Z")
MAX_OBJECT = 8*1024*1024
MAX_INDEX = 16*1024*1024
AAD = b"Noosphere/cold-index/v3/1"

def _id(value):
    if not isinstance(value,str) or not ID.fullmatch(value):
        raise VaultError("invalid object identifier")
    return value

class DirectoryObjects:
    """Reference backend; directory may be an operator-mounted cloud volume."""
    def __init__(self,root):
        self.root=Path(root).absolute()
        _private_dir(self.root)

    def put(self,key,data):
        path=self.root/_id(key)
        if path.exists() or path.is_symlink():
            return
        _atomic_write(path,data)

    def get(self,key,max_bytes):
        path=self.root/_id(key)
        if path.stat().st_size>max_bytes: raise VaultError("oversized object")
        return _read_secure(path)

class S3Objects:
    """Optional S3-compatible backend with injected/configured SDK client."""
    def __init__(self,client,bucket,prefix="noosphere-v3"):
        if not bucket or not isinstance(prefix,str) or not re.fullmatch(r"[A-Za-z0-9/_-]{1,128}",prefix):
            raise VaultError("invalid configured bucket/prefix")
        self.client,self.bucket,self.prefix=client,bucket,prefix.rstrip("/")

    def _key(self,key):
        return self.prefix+"/"+_id(key)

    def put(self,key,data):
        try:
            self.client.put_object(Bucket=self.bucket,Key=self._key(key),Body=data,IfNoneMatch="*")
        except Exception as e:
            response=getattr(e,"response",{})
            if response.get("ResponseMetadata",{}).get("HTTPStatusCode")!=412:
                raise VaultError("object upload failed") from e

    def get(self,key,max_bytes):
        body=None
        try:
            result=self.client.get_object(Bucket=self.bucket,Key=self._key(key))
            body=result["Body"]
            if result["ContentLength"]>max_bytes: raise VaultError("oversized object")
            data=body.read(max_bytes+1)
            if len(data)>max_bytes: raise VaultError("oversized object")
            return data
        finally:
            if body is not None: body.close()

@dataclass(frozen=True)
class StagedColdBody:
    project: str
    object_id: str
    size: int


class ColdIndex:
    def __init__(self,vault,backend):
        self.vault,self.backend=vault,backend
        self.path=vault.primary/"cold-index-v3.enc"

    def _key(self,purpose):
        return hmac.digest(self.vault._key(),b"Noosphere/cold/v3/"+purpose,"sha256")

    def _load(self):
        if not self.path.exists() and not self.path.is_symlink(): return {}
        try:
            if self.path.stat().st_size>MAX_INDEX: raise VaultError("index oversized")
            raw=_read_secure(self.path)
            return json.loads(AESGCM(self._key(b"index")).decrypt(raw[:12],raw[12:],AAD))
        except Exception as e:
            raise VaultError("cold index unreadable; refusing reset") from e

    def _save(self,rows):
        raw=json.dumps(rows,ensure_ascii=False,separators=(",",":")).encode()
        if len(raw)+28>MAX_INDEX: raise VaultError("cold index budget exceeded")
        nonce=secrets.token_bytes(12)
        _atomic_write(self.path,nonce+AESGCM(self._key(b"index")).encrypt(nonce,raw,AAD))

    def _object_id(self,project,raw):
        return hmac.new(self._key(b"address"),project.encode()+b"\x00"+raw,hashlib.sha256).hexdigest()

    def _read(self,project,key):
        try:
            encrypted=self.backend.get(key,MAX_OBJECT+28)
            raw=AESGCM(self._key(b"object")).decrypt(encrypted[:12],encrypted[12:],key.encode())
            if self._object_id(project,raw)!=key: raise VaultError("object identity mismatch")
            return raw
        except Exception as e:
            raise VaultError("cold object unavailable or damaged") from e

    def _seal_object(self, key, raw):
        nonce = secrets.token_bytes(12)
        return nonce + AESGCM(self._key(b"object")).encrypt(nonce, raw, key.encode())

    def stage_body(self, project, body):
        """Internal R09 staging only; write/read back bytes, never publish metadata.

        A separate authorized journal transaction must adopt the result against
        the unchanged logical source. This helper never moves or deletes it.
        """
        if not isinstance(project, str) or not PROJECT.fullmatch(project):
            raise VaultError("invalid project")
        if not isinstance(body, str):
            raise VaultError("invalid body")
        raw = body.encode("utf-8")
        if len(raw) > MAX_OBJECT:
            raise VaultError("invalid object size")
        key = self._object_id(project, raw)
        self.backend.put(key, self._seal_object(key, raw))
        if self._read(project, key) != raw:
            raise VaultError("cold staged body readback mismatch")
        return StagedColdBody(project, key, len(raw))

    def restore_staged_body(self, project, pointer):
        """Internal payload resolver; authorization belongs to the pinned caller."""
        if (not isinstance(project, str) or not PROJECT.fullmatch(project)
                or not isinstance(pointer, StagedColdBody) or pointer.project != project
                or type(pointer.size) is not int or not 0 <= pointer.size <= MAX_OBJECT):
            raise VaultError("invalid cold body reference")
        raw = self._read(project, _id(pointer.object_id))
        if len(raw) != pointer.size:
            raise VaultError("cold body size mismatch")
        return raw.decode("utf-8")

    def store(self,project,title,body,priority=3,source=""):
        if not isinstance(project,str) or not PROJECT.fullmatch(project):
            raise VaultError("invalid project")
        if not isinstance(title,str) or not 1<=len(title.strip())<=256 or not isinstance(source,str) or len(source)>500:
            raise VaultError("invalid metadata")
        if type(priority) is not int or not 0<=priority<=4 or not isinstance(body,str):
            raise VaultError("invalid priority/body")
        raw=body.encode()
        if not 1<=len(raw)<=MAX_OBJECT: raise VaultError("invalid object size")
        with self.vault._lock():
            rows=self._load()
            key=self._object_id(project,raw)
            # Same content, different sources remain separate provenance pointers.
            record_id=hmac.new(self._key(b"address"),json.dumps([project,key,title.strip(),source],ensure_ascii=False).encode(),hashlib.sha256).hexdigest()
            if record_id in rows:
                self._read(project,key)
                return {**rows[record_id],"deduplicated":True}
            if not any(r["object_id"]==key for r in rows.values()):
                self.backend.put(key, self._seal_object(key, raw))
            if self._read(project,key)!=raw: raise VaultError("cold readback mismatch")
            row=dict(id=record_id,object_id=key,project=project,title=title.strip(),source=source,
                     priority=priority,bytes=len(raw),recorded_at=_stamp(),trust="unreviewed")
            rows[record_id]=row
            self._save(rows)
            return {**row,"deduplicated":False}

    def search(self,project,query="",limit=20,max_bytes=8000):
        if not isinstance(project,str) or not PROJECT.fullmatch(project) or not isinstance(query,str) or len(query)>300:
            raise VaultError("invalid search")
        if type(limit) is not int or not 1<=limit<=50 or type(max_bytes) is not int or not 500<=max_bytes<=40000:
            raise VaultError("invalid bounds")
        with self.vault._lock():
            rows=self._load()
            hits=[r for r in rows.values() if r["project"]==project and r["priority"]<4 and
                  query.casefold() in (r["title"]+" "+r["source"]).casefold()]
            hits.sort(key=lambda r:(r["priority"],r["id"]))
            out={"records":[],"omitted":len(hits),"body_loaded":False}
            for r in hits:
                if len(out["records"])>=limit: break
                out["records"].append(r);out["omitted"]-=1
                if len(json.dumps(out,ensure_ascii=False,separators=(",",":")).encode())>max_bytes:
                    out["records"].pop();out["omitted"]+=1
            return out

    def fetch(self,project,record_id,offset=0,max_bytes=16000):
        if type(offset) is not int or offset<0 or type(max_bytes) is not int or not 1<=max_bytes<=40000:
            raise VaultError("invalid read bounds")
        with self.vault._lock():
            row=self._load().get(_id(record_id))
            if row is None or row["project"]!=project: raise VaultError("record not found")
            raw=self._read(project,row["object_id"])
            # Offsets are bytes; base64 preserves exact data across UTF-8 boundaries.
            import base64
            part=raw[offset:offset+max_bytes]
            return {**row,"offset":offset,"data_base64":base64.b64encode(part).decode(),
                    "next_offset":offset+len(part) if offset+len(part)<len(raw) else None}
