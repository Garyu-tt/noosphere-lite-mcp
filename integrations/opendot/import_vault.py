#!/usr/bin/env python3
"""Import restricted provider JSON into OpenDot's existing encrypted vault.

This administrative importer never enables a model or runs OpenDot's server.
Use an offline staging DATA_DIR, not the DATA_DIR of a running installation.
OpenDot's real vault_set stages all updates in memory, then its _vault_write
performs one atomic ciphertext replacement. No alternative vault format is used.

Input (0600, owner-only 0700 parent, no symlinks or Git directory):
  {"schema_version": 1, "providers": {
    "gemini": {"api_key": "SYNTHETIC-EXAMPLE-ONLY", "metadata": {
      "source": "motes acces", "source_sheet": "apis", "source_row": 2}}}}

Metadata is validated and discarded. Keep non-secret project configuration in
the separate provider catalog; only API keys enter this encrypted vault.
The source checkout must have no .env; credential environment is not inherited.
The staging vault uses OpenDot's native 0600 vault.key fallback, not an OS
keychain belonging to an existing deployment. Stop on any failure and retain
the input unless a confirmed success and --delete-input permit its unlink.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import importlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


PROVIDERS = frozenset({
    "gemini", "openrouter", "cloudflare", "nvidia", "kilo", "opentyphoon",
    "requesty", "sea_lion", "aihubmix", "ollama", "pollinations", "routeway",
    "kiwi", "agnes", "cohere", "mistral", "aionlabs",
})
MAX_INPUT_BYTES = 256 * 1024
MAX_KEY_BYTES = 8192
SOURCE_FILES = ("__init__.py", "gatekeeper.py", "config.py", "bus.py", "db.py", "durable.py")


class ImportFailure(Exception):
    """An intentionally value-free diagnostic suitable for machine reports."""


def _fail(code: str):
    raise ImportFailure(code)


def _absolute(path: str | Path) -> Path:
    raw = Path(path).expanduser()
    if ".." in raw.parts:
        _fail("path_traversal_not_allowed")
    return raw.absolute()


def _directory_fd(path: Path) -> int:
    """Pin each existing path component without following symbolic links."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(path.anchor, flags)
    except OSError:
        _fail("directory_path_invalid_or_symlink")
    try:
        for component in path.parts[1:]:
            next_fd = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except OSError:
        os.close(fd)
        _fail("directory_path_invalid_or_symlink")
    except BaseException:
        os.close(fd)
        raise


def _private_directory(fd: int) -> None:
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        _fail("directory_must_be_owned_and_0700")


def _private_regular(info: os.stat_result) -> None:
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        _fail("file_must_be_owned_single_link_and_0600")


def _outside_git(path: Path) -> None:
    for parent in (path, *path.parents):
        marker = parent / ".git"
        if marker.exists() or marker.is_symlink():
            _fail("sensitive_paths_must_be_outside_git")


def _source(path: str | Path) -> Path:
    source = _absolute(path)
    fd = _directory_fd(source)
    try:
        if os.fstat(fd).st_mode & 0o022:
            _fail("opendot_source_is_writable_by_others")
    finally:
        os.close(fd)
    if (source / ".env").exists() or (source / ".env").is_symlink():
        _fail("use_a_clean_opendot_source_without_dotenv")
    package_fd = _directory_fd(source / "opendot")
    try:
        if os.fstat(package_fd).st_mode & 0o022:
            _fail("opendot_source_is_writable_by_others")
        for name in SOURCE_FILES:
            info = os.stat(name, dir_fd=package_fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022:
                _fail("opendot_source_file_is_unsafe")
    finally:
        os.close(package_fd)
    return source


def _no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _fail("duplicate_json_field")
        result[key] = value
    return result


def _parse(raw: bytes) -> dict[str, str]:
    if not raw or len(raw) > MAX_INPUT_BYTES:
        _fail("input_empty_or_oversized")
    try:
        payload = json.loads(raw, object_pairs_hook=_no_duplicates)
    except ImportFailure:
        raise
    except (UnicodeError, ValueError, RecursionError):
        _fail("invalid_json")
    if (not isinstance(payload, dict) or set(payload) != {"schema_version", "providers"}
            or type(payload["schema_version"]) is not int or payload["schema_version"] != 1):
        _fail("invalid_schema")
    rows = payload["providers"]
    if not isinstance(rows, dict) or not 1 <= len(rows) <= len(PROVIDERS):
        _fail("invalid_provider_count")
    result = {}
    seen_values = set()
    for slug, row in rows.items():
        if slug not in PROVIDERS:
            _fail("unknown_provider")
        if (not isinstance(row, dict) or "api_key" not in row
                or set(row) - {"api_key", "metadata"}):
            _fail("invalid_provider_fields")
        value = row["api_key"]
        if (not isinstance(value, str) or not 1 <= len(value) <= MAX_KEY_BYTES
                or any(not 33 <= ord(char) <= 126 for char in value)):
            _fail("invalid_api_key")
        if value in seen_values:
            _fail("duplicate_api_key")
        seen_values.add(value)
        metadata = row.get("metadata", {})
        if not isinstance(metadata, dict) or set(metadata) - {"source", "source_sheet", "source_row"}:
            _fail("unsupported_metadata")
        if "source" in metadata and metadata["source"] != "motes acces":
            _fail("unsupported_metadata")
        if "source_sheet" in metadata and metadata["source_sheet"] != "apis":
            _fail("unsupported_metadata")
        if "source_row" in metadata and (type(metadata["source_row"]) is not int
                or not 1 <= metadata["source_row"] <= 1_000_000):
            _fail("unsupported_metadata")
        result["LLM_" + slug.upper()] = value
    return result


def _target_check(fd: int) -> None:
    _private_directory(fd)
    for forbidden in ("dot.db", "dot.db-wal", "dot.db-shm", "vault.json", "vault.tmp"):
        try:
            os.stat(forbidden, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        _fail("target_is_not_an_offline_clean_staging_vault")
    present = set()
    for name in ("vault.enc", "vault.key"):
        try:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        _private_regular(info)
        present.add(name)
    if "vault.enc" in present and "vault.key" not in present:
        _fail("staging_vault_requires_its_native_key_file")


def _commit_with_gatekeeper(gatekeeper, updates: dict[str, str]) -> dict:
    """Use native vault_set, but publish its complete batch only once."""
    original = gatekeeper.vault_all()
    if (not isinstance(original, dict)
            or any(not isinstance(k, str) or not isinstance(v, str) for k, v in original.items())):
        _fail("invalid_existing_vault")
    original_writer = gatekeeper._vault_write
    staged = dict(original)

    def stage(data):
        nonlocal staged
        staged = dict(data)
        gatekeeper._vault_cache = dict(data)

    try:
        gatekeeper._vault_write = stage
        for name, value in updates.items():
            gatekeeper.vault_set(name, value)
    except BaseException:
        gatekeeper._vault_cache = original
        raise
    finally:
        gatekeeper._vault_write = original_writer
    # Native _vault_write encrypts a temporary file and atomically replaces vault.enc.
    try:
        original_writer(staged)
    except BaseException:
        gatekeeper._vault_cache = original
        raise
    labels = sorted(updates)
    return {"ok": True, "imported_count": len(labels), "labels": labels,
            "present_count": sum(name in staged for name in labels)}


def _worker(source_arg: str, data_arg: str) -> dict:
    """Separate interpreter: no source .env or inherited credential environment."""
    updates = _parse(sys.stdin.buffer.read(MAX_INPUT_BYTES + 1))
    source = _source(source_arg)
    target = _absolute(data_arg)
    _outside_git(target)
    target_fd = _directory_fd(target)
    try:
        _target_check(target_fd)
        # The admin parent holds the directory flock. Bootstrap db imports remain
        # in a temporary directory, never in the final staging vault.
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(source))
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            gatekeeper = importlib.import_module("opendot.gatekeeper")
            actual_source = Path(gatekeeper.__file__).absolute()
            if actual_source != source / "opendot" / "gatekeeper.py":
                _fail("unexpected_opendot_module")
            gatekeeper.settings.DATA_DIR = target
            gatekeeper.vault_reset_cache()
            report = _commit_with_gatekeeper(gatekeeper, updates)
        _private_regular(os.stat("vault.enc", dir_fd=target_fd, follow_symlinks=False))
        _private_regular(os.stat("vault.key", dir_fd=target_fd, follow_symlinks=False))
        return report
    finally:
        os.close(target_fd)


def import_file(*, opendot_source: str | Path, data_dir: str | Path,
                input_path: str | Path, delete_input: bool = False) -> dict:
    source = _source(opendot_source)
    target, incoming = _absolute(data_dir), _absolute(input_path)
    _outside_git(target)
    _outside_git(incoming.parent)
    input_parent = _directory_fd(incoming.parent)
    input_fd = target_fd = None
    try:
        _private_directory(input_parent)
        input_fd = os.open(incoming.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                           dir_fd=input_parent)
        initial = os.fstat(input_fd)
        _private_regular(initial)
        if not 0 < initial.st_size <= MAX_INPUT_BYTES:
            _fail("input_empty_or_oversized")
        raw = bytearray()
        while len(raw) <= MAX_INPUT_BYTES:
            chunk = os.read(input_fd, min(65536, MAX_INPUT_BYTES + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        updates = _parse(bytes(raw))
        if _fingerprint(os.fstat(input_fd)) != _fingerprint(initial):
            _fail("input_changed_during_read")
        target_fd = _directory_fd(target)
        _target_check(target_fd)
        if incoming.parent == target and incoming.name in {"vault.enc", "vault.key"}:
            _fail("input_conflicts_with_vault")
        fcntl.flock(target_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        wire = {"schema_version": 1, "providers": {
            name[4:].lower(): {"api_key": value} for name, value in updates.items()}}
        with tempfile.TemporaryDirectory(prefix="opendot-vault-bootstrap-") as bootstrap:
            environment = {"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                           "DOT_DATA_DIR": bootstrap,
                           "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring"}
            completed = subprocess.run(
                [sys.executable, "-I", str(Path(__file__).absolute()), "--_worker", str(source), str(target)],
                input=json.dumps(wire).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=bootstrap, env=environment, timeout=60, check=False)
        if completed.returncode != 0:
            _fail("native_vault_import_failed")
        try:
            report = json.loads(completed.stdout)
        except (ValueError, UnicodeError):
            _fail("native_vault_receipt_invalid")
        expected = sorted(updates)
        if report != {"ok": True, "imported_count": len(expected), "labels": expected,
                      "present_count": len(expected)}:
            _fail("native_vault_receipt_invalid")
        report["input_deleted"] = False
        if delete_input:
            try:
                current = os.stat(incoming.name, dir_fd=input_parent, follow_symlinks=False)
                if _fingerprint(current) != _fingerprint(initial):
                    report["input_delete_status"] = "retained_changed_input"
                else:
                    os.unlink(incoming.name, dir_fd=input_parent)
                    report["input_deleted"] = True
            except FileNotFoundError:
                report["input_delete_status"] = "input_already_absent"
            except OSError:
                report["input_delete_status"] = "retained_unlink_failed"
        return report
    except ImportFailure:
        raise
    except (OSError, subprocess.SubprocessError):
        _fail("path_permission_lock_or_worker_failure")
    finally:
        for fd in (input_fd, input_parent, target_fd):
            if fd is not None:
                os.close(fd)


def _fingerprint(info: os.stat_result):
    # Internal race check, never included in receipts or logs.
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    os.umask(0o077)
    try:
        if len(argv) == 3 and argv[0] == "--_worker":
            report = _worker(argv[1], argv[2])
        else:
            parser = argparse.ArgumentParser(description=__doc__)
            parser.add_argument("--opendot-source", required=True, type=Path)
            parser.add_argument("--data-dir", required=True, type=Path)
            parser.add_argument("--input", required=True, type=Path)
            parser.add_argument("--delete-input", action="store_true")
            args = parser.parse_args(argv)
            report = import_file(opendot_source=args.opendot_source, data_dir=args.data_dir,
                                 input_path=args.input, delete_input=args.delete_input)
        print(json.dumps(report, sort_keys=True))
        return 0
    except ImportFailure as exc:
        print(json.dumps({"ok": False, "error_code": str(exc)}), file=sys.stderr)
    except Exception:
        # Third-party errors can contain credential values; never echo them.
        print(json.dumps({"ok": False, "error_code": "vault_import_failed"}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
