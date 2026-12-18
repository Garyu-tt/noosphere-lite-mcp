"""Synthetic bridge tests using native MissionStore and an in-memory memory API.

No live control socket, canonical memory DB, secrets, provider or model is used.
The bridge never receives a search method and its test backend is deterministic.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get("OPENDOT_TEST_SOURCE", ROOT.parent / "OpenDot"))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


publisher = load("publication_under_test", ROOT / "integrations/opendot/publish_knowledge.py")
native = load("publication_native_noosphere", SOURCE / "opendot/noosphere.py")
ERROR_MARKER = "SYNTHETIC_PRIVATE_BACKEND_ERROR_DO_NOT_PRINT"


class NativeDB:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute("CREATE TABLE kv(k TEXT PRIMARY KEY, v TEXT)")
        self.conn.commit()


class MemoryAPI:
    def __init__(self):
        self.items, self.calls = {}, []
        self.after_ingest = self.before_get = None
        self.unknown_ingest = False

    def ingest(self, title, content, source, metadata):
        self.calls.append(("ingest", title, content, source, copy.deepcopy(metadata)))
        digest = publisher.sha(content)
        origin = "sha:" + digest + "|" + source + "|" + title
        previous = next((v for v in self.items.values() if v["origin_ref"] == origin), None)
        mid = previous["id"] if previous else len(self.items) + 1
        if not previous:
            self.items[mid] = {"id": mid, "sha256": digest, "title": title, "content": content,
                "source": source, "visibility": "owner", "metadata": copy.deepcopy(metadata),
                "origin_ref": origin}
        if self.after_ingest:
            self.after_ingest()
        if self.unknown_ingest:
            self.unknown_ingest = False
            raise RuntimeError(ERROR_MARKER)
        return {"id": mid, "sha256": digest, "visibility": "owner", "deduplicated": previous is not None}

    def get(self, mid):
        self.calls.append(("get", mid))
        if self.before_get:
            self.before_get(mid)
        return copy.deepcopy(self.items.get(mid))


class Client:
    def __init__(self, store, owner, state_path):
        self.store, self.owner, self.state_path = store, owner, state_path
        self.calls, self.failures = [], {}
        self.hook = None

    def call(self, who, body):
        assert who == "openrouter"
        assert set(body) <= {"operation", "arguments", "mission_id", "request_id"}
        operation = body["operation"]
        assert operation in {"mission.inspect", "knowledge.read", "knowledge.export", "knowledge.ack"}
        self.calls.append(copy.deepcopy(body))
        if self.hook:
            self.hook(body)
        if operation in {"knowledge.export", "knowledge.ack"}:
            state = json.loads(self.state_path.read_text())
            name = operation.split(".")[1]
            admissions = [r["actions"].get(name, {}) for r in state["records"].values()]
            assert any(r.get("request_id") == body["request_id"] and r.get("status") == "admitted"
                       for r in admissions)
        failure = self.failures.pop(operation, None)
        if failure == "before":
            raise RuntimeError(ERROR_MARKER)
        result = self.store.dispatch(self.owner, body["mission_id"], operation, body["arguments"])
        if failure == "after":
            raise RuntimeError(ERROR_MARKER)
        return result


@pytest.fixture
def lab(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("knowledge bridge tests must not use a network or model")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(publisher, "ROOT_UID", os.geteuid())
    clock = [1_800_000_000]
    database = NativeDB(tmp_path / "native-authority.sqlite3")
    store = native.MissionStore(database, enabled=True, clock=lambda: clock[0])
    owner = native.Principal("owner", "UOWNER", frozenset(native.CAPABILITIES))
    stage = tmp_path / "stage"
    coordinator = stage / "lifecycle/coordinator"
    coordinator.mkdir(mode=0o700, parents=True)
    config = {"schema_version": 1, "owner_user_id": "UOWNER",
              "providers": ["openrouter", "sea_lion", "cloudflare"], "autonomy_enabled": True}
    def write(path, value):
        path.write_bytes(publisher.canonical(value))
        path.chmod(0o600)
    write(coordinator / "config.json", config)
    contract = {"memory_module_sha256": "a" * 64, "unified_module_sha256": "b" * 64,
                "database": "existing-only", "objects": "existing-only"}
    monkeypatch.setattr(publisher, "backend_contract", lambda: copy.deepcopy(contract))
    publisher.prepare(stage)
    memory = MemoryAPI()
    client = Client(store, owner, stage / "lifecycle/shared-knowledge/state.json")
    result = SimpleNamespace(root=stage, coordinator=coordinator, db=database, store=store,
        owner=owner, clock=clock, memory=memory, client=client, write=write, contract=contract,
        context_path=stage / "lifecycle/shared-knowledge/context.json",
        state_path=stage / "lifecycle/shared-knowledge/state.json")
    result.make_publisher = lambda: publisher.Publisher(stage, client, backend_factory=lambda expected: memory,
                                                      clock=lambda: clock[0])
    yield result
    database.conn.close()


def mission(lab, *, readers=None):
    names = ["openrouter", "sea_lion", "cloudflare"]
    readers = readers or names
    spec = {"objective": "SYNTHETIC: review queue correctness.",
        "participants": {who: {"agent_id": "ag_" + who, "profile_sha256": publisher.sha(who),
            "capabilities": sorted(native.AGENT_CAPABILITIES)} for who in names},
        "expires_at": lab.clock[0] + 3600,
        "limits": {"max_tasks": 8, "max_assignments": 4, "max_model_calls": 4,
                   "max_reserved_tokens": 100000, "max_hops": 2, "lease_seconds": 120},
        "competencies": {"review": 50}, "collections": {"synthetic": {
            "readers": readers, "proposers": names, "reviewers": readers, "auto_publish_synthetic": True}}}
    value = lab.store.create_mission(lab.owner, spec)
    lab.write(lab.coordinator / "state.json", {"schema_version": 1, "mission_id": value["id"], "paused": False})
    return value


def actor(mid, instance):
    return native.Principal("agent", "instance:" + instance, frozenset(native.AGENT_CAPABILITIES),
                            frozenset({mid}), instance, "ag_" + instance)


def source(lab, mid, who, text, *, kind="native_message", data_class="synthetic"):
    return native.SourceReceipt(who, "ag_" + who, kind, "m_" + publisher.sha(text)[:24],
        publisher.sha(text), lab.clock[0], data_class, mid if kind == "native_message" else "",
        "jb_synthetic" if kind == "native_message" else "")


def proposal(lab, current, *, text="A stable external idempotency key bounds repeated effects.",
             title="Synthetic reviewed queue note", approved=True, data_class="synthetic"):
    mid = current["id"]
    value = lab.store.propose_knowledge(actor(mid, "openrouter"), mid, "synthetic", title, text,
                                        source(lab, mid, "openrouter", text, data_class=data_class))
    if approved:
        review = "I checked the stated synthetic assumptions and agree with this limited proposal."
        lab.store.review_knowledge(actor(mid, "sea_lion"), mid, value["id"], "approve", review,
                                    source(lab, mid, "sea_lion", review))
    return value


def mutate_native(lab, mid, function):
    with lab.db.lock, lab.db.conn:
        key = "noosphere:mission:" + mid
        value = json.loads(lab.db.conn.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()[0])
        function(value)
        lab.db.conn.execute("UPDATE kv SET v=? WHERE k=?", (json.dumps(value), key))


def operation_count(lab, operation):
    return sum(c["operation"] == operation for c in lab.client.calls)


def test_native_export_existing_backend_verify_ack_and_scoped_cache(lab):
    current = mission(lab)
    p = proposal(lab, current)
    result = lab.make_publisher().once()
    assert result["export_requests"] == result["ingest_requests"] == result["ack_requests"] == 1
    assert result["generation_requests"] == 0 and result["cache_entries"] == 1
    native_result = lab.store.inspect(lab.owner, current["id"])["proposals"][p["id"]]
    assert native_result["status"] == "published"
    item = lab.memory.items[1]
    assert item["visibility"] == "owner"
    assert item["source"] == "opendot/noosphere/" + native_result["publication"]["export_id"]
    assert item["metadata"]["provenance"]["data_class"] == "synthetic"
    assert item["metadata"]["is_verified_fact"] is False
    cache = json.loads(lab.context_path.read_text())
    assert cache["expires_at"] - cache["checked_at"] == 120
    entry = cache["entries"][0]
    assert entry["sha256"] == publisher.sha(entry["text"])
    assert entry["readers"] == ["cloudflare", "openrouter", "sea_lion"]
    assert entry["trust"] == "independently_reviewed_proposal" and entry["is_verified_fact"] is False
    # Durable state is an action/ACL receipt, not a second copy of the knowledge body.
    assert item["content"] not in lab.state_path.read_text()
    again = lab.make_publisher().once()
    assert again["cache_entries"] == 1 and again["ingest_requests"] == again["export_requests"] == 0
    assert len(lab.memory.items) == 1 and operation_count(lab, "knowledge.ack") == 1


@pytest.mark.parametrize("mode", ["unreviewed", "private", "changes_requested", "reject", "forged_source"])
def test_unapproved_or_private_body_never_reaches_memory_api(lab, mode):
    current = mission(lab)
    p = proposal(lab, current, approved=mode != "unreviewed")
    if mode == "private":
        mutate_native(lab, current["id"], lambda m: m["proposals"][p["id"]].update(disclosure="private"))
    elif mode in {"changes_requested", "reject"}:
        text = "This review rejects an unproved assumption."
        lab.store.review_knowledge(actor(current["id"], "cloudflare"), current["id"], p["id"], mode,
            text, source(lab, current["id"], "cloudflare", text))
    elif mode == "forged_source":
        mutate_native(lab, current["id"], lambda m: m["proposals"][p["id"]]["source"].update(kind="private_memory"))
    result = lab.make_publisher().once()
    assert result["export_requests"] == result["ingest_requests"] == 0
    assert lab.memory.calls == [] and operation_count(lab, "knowledge.read") == 0
    assert json.loads(lab.context_path.read_text())["entries"] == []


@pytest.mark.parametrize("operation,phase", [
    ("knowledge.export", "before"), ("knowledge.export", "after"),
    ("knowledge.ack", "before"), ("knowledge.ack", "after"),
])
def test_ambiguous_native_mutation_is_inspected_but_never_resent(lab, operation, phase):
    current = mission(lab)
    p = proposal(lab, current)
    lab.client.failures[operation] = phase
    lab.make_publisher().once()
    assert operation_count(lab, operation) == 1
    lab.make_publisher().once()
    assert operation_count(lab, operation) == 1
    state = lab.store.inspect(lab.owner, current["id"])["proposals"][p["id"]]["status"]
    assert state == ("published" if phase == "after" else "candidate" if operation.endswith("export") else "exporting")
    assert len(lab.memory.items) <= 1
    assert ERROR_MARKER not in lab.state_path.read_text() + lab.context_path.read_text()


def test_unknown_backend_ingest_recovers_only_the_identical_idempotent_tuple(lab):
    current = mission(lab)
    proposal(lab, current)
    lab.memory.unknown_ingest = True
    first = lab.make_publisher().once()
    assert first["ack_requests"] == 0 and len(lab.memory.items) == 1
    second = lab.make_publisher().once()
    assert second["cache_entries"] == 1 and len(lab.memory.items) == 1
    calls = [c for c in lab.memory.calls if c[0] == "ingest"]
    assert len(calls) == 2 and calls[0] == calls[1]
    assert operation_count(lab, "knowledge.export") == 1 and operation_count(lab, "knowledge.ack") == 1


def test_unknown_native_write_does_not_starve_an_independent_approved_proposal(lab):
    current = mission(lab)
    first = proposal(lab, current, title="First unknown export")
    lab.client.failures["knowledge.export"] = "before"
    lab.make_publisher().once()
    second = proposal(lab, current, text="A different reviewed synthetic proposal.", title="Independent proposal")
    result = lab.make_publisher().once()
    published = lab.store.inspect(lab.owner, current["id"])["proposals"]
    assert published[first["id"]]["status"] == "candidate"
    assert published[second["id"]]["status"] == "published"
    assert result["cache_entries"] == 1 and operation_count(lab, "knowledge.export") == 2


def test_changed_native_body_after_unknown_ingest_cannot_be_retried_under_same_origin(lab):
    current = mission(lab)
    p = proposal(lab, current)
    lab.memory.unknown_ingest = True
    lab.make_publisher().once()
    with lab.db.lock, lab.db.conn:
        key = "noosphere:proposal:" + current["id"] + ":" + p["id"]
        lab.db.conn.execute("UPDATE kv SET v=? WHERE k=?", (json.dumps({
            "text": "changed", "sha256": publisher.sha("changed")}), key))
    lab.make_publisher().once()
    assert sum(c[0] == "ingest" for c in lab.memory.calls) == 1
    assert operation_count(lab, "knowledge.ack") == 0


@pytest.mark.parametrize("field,value", [("content", "wrong body"), ("visibility", "agents"),
    ("source", "other-origin"), ("metadata", {}), ("title", "another title"), ("sha256", "0" * 64)])
def test_backend_readback_mismatch_prevents_native_ack_and_cache(lab, field, value):
    current = mission(lab)
    proposal(lab, current)
    lab.memory.after_ingest = lambda: lab.memory.items[1].update({field: value})
    result = lab.make_publisher().once()
    assert result["ack_requests"] == 0 and result["cache_entries"] == 0
    assert operation_count(lab, "knowledge.ack") == 0


def test_withdrawn_original_proposal_is_excluded_before_backend_get(lab):
    current = mission(lab)
    p = proposal(lab, current)
    lab.make_publisher().once()
    lab.store.withdraw_knowledge(lab.owner, current["id"], p["id"], "Explicit synthetic revocation")
    lab.memory.calls.clear()
    result = lab.make_publisher().once()
    assert result["cache_entries"] == 0 and lab.memory.calls == []
    assert json.loads(lab.context_path.read_text())["entries"] == []


def test_original_reader_revocation_is_checked_before_backend_body(lab):
    current = mission(lab)
    proposal(lab, current)
    lab.make_publisher().once()
    mutate_native(lab, current["id"], lambda m: m["collections"]["synthetic"].update(readers=["openrouter"]))
    lab.memory.calls.clear()
    lab.make_publisher().once()
    assert lab.memory.calls == [] and json.loads(lab.context_path.read_text())["entries"] == []


def test_published_references_survive_daily_rollover_but_readers_do_not_expand(lab):
    previous = mission(lab)
    proposal(lab, previous)
    lab.make_publisher().once()
    saved = copy.deepcopy(json.loads(lab.state_path.read_text())["records"])
    lab.clock[0] += 3601
    current = mission(lab, readers=["openrouter", "cloudflare"])
    result = lab.make_publisher().once()
    cache = json.loads(lab.context_path.read_text())
    assert result["cache_entries"] == 1 and cache["active_mission_id"] == current["id"]
    assert cache["entries"][0]["mission_id"] == previous["id"]
    assert cache["entries"][0]["readers"] == ["cloudflare", "openrouter"]
    assert json.loads(lab.state_path.read_text())["records"] == saved
    assert operation_count(lab, "knowledge.export") == 1


def test_missing_current_collection_or_wrong_owner_never_reads_old_body(lab):
    previous = mission(lab)
    proposal(lab, previous)
    lab.make_publisher().once()
    current = mission(lab)
    mutate_native(lab, current["id"], lambda m: m.update(collections={}))
    lab.memory.calls.clear()
    assert lab.make_publisher().once()["cache_entries"] == 0
    assert lab.memory.calls == []
    mutate_native(lab, current["id"], lambda m: m.update(owner_user_id="UOTHER"))
    with pytest.raises(Exception):
        lab.make_publisher().once()
    assert lab.memory.calls == [] and json.loads(lab.context_path.read_text())["entries"] == []


def test_withdrawal_during_backend_io_cannot_be_published_in_context(lab):
    current = mission(lab)
    p = proposal(lab, current)
    lab.make_publisher().once()
    lab.memory.before_get = lambda _: lab.store.withdraw_knowledge(lab.owner, current["id"], p["id"], "Late revoke")
    result = lab.make_publisher().once()
    assert result["cache_entries"] == 0 and json.loads(lab.context_path.read_text())["entries"] == []


def test_current_scope_can_be_revoked_during_backend_read_even_for_old_published_item(lab):
    previous = mission(lab)
    proposal(lab, previous)
    lab.make_publisher().once()
    current = mission(lab)
    lab.memory.before_get = lambda _: mutate_native(lab, current["id"], lambda m:
        m["collections"]["synthetic"].update(auto_publish_synthetic=False))
    result = lab.make_publisher().once()
    assert result["cache_entries"] == 0 and json.loads(lab.context_path.read_text())["entries"] == []


def test_operator_pause_during_backend_read_keeps_empty_cache(lab):
    current = mission(lab)
    proposal(lab, current)
    lab.make_publisher().once()
    lab.memory.before_get = lambda _: lab.write(lab.coordinator / "state.json", {
        "mission_id": current["id"], "paused": True})
    with pytest.raises(publisher.PublicationBlocked, match="mission_scope_revoked"):
        lab.make_publisher().once()
    assert json.loads(lab.context_path.read_text())["entries"] == []


def test_cache_size_and_total_utf8_text_are_bounded(lab):
    current = mission(lab)
    for index in range(10):
        proposal(lab, current, text=f"Synthetic item {index}: " + "ю" * 800, title=f"Queue note {index}")
        lab.make_publisher().once()
    cache = json.loads(lab.context_path.read_text())
    assert len(cache["entries"]) <= 8
    assert sum(len(row["text"].encode()) for row in cache["entries"]) <= 16000
    assert len(lab.memory.items) == 10


def test_paused_or_expired_current_mission_invalidates_cache_without_memory_read(lab):
    current = mission(lab)
    proposal(lab, current)
    lab.make_publisher().once()
    lab.write(lab.coordinator / "state.json", {"mission_id": current["id"], "paused": True})
    lab.memory.calls.clear()
    assert lab.make_publisher().once()["status"] == "knowledge_waiting"
    assert lab.memory.calls == [] and json.loads(lab.context_path.read_text())["entries"] == []


def test_prepare_is_local_only_does_not_replace_state_or_backend(lab):
    before = lab.state_path.read_bytes()
    result = publisher.prepare(lab.root)
    assert result["backend_created"] is False and result["publication_requests"] == 0
    assert lab.state_path.read_bytes() == before and lab.client.calls == [] and lab.memory.calls == []
    assert (lab.state_path.stat().st_mode & 0o777) == 0o600
    assert (lab.state_path.parent.stat().st_mode & 0o777) == 0o700


def test_body_or_raw_errors_are_never_in_status_output(lab, monkeypatch, capsys):
    def fail(*args):
        raise RuntimeError(ERROR_MARKER)
    monkeypatch.setattr(publisher, "run", fail)
    assert publisher.main(["--staging-root", str(lab.root), "once"]) == 2
    text = capsys.readouterr().out
    assert ERROR_MARKER not in text
    assert json.loads(text) == {"status": "blocked", "reason": "publication_unavailable", "generation_requests": 0}


@pytest.fixture
def backend_source(tmp_path, monkeypatch):
    monkeypatch.setattr(publisher, "ROOT_UID", os.geteuid())
    memory_path, unified_path = tmp_path / "memory_store.py", tmp_path / "unified_knowledge.py"
    database, objects = tmp_path / "already-existing.sqlite3", tmp_path / "objects"
    database.write_bytes(b"Existing store: the publisher must not open SQL itself")
    objects.mkdir()
    unified_text = ("import os\nfrom pathlib import Path\n"
        f"DB = Path(os.environ.get('UNIFIED_NOOSPHERE_DB', {publisher.LOGICAL_DATABASE!r}))\n"
        f"OBJECTS = Path(os.environ.get('UNIFIED_NOOSPHERE_OBJECTS', {str(objects)!r}))\n"
        "def ingest(*args, **kwargs):\n    raise AssertionError('no API call during import')\n"
        "def get(*args, **kwargs):\n    raise AssertionError('no API call during import')\n")
    unified_path.write_text(unified_text)
    memory_path.write_text("import unified_knowledge as U\ningest=U.ingest\nget=U.get\n")
    unified_path.chmod(0o644)
    memory_path.chmod(0o644)
    for name, value in (("UNIFIED_MODULE", unified_path), ("MEMORY_MODULE", memory_path),
                        ("DATABASE", database), ("OBJECTS", objects)):
        monkeypatch.setattr(publisher, name, value)
    for name in ("UNIFIED_NOOSPHERE_DB", "UNIFIED_NOOSPHERE_OBJECTS"):
        monkeypatch.delenv(name, raising=False)
    # Restore possible imports/env after exercising the documented preload path.
    saved = {k: sys.modules.get(k) for k in ("unified_knowledge", "_opendot_existing_memory_api")}
    yield SimpleNamespace(database=database, objects=objects, memory=memory_path, unified=unified_path)
    for name, value in saved.items():
        if value is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = value
    os.environ.pop("UNIFIED_NOOSPHERE_DB", None)
    os.environ.pop("UNIFIED_NOOSPHERE_OBJECTS", None)


def test_backend_preloads_resolved_existing_modules_without_query_create_or_home_import(backend_source):
    contract = publisher.backend_contract()
    before = backend_source.database.read_bytes()
    api = publisher.backend(contract)
    assert api.module.U.DB == backend_source.database and api.module.U.OBJECTS == backend_source.objects
    assert os.environ["UNIFIED_NOOSPHERE_DB"] == str(backend_source.database)
    assert backend_source.database.read_bytes() == before
    assert list(backend_source.objects.iterdir()) == []
    assert not list(backend_source.database.parent.glob("__pycache__/*"))


def test_missing_existing_backend_never_creates_a_replacement_database(backend_source):
    backend_source.database.unlink()
    with pytest.raises(publisher.PublicationBlocked, match="existing_backend_required"):
        publisher.backend_contract()
    assert not backend_source.database.exists()


def test_changed_backend_source_or_env_override_is_rejected_before_import(backend_source, monkeypatch):
    contract = publisher.backend_contract()
    monkeypatch.setenv("UNIFIED_NOOSPHERE_DB", str(backend_source.database.parent / "other.sqlite3"))
    with pytest.raises(publisher.PublicationBlocked, match="backend_override_rejected"):
        publisher.backend(contract)
    monkeypatch.delenv("UNIFIED_NOOSPHERE_DB")
    backend_source.memory.write_text(backend_source.memory.read_text() + "\n# source changed\n")
    with pytest.raises(publisher.PublicationBlocked, match="backend_contract_changed"):
        publisher.backend(contract)
    assert not (backend_source.database.parent / "other.sqlite3").exists()


@pytest.mark.parametrize("failure", [False, True])
def test_backend_only_identity_drop_restores_root_and_groups_on_every_api_outcome(monkeypatch, failure):
    identity = {"uid": 0, "gid": 0, "groups": [0, 7]}
    events = []
    def change(field, value):
        events.append((field, copy.deepcopy(value)))
        identity[field] = copy.deepcopy(value)
    fake_os = SimpleNamespace(geteuid=lambda: identity["uid"], getegid=lambda: identity["gid"],
        getgroups=lambda: list(identity["groups"]), seteuid=lambda v: change("uid", v),
        setegid=lambda v: change("gid", v), setgroups=lambda v: change("groups", v))
    monkeypatch.setattr(publisher, "os", fake_os)
    monkeypatch.setattr(publisher, "existing_backend_owner", lambda: None)
    def operation(*args):
        assert identity == {"uid": 1000, "gid": 1000, "groups": []}
        if failure:
            raise RuntimeError(ERROR_MARKER)
        return {"id": 1}
    api = publisher.BackendAPI(SimpleNamespace(ingest=operation, get=operation))
    for call in (lambda: api.ingest("title", "body", "source", {}), lambda: api.get(1)):
        events.clear()
        if failure:
            with pytest.raises(RuntimeError, match=ERROR_MARKER):
                call()
        else:
            assert call() == {"id": 1}
        assert identity == {"uid": 0, "gid": 0, "groups": [0, 7]}
        assert events == [("groups", []), ("gid", 1000), ("uid", 1000),
                          ("uid", 0), ("gid", 0), ("groups", [0, 7])]


def test_backend_identity_is_fixed_and_cannot_use_unverified_existing_owner(monkeypatch):
    called = []
    monkeypatch.setattr(publisher, "os", SimpleNamespace(geteuid=lambda: 1234))
    monkeypatch.setattr(publisher, "existing_backend_owner", lambda: called.append("pathcheck"))
    api = publisher.BackendAPI(SimpleNamespace(get=lambda _: called.append("get")))
    with pytest.raises(publisher.PublicationBlocked, match="backend_identity_invalid"):
        api.get(1)
    assert called == []


@pytest.mark.skipif(os.geteuid() != 0, reason="actual fixed backend UID/GID ownership requires root")
def test_actual_backend_uid_creates_private_objects_as_1000_and_restores_operator(monkeypatch):
    parent = Path(tempfile.mkdtemp(prefix="opendot-backend-owner-"))
    original_groups = os.getgroups()
    try:
        objects, database = parent / "objects", parent / "knowledge.sqlite3"
        objects.mkdir(mode=0o700)
        database.write_bytes(b"synthetic existing backend file")
        for path in (parent, objects, database):
            os.chown(path, 1000, 1000)
        monkeypatch.setattr(publisher, "DATABASE", database)
        monkeypatch.setattr(publisher, "OBJECTS", objects)
        def ingest(*args):
            assert os.geteuid() == os.getegid() == 1000 and os.getgroups() == []
            fd = os.open(objects / "synthetic.txt", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.write(fd, b"synthetic")
            os.close(fd)
            raise RuntimeError(ERROR_MARKER)
        api = publisher.BackendAPI(SimpleNamespace(ingest=ingest))
        with pytest.raises(RuntimeError, match=ERROR_MARKER):
            api.ingest("t", "synthetic", "s", {})
        assert os.geteuid() == 0 and os.getgroups() == original_groups
        info = (objects / "synthetic.txt").stat()
        assert (info.st_uid, info.st_gid, info.st_mode & 0o777) == (1000, 1000, 0o600)
    finally:
        shutil.rmtree(parent)
