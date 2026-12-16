"""Version-bound validation for derived memory on one authorized snapshot.

This module neither publishes memory nor supplies a storage or ACL backend.
A snapshot must capture policy and metadata at a single coherent revision.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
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
             max_sources: int = 4096, max_depth: int = 64) -> Verdict:
    """Check versions and the entire source chain before exposing a verdict.

    CONCEALED is internal: omit that result without changing visible counters.
    A known, authorized tombstone is stale; a missing ID is not a tombstone.
    """
    if max_sources < 1 or not 1 <= max_depth <= 128:
        raise ValueError("invalid provenance validation budget")
    cache: dict[str, SourceMetadata | None] = {}
    active = {derived.record_id}
    expanded: set[str] = set()
    stale = not bool(derived.sources)
    unavailable = False

    def walk(ref: SourceRef, depth: int) -> bool:
        nonlocal stale, unavailable
        if depth > max_depth:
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
        if ref.record_id in expanded:
            return True
        active.add(ref.record_id)
        visible = all(walk(child, depth + 1) for child in src.sources)
        active.remove(ref.record_id)
        if visible:
            expanded.add(ref.record_id)
        return visible

    if not all(walk(source, 1) for source in derived.sources):
        return Verdict.CONCEALED
    if stale:
        return Verdict.STALE
    if unavailable:
        return Verdict.UNAVAILABLE
    return Verdict.CURRENT
