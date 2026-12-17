"""Opt-in verifier for already-frozen local cold-placement backups.

Never use this to infer that a writer is stopped. No repair, migration,
deletion, or export of plaintext is performed. Keep the receipt separately
from the backup if it will be used to compare a restored copy.
"""
from dataclasses import dataclass
from hashlib import sha256

from noosphere_lite.cold_placement_r09 import _eligible
from noosphere_lite.vault import VaultError, _read_secure

MAX_CHECKED_OBJECTS = 4096
MAX_CHECKED_BODY_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class PlacementBackupReceipt:
    journal_sha256: str
    placement_sha256: str
    source_count: int
    object_count: int


def inspect_frozen_placement_backup(placement, *, expected=None):
    """Authenticate matching journal copies, the map and every active object."""
    vault = placement.vault
    if not placement.path.is_file():
        raise VaultError("placement backup missing its map")
    try:
        primary = _read_secure(vault.primary / "journal.nlv")
        mirror = _read_secure(vault.mirror / "journal.nlv")
    except (OSError, VaultError) as exc:
        raise VaultError("placement backup requires both journal copies") from exc
    if primary != mirror:
        raise VaultError("placement backup journal copies differ; no repair attempted")
    state = vault._decode(primary, vault._key())
    rows = placement._load_locked()  # The caller supplies immutable isolated copies.
    map_raw = _read_secure(placement.path)
    bodies, checked_bytes, count = {}, 0, 0
    for rid, (version, pointer) in rows.items():
        if state.node_versions.get(rid) != version:
            continue  # Older pointers cannot affect recovery of this logical state.
        node = state.nodes.get(rid)
        if not _eligible(node, pointer.project):
            if node is not None and (node.get("archived") or node.get("status", "current") != "current"):
                continue
            raise VaultError("placement backup has an invalid active reference")
        key = (pointer.project, pointer.object_id)
        if key not in bodies:
            if len(bodies) >= MAX_CHECKED_OBJECTS or checked_bytes + pointer.size > MAX_CHECKED_BODY_BYTES:
                raise VaultError("placement backup exceeds verification budget")
            bodies[key] = placement.cold.restore_staged_body(pointer.project, pointer)
            checked_bytes += pointer.size
        elif len(bodies[key].encode("utf-8")) != pointer.size:
            raise VaultError("placement backup has inconsistent object size")
        if bodies[key] != node["body"]:
            raise VaultError("placement backup object disagrees with logical source")
        count += 1
    receipt = PlacementBackupReceipt(sha256(primary).hexdigest(), sha256(map_raw).hexdigest(),
                                     count, len(bodies))
    if expected is not None and receipt != expected:
        raise VaultError("restored copy does not match the saved placement receipt")
    return receipt
