#!/usr/bin/env python3
"""Publish approved synthetic native proposals through the existing memory API.

No model client, private-memory search, new knowledge database or direct SQL is
used. Native export/ack writes have durable one-attempt admission. Only the
existing backend's documented deterministic ingest is recoverable by repeating
the exact same source/title/content/metadata tuple. Context is a short-lived,
scoped cache of already published, independently reviewed proposals, not facts.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import copy
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import secrets
import stat
import sys
import tempfile
import time
from pathlib import Path


ROOT_UID = 0
AUTHORITY = "openrouter"
MEMORY_MODULE = Path("/srv/mirbi/memory/homes/mirbi/mirbi-infra/memory_store.py")
UNIFIED_MODULE = Path("/srv/mirbi/memory/homes/mirbi/.cache/servitor-lab/unified_knowledge.py")
LOGICAL_DATABASE = "/home/mirbi/.cache/servitor-lab/state/noosphere/knowledge.sqlite3"
DATABASE = Path("/srv/mirbi/memory/homes/mirbi/.cache/servitor-lab/state/noosphere/knowledge.sqlite3")
OBJECTS = Path("/srv/mirbi/memory/objects")
MAX_STATE = 4_000_000
MAX_RECORDS = 1024
MAX_TEXT = 16000
MAX_ENTRIES = 8
TTL = 120
DEADLINE = 38
TRUST = "independently_reviewed_proposal"
INSTANCE = re.compile(r"[a-z][a-z0-9_]{0,40}\Z")
MISSION = re.compile(r"mi_[a-f0-9]{24}\Z")
PROPOSAL = re.compile(r"np_[a-f0-9]{24}\Z")
EXPORT = re.compile(r"nx_[a-f0-9]{24}\Z")
SHA = re.compile(r"[a-f0-9]{64}\Z")
BACKEND_REF = re.compile(r"noosphere:unified_docs:([1-9][0-9]{0,18})\Z")
SECRET_SHAPE = re.compile(r"(?:\bsk-[A-Za-z0-9_-]{16,}|\bxox[baprs]-[A-Za-z0-9-]{10,}"
                          r"|\bAIza[0-9A-Za-z_-]{20,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)")


class PublicationBlocked(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(value, code):
    if not value:
        raise PublicationBlocked(code)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(value.encode() if type(value) is str else value).hexdigest()


def pairs(values):
    result = {}
    for key, value in values:
        require(key not in result, "invalid_state")
        result[key] = value
    return result


def decode(raw):
    try:
        return json.loads(raw, object_pairs_hook=pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except Exception:
        raise PublicationBlocked("invalid_state") from None


def directory(path):
    require(path.is_absolute() and path.resolve() == path and not path.is_symlink(), "unsafe_path")
    info = path.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == ROOT_UID
            and not info.st_mode & 0o077, "unsafe_directory")


def read(path, *, private=True, maximum=MAX_STATE, owners=None):
    require(path.is_absolute() and path.resolve() == path, "unsafe_path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_uid in (owners if owners is not None else {ROOT_UID})
                and not info.st_mode & (0o077 if private else 0o022)
                and info.st_size <= maximum, "unsafe_file")
        raw = handle.read(maximum + 1)
    require(len(raw) <= maximum, "unsafe_file")
    return raw


def atomic(path, value):
    directory(path.parent)
    if path.exists() or path.is_symlink():
        read(path)
    raw = canonical(value) + b"\n"
    require(len(raw) <= MAX_STATE, "state_capacity")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".publication-", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            os.fchmod(handle.fileno(), 0o600)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def operator_root(root):
    require(os.geteuid() == ROOT_UID and root.is_absolute() and root.resolve() == root,
            "operator_required")
    info = root.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == ROOT_UID
            and not info.st_mode & 0o022, "operator_required")
    return root


def backend_contract():
    """Inspect trusted existing source and paths, without importing or opening DB."""
    memory = read(MEMORY_MODULE, private=False, maximum=65536, owners={ROOT_UID, 1000})
    unified = read(UNIFIED_MODULE, private=False, maximum=200000, owners={ROOT_UID, 1000})
    defaults = {}
    for node in ast.parse(unified).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name, value = node.targets[0].id, node.value
            if name in {"DB", "OBJECTS"}:
                require(isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                        and value.func.id == "Path" and len(value.args) == 1, "backend_contract_changed")
                get = value.args[0]
                require(isinstance(get, ast.Call) and ast.unparse(get.func) == "os.environ.get"
                        and len(get.args) == 2 and all(isinstance(a, ast.Constant)
                        and type(a.value) is str for a in get.args), "backend_contract_changed")
                defaults[name] = [a.value for a in get.args]
    require(defaults == {"DB": ["UNIFIED_NOOSPHERE_DB", LOGICAL_DATABASE],
                         "OBJECTS": ["UNIFIED_NOOSPHERE_OBJECTS", str(OBJECTS)]},
            "backend_contract_changed")
    require(DATABASE.resolve() == DATABASE and DATABASE.is_file()
            and OBJECTS.resolve() == OBJECTS and OBJECTS.is_dir(), "existing_backend_required")
    return {"memory_module_sha256": sha(memory), "unified_module_sha256": sha(unified),
            "database": str(DATABASE), "objects": str(OBJECTS)}


def load_module(name, path, raw):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    exec(compile(raw, str(path), "exec"), module.__dict__)
    return module


def existing_backend_owner():
    # These are observed existing backend paths and a fixed service identity,
    # never arguments supplied by a model, proposal, state field or CLI flag.
    for path, is_directory in ((DATABASE, False), (DATABASE.parent, True), (OBJECTS, True)):
        require(path.resolve() == path and not path.is_symlink(), "backend_identity_invalid")
        info = path.stat()
        require((stat.S_ISDIR(info.st_mode) if is_directory else stat.S_ISREG(info.st_mode))
                and info.st_uid == 1000 and info.st_gid == 1000, "backend_identity_invalid")


@contextlib.contextmanager
def backend_owner():
    require(os.geteuid() == 0, "backend_identity_invalid")
    existing_backend_owner()
    original_uid, original_gid, original_groups = os.geteuid(), os.getegid(), os.getgroups()
    try:
        os.setgroups([])
        os.setegid(1000)
        os.seteuid(1000)
        require(os.geteuid() == 1000 and os.getegid() == 1000 and os.getgroups() == [],
                "backend_identity_invalid")
        yield
    finally:
        # Restore root before touching the private workflow state or HMAC key.
        # The existing backend creates its own objects/WAL as its normal owner.
        try:
            os.seteuid(original_uid)
            os.setegid(original_gid)
            os.setgroups(original_groups)
            require(os.geteuid() == original_uid and os.getegid() == original_gid
                    and os.getgroups() == original_groups, "backend_identity_restore_failed")
        except Exception:
            raise PublicationBlocked("backend_identity_restore_failed") from None


class BackendAPI:
    def __init__(self, module):
        self.module = module

    def ingest(self, title, content, source, metadata):
        with backend_owner():
            return self.module.ingest(title, content, source, metadata)

    def get(self, identifier):
        with backend_owner():
            return self.module.get(identifier)


def backend(expected):
    require(backend_contract() == expected, "backend_contract_changed")
    unified_raw = read(UNIFIED_MODULE, private=False, maximum=200000, owners={ROOT_UID, 1000})
    memory_raw = read(MEMORY_MODULE, private=False, maximum=65536, owners={ROOT_UID, 1000})
    require(sha(unified_raw) == expected["unified_module_sha256"]
            and sha(memory_raw) == expected["memory_module_sha256"], "backend_contract_changed")
    for name, approved in (("UNIFIED_NOOSPHERE_DB", str(DATABASE)),
                           ("UNIFIED_NOOSPHERE_OBJECTS", str(OBJECTS))):
        existing = os.environ.get(name)
        require(existing is None or existing == approved or
                name == "UNIFIED_NOOSPHERE_DB" and existing == LOGICAL_DATABASE,
                "backend_override_rejected")
        os.environ[name] = approved
    # ProtectHome=yes may hide the logical /home alias. Use the already observed
    # canonical source and documented DB environment override, never a new DB.
    unified = load_module("unified_knowledge", UNIFIED_MODULE, unified_raw)
    memory = load_module("_opendot_existing_memory_api", MEMORY_MODULE, memory_raw)
    require(memory.U is unified and unified.DB == DATABASE and unified.OBJECTS == OBJECTS
            and callable(memory.ingest) and callable(memory.get), "backend_contract_changed")
    return BackendAPI(memory)


def control_client(root):
    path = Path(__file__).resolve().with_name("coordination.py")
    module = load_module("_opendot_publication_coordination", path,
                        read(path, private=False, maximum=100000))
    return module.Client(root / "lifecycle/coordinator", timeout=4)


def coordinator_config(root):
    value = decode(read(root / "lifecycle/coordinator/config.json"))
    require(type(value) is dict and value.get("schema_version") == 1
            and type(value.get("owner_user_id")) is str
            and re.fullmatch(r"[UW][A-Z0-9]{2,32}", value["owner_user_id"])
            and type(value.get("providers")) is list
            and all(type(x) is str and INSTANCE.fullmatch(x) for x in value["providers"]),
            "invalid_configuration")
    return value


def empty_context(owner, now, current=""):
    return {"schema_version": 1, "owner_user_id": owner, "active_mission_id": current,
            "checked_at": int(now), "expires_at": int(now) + TTL, "entries": []}


def prepare(root):
    root = operator_root(root)
    config = coordinator_config(root)
    contract = backend_contract()
    target = root / "lifecycle/shared-knowledge"
    target.mkdir(mode=0o700, exist_ok=True)
    directory(target)
    path = target / "state.json"
    expected = {"schema_version": 1, "owner_user_id": config["owner_user_id"],
                "backend": contract, "records": {}}
    if path.exists():
        state = decode(read(path))
        require(state.get("schema_version") == 1 and state.get("owner_user_id") == expected["owner_user_id"]
                and state.get("backend") == contract, "configuration_changed")
    else:
        atomic(path, expected)
    if not (target / "context.json").exists():
        atomic(target / "context.json", empty_context(config["owner_user_id"], time.time()))
    return {"status": "knowledge_bridge_prepared", "backend_created": False,
            "generation_requests": 0, "publication_requests": 0}


def source_valid(source, mission, instance, now):
    part = mission["participants"].get(instance)
    return (type(source) is dict and part is not None
            and source.get("instance_id") == instance and source.get("agent_id") == part.get("agent_id")
            and source.get("kind") == "native_message" and source.get("data_class") == "synthetic"
            and source.get("mission_id") == mission["id"]
            and type(source.get("native_job_id")) is str and 1 <= len(source["native_job_id"]) <= 120
            and type(source.get("source_id")) is str and 1 <= len(source["source_id"]) <= 120
            and type(source.get("sha256")) is str and SHA.fullmatch(source["sha256"])
            and type(source.get("observed_at")) is int
            and mission["created_at"] <= source["observed_at"] <= now)


def approved_proposal(mission, pid, owner, now, *, statuses):
    require(type(mission) is dict and mission.get("owner_user_id") == owner
            and mission.get("status") == "active"
            and type(mission.get("id")) is str and MISSION.fullmatch(mission["id"])
            and type(mission.get("participants")) is dict and type(mission.get("collections")) is dict,
            "mission_scope_revoked")
    proposal = mission.get("proposals", {}).get(pid)
    require(type(proposal) is dict and proposal.get("id") == pid and PROPOSAL.fullmatch(pid)
            and proposal.get("status") in statuses and proposal.get("trust") == TRUST
            and proposal.get("disclosure") == "owner_mission_synthetic_grant",
            "publication_not_approved")
    grant = mission["collections"].get(proposal.get("collection"))
    readers = proposal.get("readers")
    require(type(grant) is dict and grant.get("auto_publish_synthetic") is True
            and type(readers) is list and 1 <= len(readers) <= 17
            and all(type(x) is str and x in mission["participants"] for x in readers)
            and len(set(readers)) == len(readers) and set(readers) <= set(grant.get("readers", [])),
            "reader_scope_revoked")
    require(source_valid(proposal.get("source"), mission, proposal.get("author"), now)
            and proposal["source"]["sha256"] == proposal.get("sha256"), "source_mismatch")
    title = proposal.get("title")
    require(type(title) is str and 1 <= len(title.strip().encode()) <= 240
            and not SECRET_SHAPE.search(title), "source_mismatch")
    reviews = proposal.get("reviews")
    require(type(reviews) is list and 1 <= len(reviews) <= 17, "publication_not_approved")
    seen = set()
    for review in reviews:
        who = review.get("reviewer") if type(review) is dict else None
        require(who not in seen and who != proposal["author"] and who in grant.get("reviewers", [])
                and who in readers and review.get("verdict") == "approve"
                and review.get("proposal_sha256") == proposal["sha256"]
                and source_valid(review.get("source"), mission, who, now)
                and type(review.get("text")) is str and sha(review["text"]) == review["source"]["sha256"],
                "publication_not_approved")
        seen.add(who)
    return proposal


def binding(mid, proposal):
    return {"mission_id": mid, "proposal_id": proposal["id"], "collection": proposal["collection"],
            "title": proposal["title"].strip(), "sha256": proposal["sha256"],
            "readers": sorted(proposal["readers"]), "author": proposal["author"],
            "provenance": copy.deepcopy(proposal["source"]),
            "reviews": [{"reviewer": r["reviewer"], "verdict": r["verdict"],
                "proposal_sha256": r["proposal_sha256"], "source": copy.deepcopy(r["source"]),
                "created_at": r["created_at"], "text_sha256": sha(r["text"])} for r in proposal["reviews"]]}


def metadata(record):
    value = {"schema_version": 1, "origin": "opendot-reviewed-synthetic",
             **record["binding"], "export_id": record["export_id"], "source_ref": record["source_ref"],
             "trust": TRUST, "is_verified_fact": False}
    require(len(canonical(value)) <= 16000, "metadata_capacity")
    return value


def backend_number(reference):
    match = BACKEND_REF.fullmatch(reference) if type(reference) is str else None
    require(match is not None and int(match.group(1)) < 2**63, "backend_reference_invalid")
    return int(match.group(1))


class Publisher:
    def __init__(self, root, client=None, *, backend_factory=backend, clock=time.time):
        self.root, self.clock = operator_root(root), clock
        self.directory = root / "lifecycle/shared-knowledge"
        directory(self.directory)
        self.path = self.directory / "state.json"
        self.state = decode(read(self.path))
        self.config = coordinator_config(root)
        require(type(self.state) is dict and set(self.state) == {
                "schema_version", "owner_user_id", "backend", "records"}
                and type(self.state["schema_version"]) is int and self.state["schema_version"] == 1
                and self.state["owner_user_id"] == self.config["owner_user_id"]
                and type(self.state["records"]) is dict and len(self.state["records"]) <= MAX_RECORDS,
                "invalid_state")
        self.owner, self.records = self.state["owner_user_id"], self.state["records"]
        self.client = client or control_client(root)
        self.backend_factory, self._memory = backend_factory, None
        self.deadline = clock() + DEADLINE
        self.counts = {"export_requests": 0, "ingest_requests": 0, "ack_requests": 0,
                       "cache_entries": 0, "blocked": 0}

    def bounded(self):
        require(os.geteuid() == ROOT_UID, "operator_required")
        require(self.clock() < self.deadline, "tick_deadline")

    def save(self):
        atomic(self.path, self.state)

    def call(self, operation, arguments, mid):
        self.bounded()
        return self.client.call(AUTHORITY, {"operation": operation, "arguments": arguments,
                                           "mission_id": mid})

    def inspect(self, mid):
        require(type(mid) is str and MISSION.fullmatch(mid), "invalid_state")
        return self.call("mission.inspect", {}, mid)

    def recheck(self, record, statuses):
        b = record["binding"]
        mission = self.inspect(b["mission_id"])
        p = approved_proposal(mission, b["proposal_id"], self.owner, self.clock(), statuses=statuses)
        require(binding(b["mission_id"], p) == b, "source_mismatch")
        if record.get("export_id"):
            pub = p.get("publication")
            require(type(pub) is dict and pub.get("export_id") == record["export_id"], "source_mismatch")
            if p["status"] == "published":
                require(pub.get("backend_ref") == record.get("backend_ref")
                        and pub.get("backend_sha256") == b["sha256"], "source_mismatch")
        return mission, p

    def mutate(self, record, name, operation, arguments):
        self.bounded()
        require(name not in record["actions"], "mutation_already_admitted")
        body = {"operation": operation, "arguments": arguments, "mission_id": record["binding"]["mission_id"],
                "request_id": secrets.token_hex(16)}
        record["actions"][name] = {"request_id": body["request_id"], "body_sha256": sha(canonical(body)),
                                    "status": "admitted", "admitted_at": int(self.clock())}
        self.save()
        self.counts[name + "_requests"] += 1
        result = self.client.call(AUTHORITY, body)
        record["actions"][name]["status"] = "completed"
        self.save()
        return result

    def memory(self):
        self.bounded()
        if self._memory is None:
            self._memory = self.backend_factory(self.state["backend"])
        return self._memory

    def verify_backend(self, record):
        # Inspect native authorization before fetching the owner-private body.
        self.recheck(record, {"exporting", "published"})
        self.bounded()
        item = self.memory().get(backend_number(record["backend_ref"]))
        b = record["binding"]
        require(type(item) is dict and item.get("id") == backend_number(record["backend_ref"])
                and item.get("visibility") == "owner" and item.get("source") == record["source_ref"]
                and item.get("title") == b["title"] and item.get("sha256") == b["sha256"]
                and type(item.get("content")) is str and 0 < len(item["content"].encode()) <= MAX_TEXT
                and sha(item["content"]) == b["sha256"] and not SECRET_SHAPE.search(item["content"])
                and item.get("metadata") == metadata(record)
                and item.get("origin_ref") == "sha:" + b["sha256"] + "|" + record["source_ref"] + "|" + b["title"],
                "backend_verification_failed")
        return item["content"]

    def publish(self, mid, pid, proposal):
        key = mid + ":" + pid
        if key not in self.records:
            require(len(self.records) < MAX_RECORDS, "state_capacity")
            self.records[key] = {"binding": binding(mid, proposal), "actions": {}, "status": "observed"}
            self.save()
        record = self.records[key]
        _, current = self.recheck(record, {"candidate", "exporting", "published"})
        if current["status"] == "candidate":
            require("export" not in record["actions"], "export_outcome_unknown")
            self.mutate(record, "export", "knowledge.export", {"proposal_id": pid})
            # Native metadata, not an unverified transport body, binds the ticket.
            _, current = self.recheck(record, {"exporting"})
        if not record.get("export_id"):
            require("export" in record["actions"] and current["status"] == "exporting",
                    "export_outcome_unknown")
            ticket = current.get("publication", {}).get("export_id")
            require(type(ticket) is str and EXPORT.fullmatch(ticket), "source_mismatch")
            record.update(export_id=ticket, source_ref="opendot/noosphere/" + ticket, status="exported")
            self.save()
        if current["status"] == "published":
            self.verify_backend(record)
            record.update(status="published", published_at=record.get("published_at", int(self.clock())))
            self.save()
            return
        if not record.get("backend_ref"):
            # Native reads may be repeated; no second export mutation is sent.
            source = self.call("knowledge.read", {"proposal_id": pid}, mid)
            text = source.get("text") if type(source) is dict else None
            require(type(text) is str and 0 < len(text.encode()) <= MAX_TEXT
                    and sha(text) == record["binding"]["sha256"] and not SECRET_SHAPE.search(text),
                    "source_mismatch")
            self.recheck(record, {"exporting"})
            meta = metadata(record)
            tuple_sha = sha(canonical([record["binding"]["title"], record["binding"]["sha256"],
                                      record["source_ref"], meta]))
            previous = record.get("ingest")
            require(previous is None or previous.get("tuple_sha256") == tuple_sha, "source_mismatch")
            record["ingest"] = {"tuple_sha256": tuple_sha, "status": "admitted"}
            self.save()
            self.bounded()
            self.counts["ingest_requests"] += 1
            result = self.memory().ingest(record["binding"]["title"], text, record["source_ref"], meta)
            require(type(result) is dict and type(result.get("id")) is int and 0 < result["id"] < 2**63
                    and result.get("sha256") == record["binding"]["sha256"]
                    and result.get("visibility") == "owner", "backend_verification_failed")
            record.update(backend_ref="noosphere:unified_docs:" + str(result["id"]), status="ingested")
            record["ingest"]["status"] = "completed"
            self.save()
        self.verify_backend(record)
        _, current = self.recheck(record, {"exporting", "published"})
        if current["status"] != "published":
            require("ack" not in record["actions"], "ack_outcome_unknown")
            self.mutate(record, "ack", "knowledge.ack", {"proposal_id": pid,
                "export_id": record["export_id"], "backend_ref": record["backend_ref"],
                "content_sha256": record["binding"]["sha256"]})
            self.recheck(record, {"published"})
        record.update(status="published", published_at=record.get("published_at", int(self.clock())))
        self.save()

    def context(self, current):
        result = empty_context(self.owner, self.clock(), current["id"])
        used = 0
        records = sorted(self.records.values(), key=lambda r: r.get("published_at", 0), reverse=True)
        for record in records:
            if len(result["entries"]) >= MAX_ENTRIES or self.clock() >= self.deadline:
                break
            if record.get("status") != "published":
                continue
            b = record["binding"]
            grant = current.get("collections", {}).get(b["collection"])
            readers = (sorted(set(b["readers"]) & set(grant.get("readers", []))
                              & set(current.get("participants", {}))) if type(grant) is dict else [])
            if not readers or not grant.get("auto_publish_synthetic"):
                continue
            try:
                self.recheck(record, {"published"})
                text = self.verify_backend(record)
                # Authorization can be withdrawn during backend IO. Re-inspect
                # original/native metadata once more before caching the body.
                self.recheck(record, {"published"})
                if used + len(text.encode()) > MAX_TEXT:
                    continue
                used += len(text.encode())
                result["entries"].append({"mission_id": b["mission_id"], "proposal_id": b["proposal_id"],
                    "collection": b["collection"], "readers": readers, "title": b["title"], "text": text,
                    "sha256": b["sha256"], "backend_ref": record["backend_ref"], "trust": TRUST,
                    "is_verified_fact": False})
            except Exception:
                self.counts["blocked"] += 1
        return result

    def once(self):
        # An interrupted/failed tick cannot leave a previously full cache fresh.
        atomic(self.directory / "context.json", empty_context(self.owner, self.clock()))
        control = decode(read(self.root / "lifecycle/coordinator/state.json"))
        mid = control.get("mission_id")
        if not mid or control.get("paused") is True:
            return {"status": "knowledge_waiting", **self.counts, "generation_requests": 0}
        current = self.inspect(mid)
        require(current.get("owner_user_id") == self.owner and current.get("status") == "active"
                and type(current.get("expires_at")) is int and current["expires_at"] > self.clock(),
                "mission_scope_revoked")
        # At most one publication/recovery per tick. The native mission queue,
        # reviews and proposal lifecycle remain the source of authority.
        candidates = [(mid, pid, p) for pid, p in current.get("proposals", {}).items()
                      if p.get("status") in {"candidate", "exporting"}
                      or mid + ":" + pid in self.records and self.records[mid + ":" + pid].get("status") != "published"]
        for candidate_mid, pid, p in candidates:
            previous_writes = sum(self.counts[k] for k in ("export_requests", "ingest_requests", "ack_requests"))
            try:
                previous = self.records.get(candidate_mid + ":" + pid, {})
                actions = previous.get("actions", {})
                if (p["status"] == "candidate" and "export" in actions or
                        p["status"] == "exporting" and "ack" in actions):
                    # The latest native metadata still shows an ambiguous write.
                    # Leave it for reconciliation; independent proposals may run.
                    self.counts["blocked"] += 1
                    continue
                p = approved_proposal(current, pid, self.owner, self.clock(),
                                      statuses={"candidate", "exporting", "published"})
                self.publish(candidate_mid, pid, p)
                break
            except Exception:
                self.counts["blocked"] += 1
                # No mutation is retried in this tick or by a future tick; only
                # metadata reconciliation or exact idempotent backend ingest.
                if sum(self.counts[k] for k in ("export_requests", "ingest_requests", "ack_requests")) > previous_writes:
                    break
        current = self.inspect(mid)
        require(current.get("owner_user_id") == self.owner and current.get("status") == "active"
                and current.get("expires_at", 0) > self.clock(), "mission_scope_revoked")
        context = self.context(current)
        # Scope changes in the current mission must also be reflected before
        # publication, even when entries originate in older daily missions.
        latest = self.inspect(mid)
        require(latest.get("owner_user_id") == self.owner and latest.get("status") == "active"
                and latest.get("expires_at", 0) > self.clock(), "mission_scope_revoked")
        for entry in context["entries"]:
            grant = latest.get("collections", {}).get(entry["collection"], {})
            entry["readers"] = (sorted(set(entry["readers"]) & set(grant.get("readers", []))
                                       & set(latest.get("participants", {})))
                                if grant.get("auto_publish_synthetic") is True else [])
        context["entries"] = [e for e in context["entries"] if e["readers"]]
        latest_control = decode(read(self.root / "lifecycle/coordinator/state.json"))
        require(latest_control.get("mission_id") == mid and latest_control.get("paused") is not True
                and coordinator_config(self.root)["owner_user_id"] == self.owner, "mission_scope_revoked")
        context.update(checked_at=int(self.clock()), expires_at=int(self.clock()) + TTL)
        atomic(self.directory / "context.json", context)
        self.counts["cache_entries"] = len(context["entries"])
        return {"status": "knowledge_checked", **self.counts, "generation_requests": 0}


def run(root, action):
    root = operator_root(root)
    if action == "prepare":
        return prepare(root)
    require(action == "once", "invalid_action")
    directory(root / "lifecycle/shared-knowledge")
    path = root / "lifecycle/shared-knowledge/tick.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == ROOT_UID
                and not info.st_mode & 0o077 and info.st_nlink == 1, "unsafe_file")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return Publisher(root).once()
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging-root", type=Path, required=True)
    parser.add_argument("action", choices=("prepare", "once"))
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        result = run(args.staging_root, args.action)
    except PublicationBlocked as error:
        result = {"status": "blocked", "reason": error.code, "generation_requests": 0}
    except Exception:
        result = {"status": "blocked", "reason": "publication_unavailable", "generation_requests": 0}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 2 if result["status"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
