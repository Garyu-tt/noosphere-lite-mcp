"""Version-bound validation for derived memory on one authorized snapshot.

This module neither publishes memory nor supplies a storage or ACL backend.
A snapshot must capture policy and metadata at a single coherent revision.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from contextlib import AbstractContextManager
from typing import Protocol


class Verdict(str, Enum):
    CURRENT = "current"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    CONCEALED = "concealed"


@dataclass(frozen=True)
class SourceRef:
    record_id: str
    version: str
    policy_version: str


@dataclass(frozen=True)
class DerivedRef:
    record_id: str
    sources: tuple[SourceRef, ...]


@dataclass(frozen=True)
class SourceMetadata:
    """Authorized metadata; a payload failure must not hide source edges."""

    ref: SourceRef
    sources: tuple[SourceRef, ...] = ()
    payload_available: bool = True
    retired: bool = False


class Snapshot(Protocol):
    def lookup(self, record_id: str, principal: str) -> SourceMetadata | None:
        """Return visible metadata, or None for hidden/unknown identity."""
        ...


def validate(derived: DerivedRef, snapshot: Snapshot, principal: str, *,
             max_sources: int = 4096, max_depth: int = 64,
             max_edges: int = 32768) -> Verdict:
    """Check versions and the entire source chain before exposing a verdict.

    CONCEALED is internal: omit that result without changing visible counters.
    A known, authorized tombstone is stale; a missing ID is not a tombstone.
    """
    if max_sources < 1 or max_edges < 1 or not 1 <= max_depth <= 128:
        raise ValueError("invalid provenance validation budget")
    cache: dict[str, SourceMetadata | None] = {}
    active = {derived.record_id}
    expanded_depth: dict[str, int] = {}
    edges = 0
    stale = not bool(derived.sources)
    unavailable = False

    def walk(ref: SourceRef, depth: int) -> bool:
        nonlocal stale, unavailable, edges
        edges += 1
        if depth > max_depth or edges > max_edges:
            return False  # Could not establish full transitive authorization.
        if ref.record_id not in cache:
            if len(cache) >= max_sources:
                return False
            cache[ref.record_id] = snapshot.lookup(ref.record_id, principal)
        src = cache[ref.record_id]
        if src is None or src.ref.record_id != ref.record_id:
            return False
        stale |= src.retired or src.ref != ref
        unavailable |= not src.payload_available
        if ref.record_id in active:
            stale = True
            return True
        if expanded_depth.get(ref.record_id, 0) >= depth:
            return True
        active.add(ref.record_id)
        visible = all(walk(child, depth + 1) for child in src.sources)
        active.remove(ref.record_id)
        if visible:
            expanded_depth[ref.record_id] = depth
        return visible

    if not all(walk(source, 1) for source in derived.sources):
        return Verdict.CONCEALED
    if stale:
        return Verdict.STALE
    if unavailable:
        return Verdict.UNAVAILABLE
    return Verdict.CURRENT


class Publication(str, Enum):
    PUBLISHED = "published"
    CONFLICT = "conflict"
    UNAVAILABLE = "unavailable"
    CONCEALED = "concealed"


@dataclass(frozen=True)
class ReviewedAbstraction:
    provenance: DerivedRef
    department: str
    text: str


class WriteSnapshot(Snapshot, Protocol):
    def insert_new(self, reviewed: ReviewedAbstraction) -> bool:
        """Stage insertion without replacing an existing ID; False stages nothing."""
        ...


class PublicationStore(Protocol):
    def transaction(self) -> AbstractContextManager[WriteSnapshot]:
        """Serialize source/policy checks with insertion; roll back on failure."""
        ...


def publish_reviewed(reviewed: ReviewedAbstraction, store: PublicationStore,
                     principal: str) -> Publication:
    """Trusted adapter only: the caller authenticates the reviewer and approval.

    The store must read live versions inside the transaction, commit only on
    normal exit, and roll back on exceptions. This does not supply that store
    or an MCP authorization boundary.
    """
    if not (isinstance(reviewed.department, str) and 1 <= len(reviewed.department) <= 48
            and isinstance(reviewed.text, str) and reviewed.text.strip()
            and len(reviewed.text.encode("utf-8")) <= 4096):
        raise ValueError("invalid reviewed abstraction")
    with store.transaction() as tx:
        verdict = validate(reviewed.provenance, tx, principal)
        if verdict is Verdict.CONCEALED:
            return Publication.CONCEALED
        if verdict is Verdict.STALE:
            return Publication.CONFLICT
        if verdict is Verdict.UNAVAILABLE:
            return Publication.UNAVAILABLE
        return Publication.PUBLISHED if tx.insert_new(reviewed) else Publication.CONFLICT
