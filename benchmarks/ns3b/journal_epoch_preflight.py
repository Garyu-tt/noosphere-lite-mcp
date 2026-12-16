"""Read-only preflight for a frozen, quiescent legacy journal backup.

This is an opt-in acceptance helper, not a migrator. It does not acquire a
writer lock or infer that writers are stopped; the operator must supply an
isolated backup that will not be changed concurrently. The helper does not
repair, initialize, export decrypted records, or touch any destination.
"""
from dataclasses import dataclass
from hashlib import sha256

from noosphere_lite.vault import MAGIC, VaultError, _read_secure


@dataclass(frozen=True)
class BackupReceipt:
    epoch: int
    events: int
    ciphertext_sha256: str


def inspect_frozen_legacy_pair(vault):
    """Authenticate matching epoch-1 copies without mutating either one."""
    if vault._magic != MAGIC:
        raise VaultError("preflight requires a legacy journal reader")
    key = vault._key()
    try:
        primary = _read_secure(vault.primary / "journal.nlv")
        mirror = _read_secure(vault.mirror / "journal.nlv")
    except (OSError, VaultError) as exc:
        raise VaultError("preflight requires both private journal copies") from exc
    if primary != mirror:
        raise VaultError("preflight journal copies differ; no repair attempted")
    snapshot = vault._decode(primary, key)
    return BackupReceipt(1, snapshot.seq, sha256(primary).hexdigest())
