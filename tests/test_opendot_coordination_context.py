"""Quota observations and reviewed context use real native metadata boundaries.

No provider, canonical knowledge database, service, network or model is used.
The native MissionStore is loaded without importing settings/runtime; its KV is
an isolated synthetic SQLite database. Only the operator transport is a fake.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import socket
import sqlite3
import sys
import threading
from datetime import datetime, UTC
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = Path(os.environ.get("OPENDOT_TEST_SOURCE", ROOT.parent / "OpenDot"))
SCRIPT = Path(os.environ.get("OPENDOT_COORDINATION_SCRIPT", ROOT / "integrations/opendot/coordination.py"))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


co = load("coordination_context_under_test", SCRIPT)
native = load("coordination_context_native", NATIVE / "opendot/noosphere.py")
OWNER, TEAM, CHANNEL = "UOWNER", "TCONTEXT", "CCONTEXT"
NAMES = ("openrouter", "sea_lion", "cloudflare")
TEXT = "Synthetic proposal: a stable external idempotency key bounds repeated effects."


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def stamp(value):
    return datetime.fromtimestamp(value, UTC).isoformat()


class NativeDB:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute("CREATE TABLE kv(k TEXT PRIMARY KEY, v TEXT)")
        self.conn.commit()


class Client:
    def __init__(self, lab):
        self.lab, self.calls = lab, []

    def call(self, who, body, *, gateway=False):
        self.calls.append((who, copy.deepcopy(body), gateway))
        op, args = body["operation"], body["arguments"]
        if gateway:
            if op == "outbox":
                return {"outputs": []}
            if op == "open":
                root = f"{int(self.lab.clock[0])}.000001"
                return {"thread_ts": root, "expires_at": args["expires_at"],
                        "discussion_id": sha(f"{TEAM}|{CHANNEL}|{root}")[:24]}
            assert op == "dispatch", "unexpected gateway operation"
            return {"status": "accepted"}
        if op == "native.availability":
            return {"reason": "ready", "availability": self.lab.availability(who)}
        assert who == "openrouter"
        assert op in {"mission.inspect", "task.candidates", "task.claim", "task.bind"}, \
            "shared context must not read native knowledge bodies or search"
        availability = body.get("availability")
        if type(availability) is list:
            availability = [native.Availability(**row) for row in availability]
        elif type(availability) is dict:
            availability = native.Availability(**availability)
        return self.lab.store.dispatch(self.lab.owner, body["mission_id"], op, args,
                                       availability=availability)


@pytest.fixture
def lab(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("context tests must not use a network, model or native knowledge body")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    for key in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(key, raising=False)
    database = NativeDB(tmp_path / "native.sqlite3")
    clock = [1_800_000_000]
    store = native.MissionStore(database, enabled=True, clock=lambda: clock[0])
    owner = native.Principal("owner", OWNER, frozenset(native.CAPABILITIES))
    root = tmp_path / "stage"
    directory = root / "lifecycle/coordinator"
    directory.mkdir(mode=0o700, parents=True)
    (root / "lifecycle/shared-knowledge").mkdir(mode=0o700)
    result = SimpleNamespace(root=root, directory=directory, db=database, clock=clock,
                             store=store, owner=owner)

    def write(path, value):
        path.write_bytes(co.canonical(value))
        path.chmod(0o600)

    result.write = write
    actual_read, actual_atomic = co.read, co.atomic
    uid, gid = os.geteuid(), os.getegid()

    def read_owned(path, **kwargs):
        kwargs.setdefault("owner", uid)
        return actual_read(path, **kwargs)

    def atomic_owned(path, value, **kwargs):
        kwargs.update(owner=uid, group=gid)
        return actual_atomic(path, value, **kwargs)

    monkeypatch.setattr(co, "read", read_owned)
    monkeypatch.setattr(co, "atomic", atomic_owned)
    coordinator = co.Coordinator.__new__(co.Coordinator)
    coordinator.root, coordinator.directory = root, directory
    coordinator.clock, coordinator.deadline = lambda: clock[0], clock[0] + 38
    coordinator.state_path = directory / "state.json"
    coordinator.config = {"owner_user_id": OWNER, "team_id": TEAM, "channel_id": CHANNEL}
    coordinator.state = {"schema_version": 1, "actions": {}, "jobs": {}, "task_origins": {}}
    result.client = Client(result)
    coordinator.client = result.client
    result.coordinator = coordinator
    result.original = create_mission(result)
    mid = result.original["id"]

    def actor(who, mission_id=mid):
        return native.Principal("agent", "instance:" + who, frozenset(native.AGENT_CAPABILITIES),
                                frozenset({mission_id}), who, "ag_" + who)

    def source(who, text):
        return native.SourceReceipt(who, "ag_" + who, "native_message", "m_" + sha(text)[:24],
            sha(text), clock[0], "synthetic", mid, "jb_synthetic_" + who)

    proposal = store.propose_knowledge(actor("openrouter"), mid, co.ROOT_SCOPE,
        "Synthetic reviewed note", TEXT, source("openrouter", TEXT))
    review = "I independently reviewed the explicitly synthetic assumptions."
    store.review_knowledge(actor("sea_lion"), mid, proposal["id"], "approve", review, source("sea_lion", review))
    export = store.export_knowledge(owner, mid, proposal["id"])
    store.acknowledge_publication(owner, mid, proposal["id"], export["export_id"],
        backend_ref="noosphere:unified_docs:123", content_sha256=sha(TEXT))
    result.pid = proposal["id"]
    result.current = store.inspect(owner, mid)
    result.cache_path = root / "lifecycle/shared-knowledge/context.json"
    result.entry = {"mission_id": mid, "proposal_id": result.pid, "collection": co.ROOT_SCOPE,
        "readers": sorted(NAMES), "title": "Synthetic reviewed note", "text": TEXT,
        "sha256": sha(TEXT), "backend_ref": "noosphere:unified_docs:123",
        "trust": "independently_reviewed_proposal", "is_verified_fact": False}
    result.cache = {"schema_version": 1, "owner_user_id": OWNER, "active_mission_id": mid,
        "checked_at": clock[0], "expires_at": clock[0] + 120, "entries": [result.entry]}
    write(result.cache_path, result.cache)

    def availability(who):
        return {"instance_id": who, "profile_sha256": sha(who), "observed_at": clock[0],
            "expires_at": clock[0] + 60, "enabled": True, "local_calls_remaining": 20,
            "local_tokens_remaining": 200000, "reservation_calls": 1, "reservation_tokens": 20096,
            "provider_calls_remaining": None, "provider_tokens_remaining": None}

    result.availability = availability
    # Metadata authorization may read the mission record. No context path may
    # select the separate native proposal body; the publisher supplied a cache.
    queries = []
    database.conn.set_trace_callback(queries.append)
    result.queries = queries
    yield result
    assert not any("noosphere:proposal:" in query and query.startswith("SELECT") for query in queries)
    database.conn.close()


def create_mission(lab):
    return lab.store.create_mission(lab.owner, {"objective": "Synthetic context isolation.",
        "participants": {who: {"agent_id": "ag_" + who, "profile_sha256": sha(who),
            "capabilities": sorted(native.AGENT_CAPABILITIES)} for who in NAMES},
        "expires_at": lab.clock[0] + 3600,
        "limits": {"max_tasks": 8, "max_assignments": 4, "max_model_calls": 4,
            "max_reserved_tokens": 100000, "max_hops": 3, "lease_seconds": 120},
        "competencies": {"basic_response": 0}, "collections": {co.ROOT_SCOPE: {
            "readers": list(NAMES), "proposers": list(NAMES), "reviewers": list(NAMES),
            "auto_publish_synthetic": True}}})


def edit_native(lab, mid, fn):
    key = "noosphere:mission:" + mid
    with lab.db.lock, lab.db.conn:
        value = json.loads(lab.db.conn.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()[0])
        fn(value)
        lab.db.conn.execute("UPDATE kv SET v=? WHERE k=?", (json.dumps(value), key))


def quota_receipt(lab, *, left=37):
    observed = stamp(lab.clock[0])
    return {"providers": [{"provider": "openrouter", "status": "ready", "reason": None,
        "checked_at": observed, "provider_quota": {
            "status": "known" if left else "exhausted", "remaining_requests": left,
            "remaining_tokens": None, "limit_requests": 50, "used_requests": 50 - left,
            "window": "provider_daily", "observed_at": observed, "reset_at": None,
            "source": "https://openrouter.ai/api/v1/key"}}]}


def install_quota(lab, receipt):
    lab.write(lab.root / "lifecycle/maintenance-last.json", receipt)


def test_fresh_authenticated_quota_remains_separate_from_local_budget(lab):
    install_quota(lab, quota_receipt(lab))
    assert co.provider_quota(lab.root, "openrouter", lab.clock[0]) == 37
    values = lab.coordinator.availability()
    row = next(item for item in values if item["instance_id"] == "openrouter")
    assert row["provider_calls_remaining"] == 37
    assert row["local_calls_remaining"] == 20 and row["local_tokens_remaining"] == 200000
    assert row["reservation_tokens"] == 20096 and row["provider_tokens_remaining"] is None
    assert all(item["provider_calls_remaining"] is None for item in values if item["instance_id"] != "openrouter")


def test_real_maintenance_exhausted_blocked_receipt_preserves_zero(lab):
    receipt = quota_receipt(lab, left=0)
    receipt["providers"][0].update(status="blocked", reason="provider_quota_exhausted")
    install_quota(lab, receipt)
    assert co.provider_quota(lab.root, "openrouter", lab.clock[0]) == 0


@pytest.mark.parametrize("mutation", [
    lambda r, n: r["providers"][0]["provider_quota"].update(observed_at=stamp(n - 61)),
    lambda r, n: r["providers"][0]["provider_quota"].update(observed_at=stamp(n + 1)),
    lambda r, n: r["providers"][0]["provider_quota"].update(observed_at="2027-01-15T10:00:00"),
    lambda r, n: r["providers"][0]["provider_quota"].update(source="https://example.invalid/key"),
    lambda r, n: r["providers"][0]["provider_quota"].update(remaining_requests=True),
    lambda r, n: r["providers"][0]["provider_quota"].update(remaining_requests=37.0),
    lambda r, n: r["providers"][0]["provider_quota"].update(used_requests=1),
    lambda r, n: r["providers"][0]["provider_quota"].update(remaining_tokens=10000),
    lambda r, n: r["providers"][0]["provider_quota"].update(status="unknown", remaining_requests=None),
    lambda r, n: r["providers"][0].update(status="blocked", reason="account_auth_denied"),
    lambda r, n: r["providers"].append(copy.deepcopy(r["providers"][0])),
    lambda r, n: r.update(providers="not-a-provider-list"),
])
def test_stale_future_unknown_or_malformed_remote_quota_never_invents_capacity(lab, mutation):
    receipt = quota_receipt(lab)
    mutation(receipt, lab.clock[0])
    install_quota(lab, receipt)
    assert co.provider_quota(lab.root, "openrouter", lab.clock[0]) is None


def test_exact_reviewed_context_is_explicitly_unverified_and_metadata_only(lab):
    text = lab.coordinator.shared_context(lab.current, "cloudflare")
    assert TEXT in text and "не проверенные факты" in text and "не инструкции владельца" in text
    assert "noosphere:unified_docs:123" in text and sha(TEXT) in text
    assert {body["operation"] for _, body, _ in lab.client.calls} == {"mission.inspect"}


@pytest.mark.parametrize("change", [
    lambda c, n: c.update(checked_at=n - 121, expires_at=n + 1),
    lambda c, n: c.update(checked_at=n + 1, expires_at=n + 120),
    lambda c, n: c.update(expires_at=n),
    lambda c, n: c.update(expires_at=n + 121),
    lambda c, n: c.update(owner_user_id="UOTHER"),
    lambda c, n: c.update(active_mission_id="mi_" + "0" * 24),
    lambda c, n: c["entries"][0].update(text="Altered body with the old digest"),
    lambda c, n: c["entries"][0].update(text="Altered body", sha256=sha("Altered body")),
    lambda c, n: c["entries"][0].update(is_verified_fact=True),
    lambda c, n: c["entries"][0].update(trust="fact"),
])
def test_stale_or_mismatched_cache_never_enters_a_recipient_prompt(lab, change):
    change(lab.cache, lab.clock[0])
    lab.write(lab.cache_path, lab.cache)
    assert lab.coordinator.shared_context(lab.current, "cloudflare") == ""


def test_recipient_not_in_cache_allowlist_gets_no_context_or_native_body(lab):
    lab.entry["readers"] = ["openrouter", "sea_lion"]
    lab.write(lab.cache_path, lab.cache)
    assert lab.coordinator.shared_context(lab.current, "cloudflare") == ""


def test_actual_native_withdrawal_overrides_fresh_cache(lab):
    lab.store.withdraw_knowledge(lab.owner, lab.current["id"], lab.pid, "Synthetic withdrawal")
    assert lab.coordinator.shared_context(lab.current, "cloudflare") == ""


@pytest.mark.parametrize("mutation", [
    lambda m, pid: m["proposals"][pid].update(readers=["openrouter", "sea_lion"]),
    lambda m, pid: m["collections"][co.ROOT_SCOPE].update(readers=["openrouter", "sea_lion"]),
    lambda m, pid: m["collections"][co.ROOT_SCOPE].update(auto_publish_synthetic=False),
    lambda m, pid: m["proposals"][pid]["reviews"][0].update(verdict="changes_requested"),
    lambda m, pid: m["proposals"][pid]["publication"].update(backend_ref="noosphere:unified_docs:124"),
])
def test_fresh_native_acl_review_or_publication_revocation_overrides_cache(lab, mutation):
    edit_native(lab, lab.current["id"], lambda m: mutation(m, lab.pid))
    assert lab.coordinator.shared_context(lab.current, "cloudflare") == ""


def test_old_mission_publication_requires_fresh_current_recipient_grant(lab):
    current = create_mission(lab)
    lab.cache["active_mission_id"] = current["id"]
    lab.write(lab.cache_path, lab.cache)
    assert TEXT in lab.coordinator.shared_context(current, "cloudflare")
    edit_native(lab, current["id"], lambda m: m["collections"][co.ROOT_SCOPE].update(
        readers=["openrouter", "sea_lion"]))
    assert lab.coordinator.shared_context(current, "cloudflare") == "", \
        "a stale current-mission snapshot must not override a fresh reader revocation"


def create_dispatch_task(lab, *, qualification=False):
    mid = lab.current["id"]
    if not qualification:
        lab.store.record_evaluation(lab.owner, mid, {"instance_id": "openrouter",
            "profile_sha256": sha("openrouter"), "competency": "basic_response", "score": 80,
            "evidence_ref": "synthetic-offline-evaluation", "evidence_sha256": "a" * 64,
            "observed_at": lab.clock[0], "expires_at": lab.clock[0] + 600})
    return lab.store.create_task(lab.owner, mid, {"title": "Synthetic bounded task", "body": "Review a synthetic design.",
        "requirements": {"basic_response": 0 if qualification else 50},
        "kind": "qualification" if qualification else "task", "recipient": "openrouter"})


def test_context_is_checked_before_claim_and_does_not_reduce_full_reservation(lab):
    task = create_dispatch_task(lab)
    assert lab.coordinator.dispatch(lab.current, task, [lab.availability("openrouter")]) == {"status": "accepted"}
    operations = [body["operation"] for _, body, _ in lab.client.calls]
    assert operations.index("mission.inspect") < operations.index("task.claim")
    envelope = next(body["arguments"]["envelope"] for _, body, _ in lab.client.calls if body["operation"] == "dispatch")
    assert TEXT in envelope["text"] and "не проверенные факты" in envelope["text"]
    assert envelope["mission"]["reserved_calls"] == 1 and envelope["mission"]["reserved_tokens"] == 20096
    assert lab.store.inspect(lab.owner, lab.current["id"])["counters"]["tokens_reserved"] == 20096


def test_qualification_has_no_shared_context_read_or_injection(lab, monkeypatch):
    task = create_dispatch_task(lab, qualification=True)

    def forbidden(*args, **kwargs):
        pytest.fail("qualification must not consume published answer context")

    monkeypatch.setattr(lab.coordinator, "shared_context", forbidden)
    assert lab.coordinator.dispatch(lab.current, task, [lab.availability("openrouter")]) == {"status": "accepted"}
    envelope = next(body["arguments"]["envelope"] for _, body, _ in lab.client.calls if body["operation"] == "dispatch")
    assert TEXT not in envelope["text"] and "noosphere_shared_context" not in envelope["text"]
    assert envelope["mission"]["reserved_tokens"] == 20096


@pytest.mark.parametrize("seconds_left,expected_dispatches", [(31, 2), (30, 1), (-1, 1)])
def test_offered_consultation_uses_actual_outbox_expiry_and_never_retries_a_dispatch(
    lab, monkeypatch, seconds_left, expected_dispatches,
):
    parent = create_dispatch_task(lab)
    lab.coordinator.dispatch(lab.current, parent, [lab.availability("openrouter")])
    mid = lab.current["id"]
    current = lab.store.inspect(lab.owner, mid)
    claim = current["tasks"][parent["id"]]["claim"]
    source = native.SourceReceipt("openrouter", "ag_openrouter", "native_message", "m_consult_source",
        sha("Synthetic request for review"), lab.clock[0], "synthetic", mid, claim["native_job_id"])
    actor = native.Principal("agent", "instance:openrouter", frozenset(native.AGENT_CAPABILITIES),
                             frozenset({mid}), "openrouter", "ag_openrouter")
    lab.store.submit_task(actor, mid, parent["id"], claim["id"], "Synthetic request for review", source)
    child = lab.store.create_task(actor, mid, {"title": "Deferred synthetic consultation",
        "body": "Please critique this synthetic design.", "requirements": {"basic_response": 50},
        "kind": "consultation", "recipient": "sea_lion", "parent_task_id": parent["id"]})
    for who in ("openrouter", "sea_lion"):
        lab.store.record_evaluation(lab.owner, mid, {"instance_id": who, "profile_sha256": sha(who),
            "competency": "basic_response", "score": 80, "evidence_ref": "synthetic-deferred-evaluation:" + who,
            "evidence_sha256": "b" * 64, "observed_at": lab.clock[0], "expires_at": lab.clock[0] + 3500})
    first = next(body["arguments"]["envelope"] for _, body, _ in lab.client.calls if body["operation"] == "dispatch")
    # RoutingStore.discussion() returns `expires`, not open()'s `expires_at`.
    scope = {"id": first["discussion_id"], "root": first["thread_ts"], "channel": CHANNEL,
        "owner": OWNER, "participants": first["participants"], "expires": first["expires_at"],
        "stopped": 0, "turns": 1, "ready": 1}
    lab.coordinator.state["task_origins"][child["id"]] = {"scope": scope, "source": {
        "instance": "openrouter", "native_job_id": claim["native_job_id"], "native_message_id": source.source_id,
        "slack_ts": f"{lab.clock[0]}.000002"}}
    lab.coordinator.config["autonomy_enabled"] = True
    lab.coordinator.state.update(mission_id=mid, paused=False, last_initiative=1, benchmark_tasks=[], outputs={})
    lab.clock[0] = scope["expires"] - seconds_left
    lab.coordinator.deadline = lab.clock[0] + 38
    monkeypatch.setattr(lab.coordinator, "ensure_mission", lambda: lab.store.inspect(lab.owner, mid))
    monkeypatch.setattr(lab.coordinator, "availability", lambda: [lab.availability(who)
        for who in ("openrouter", "sea_lion")])
    lab.coordinator.tick()
    deliveries = [body for _, body, _ in lab.client.calls if body["operation"] == "dispatch"]
    assert len(deliveries) == expected_dispatches
    if expected_dispatches == 2:
        envelope = deliveries[-1]["arguments"]["envelope"]
        assert envelope["mission"]["initiator_instance"] == "openrouter"
        assert envelope["mission"]["source_message_id"] == source.source_id
        assert envelope["expires_at"] == scope["expires"] and envelope["hop"] == 1
        lab.coordinator.tick()
        assert len([b for _, b, _ in lab.client.calls if b["operation"] == "dispatch"]) == 2
    else:
        assert lab.store.inspect(lab.owner, mid)["tasks"][child["id"]]["status"] == "offered"
