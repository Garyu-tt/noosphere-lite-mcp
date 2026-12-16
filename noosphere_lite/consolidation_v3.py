"""Read-only R04 consolidation planner. Never mutates the vault or grants trust.

Input must already be authorized by the caller. Project tags are filters, not ACLs.
Exact equivalence is a review candidate, not a semantic proof.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping

MAX_INPUT = 10000
MAX_GROUP = 64
MAX_CANDIDATES = 128
PROTECTED = frozenset({"invariant", "negative", "decision"})
EXCLUDED = frozenset({"git_anchor", "telemetry", "log", "heartbeat", "checkpoint", "event", "trace"})


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _snapshot(record):
    return _digest({k: record.get(k) for k in (
        "id", "title", "body", "kind", "source", "tags", "status",
        "valid_from", "valid_to", "observed_at", "archived", "fact_key", "curation"
    )})


def _scope(records, project):
    if not isinstance(project, str) or not 1 <= len(project) <= 48:
        raise ValueError("invalid project")
    seen = set()
    result = []
    for count, record in enumerate(records, 1):
        if count > MAX_INPUT:
            raise ValueError("input exceeds batch budget; paginate upstream")
        if not isinstance(record, Mapping):
            raise ValueError("expected record mapping")
        if "project:" + project not in record.get("tags", []):
            continue
        if record.get("archived") or record.get("status", "current") != "current":
            continue
        kind = record.get("kind", "")
        if not isinstance(kind, str) or kind.startswith("evidence_") or kind in EXCLUDED:
            continue
        rid = record.get("id")
        if not isinstance(rid, str) or not rid or rid in seen:
            raise ValueError("missing or duplicate scoped record ID")
        if not all(isinstance(record.get(k), str) for k in ("title", "body")):
            raise ValueError("invalid record title/body")
        seen.add(rid)
        result.append(record)
    return sorted(result, key=lambda n: n["id"])


def _scope_key(record):
    # Distinct tags, types, observation times or validity windows are never
    # treated as equivalent. Source is intentionally not part of the key.
    return _digest({**{k: record.get(k) for k in (
        "kind", "title", "valid_from", "valid_to", "observed_at", "fact_key"
    )}, "tags": sorted(record.get("tags", []))})


def _sources(records):
    return [{"id": n["id"], "fingerprint": _snapshot(n),
             "source": n.get("source", "")} for n in records]


def plan_consolidation(records: Iterable[Mapping], project: str,
                       limit: int = MAX_CANDIDATES):
    """Bounded, deterministic candidate list; no deletion, no automatic merge.

    Explicit fact_key permits flagging potentially conflicting claims only within
    the same scope/interval. Semantic/temporal reasoning is deliberately absent.
    """
    if type(limit) is not int or not 1 <= limit <= MAX_CANDIDATES:
        raise ValueError("invalid candidate limit")
    groups = defaultdict(list)
    claims = defaultdict(list)
    scoped = _scope(records, project)
    for n in scoped:
        key = _scope_key(n)
        groups[(key, _digest(n["body"]))].append(n)
        if isinstance(n.get("fact_key"), str) and n["fact_key"]:
            claims[key].append(n)

    result = []
    omitted = 0
    def emit(kind, records, protected):
        nonlocal omitted
        if len(records) > MAX_GROUP or len(result) >= limit:
            omitted += 1
            return
        sources = _sources(records)
        result.append({"candidate_id": _digest([project, kind, sources]),
                       "kind": kind, "sources": sources,
                       "protected": protected, "requires_review": True,
                       "trust": "unreviewed", "mutates_vault": False})

    # Surface possible conflicts before exact duplicates.
    conflict_keys = set()
    for key, members in sorted(claims.items()):
        if len({n["body"] for n in members}) > 1:
            conflict_keys.add(key)
            emit("possible_conflict", members, any(n["kind"] in PROTECTED for n in members))
    for (key, _), members in sorted(groups.items()):
        if len(members) > 1 and key not in conflict_keys:
            emit("exact_duplicate", members, any(n["kind"] in PROTECTED for n in members))

    return {"schema": "noosphere-consolidation-plan-v1", "project": project,
            "scanned": len(scoped), "candidates": result, "omitted_groups": omitted,
            "complete": omitted == 0, "truth_guaranteed": False}


def propose_abstraction(records: Iterable[Mapping], project: str,
                        source_ids: list[str], text: str):
    """An explicit, provenance-bound hypothesis; never automatically published."""
    if (not isinstance(source_ids, list) or not 2 <= len(source_ids) <= MAX_GROUP
            or not all(isinstance(i, str) for i in source_ids)
            or len(set(source_ids)) != len(source_ids)):
        raise ValueError("abstraction requires 2..64 distinct source IDs")
    if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > 4096:
        raise ValueError("invalid abstraction text")
    by_id = {n["id"]: n for n in _scope(records, project)}
    if any(i not in by_id for i in source_ids):
        raise ValueError("source unavailable in project scope")
    sources = _sources([by_id[i] for i in sorted(source_ids)])
    return {"schema": "noosphere-abstraction-proposal-v1",
            "candidate_id": _digest([project, sources, text]), "project": project,
            "text": text, "sources": sources, "trust": "unreviewed",
            "requires_review": True, "mutates_vault": False}
