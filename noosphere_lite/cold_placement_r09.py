"""Opt-in local placement sidecar. Does not evict, compact or migrate the journal.

This is not an authorization boundary: only a trusted local operator stages
and attaches objects. Readers explicitly supply an authorization predicate on
the pinned state. Both older journal readers and the legacy index are unchanged.
"""
from dataclasses import asdict, dataclass
import json
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .cold_index_v3 import DirectoryObjects, MAX_INDEX, StagedColdBody
from .vault import REVIEW_MAGIC, VaultError, _atomic_write, _read_secure

AAD = b"Noosphere/r09-local-placement/1"


@dataclass(frozen=True)
class PlacementTicket:
    record_id: str
    logical_version: str
    pointer: StagedColdBody


@dataclass(frozen=True)
class PlacedBody:
    record_id: str
    logical_version: str
    body: str | None
    tier: str


def _eligible(node, project):
    return (node is not None and not node.get("archived")
            and node.get("status", "current") == "current"
            and node.get("kind") != "derived"
            and not str(node.get("kind", "")).startswith("evidence_")
            and "project:" + project in node.get("tags", ())
            and isinstance(node.get("body"), str))


class LocalColdPlacement:
    def __init__(self, cold):
        if not isinstance(cold.backend, DirectoryObjects) or cold.vault._magic != REVIEW_MAGIC:
            raise VaultError("R09 placement requires an isolated epoch-2 local directory")
        self.cold, self.vault = cold, cold.vault
        self.path = self.vault.primary / "cold-placement-r09.enc"

    def _load_locked(self):
        if not self.path.exists() and not self.path.is_symlink():
            return {}
        try:
            if self.path.stat().st_size > MAX_INDEX:
                raise VaultError("placement map oversized")
            raw = _read_secure(self.path)
            rows = json.loads(AESGCM(self.cold._key(b"placement-r09")).decrypt(
                raw[:12], raw[12:], AAD))
            if not isinstance(rows, dict):
                raise ValueError("invalid placement map")
            return {k: (v[0], StagedColdBody(**v[1])) for k, v in rows.items()}
        except (OSError, ValueError, TypeError, KeyError, IndexError, VaultError, InvalidTag) as exc:
            raise VaultError("placement map unavailable; refusing fallback") from exc

    def _save_locked(self, rows):
        raw = json.dumps({k: [version, asdict(pointer)]
                          for k, (version, pointer) in rows.items()},
                         sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(raw) + 28 > MAX_INDEX:
            raise VaultError("placement map budget exceeded")
        nonce = secrets.token_bytes(12)
        _atomic_write(self.path, nonce + AESGCM(self.cold._key(b"placement-r09")).encrypt(
            nonce, raw, AAD))

    def stage(self, project, record_id):
        """Read one logical source, then stage its bytes without holding a lock."""
        state = self.vault._snapshot()
        node = state.nodes.get(record_id)
        version = state.node_versions.get(record_id)
        if not isinstance(project, str) or not version or not _eligible(node, project):
            raise VaultError("source is not eligible for staging")
        return PlacementTicket(record_id, version, self.cold.stage_body(project, node["body"]))

    def attach(self, ticket):
        """Compare and publish a physical pointer, without changing logical state."""
        if not isinstance(ticket, PlacementTicket) or not isinstance(ticket.pointer, StagedColdBody):
            raise VaultError("invalid placement ticket")
        project = ticket.pointer.project
        # The registry stores no pointer until the exact bytes were verified.
        body = self.cold.restore_staged_body(project, ticket.pointer)
        with self.vault._lock():
            state = self.vault._reconcile(self.vault._key())
            node = state.nodes.get(ticket.record_id)
            if (state.node_versions.get(ticket.record_id) != ticket.logical_version
                    or not _eligible(node, project) or node["body"] != body):
                return False
            rows = self._load_locked()
            placement = (ticket.logical_version, ticket.pointer)
            if rows.get(ticket.record_id) != placement:
                rows[ticket.record_id] = placement
                self._save_locked(rows)
            return True

    def snapshot(self):
        with self.vault._lock():
            state = self.vault._reconcile(self.vault._key())
            rows = self._load_locked()
        return _PlacementSnapshot(self.cold, state, rows)


class _PlacementSnapshot:
    def __init__(self, cold, state, rows):
        self._cold, self._state, self._rows = cold, state, rows
        self.revision = state.digest.hex()

    def body(self, project, record_id, *, allows):
        """Return None for hidden records; an allowed unavailable body keeps its ID."""
        node = self._state.nodes.get(record_id)
        version = self._state.node_versions.get(record_id)
        if not isinstance(project, str) or not version or not _eligible(node, project) or not allows(node):
            return None
        return self._authorized_body(record_id, project=project)

    def _authorized_body(self, record_id, *, project=None):
        """Resolve after the caller has checked this pinned record's policy."""
        node = self._state.nodes[record_id]
        version = self._state.node_versions[record_id]
        row = self._rows.get(record_id)
        if row is None or row[0] != version or (project is not None and row[1].project != project):
            body = node.get("body")
            return PlacedBody(record_id, version, body if isinstance(body, str) else None, "hot")
        try:
            body = self._cold.restore_staged_body(row[1].project, row[1])
        except (VaultError, UnicodeError):
            body = None
        return PlacedBody(record_id, version, body, "cold")
