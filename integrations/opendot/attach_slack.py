#!/usr/bin/env python3
"""Attach owner-installed Slack credentials to one stopped native OpenDot pilot.

Run as the operator (root) with the verified OpenDot virtualenv. Input is an
owner-only 0600 JSON file in a 0700 directory outside Git:
  {"schema_version": 1, "bot_token": "xoxb-...", "app_token": "xapp-..."}

Only Slack auth.test is called. It verifies the bot token and workspace, not the
app-level token or delivery of messages. No channel is joined and no message is
sent. All identifiers are operator arguments, never repository configuration.

The stopped instance is copied, updated using its native gatekeeper/DB, then
published with Linux renameat2(RENAME_EXCHANGE). The original instance is intact
on any pre-commit failure. The separate LLM budget is never copied or reset.
The native vault contains the tokens; SQLite contains only vault references.
Input is unlinked only after a successful commit and an unchanged-file check.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import fcntl
import importlib
import importlib.util
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "opendot_private_import_helpers", Path(__file__).with_name("import_vault.py"))
_IO = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_IO)

MAX_INPUT_BYTES = 32768
UNIT_PATTERN = "noosphere-opendot-*.service"
NATIVE_REFS = {
    "SLACK_BOT_TOKEN": "{{vault:SLACK_BOT_TOKEN}}",
    "SLACK_APP_TOKEN": "{{vault:SLACK_APP_TOKEN}}",
}
STAGED_RECEIPT = {
    "ok": True, "status": "credentials_verified_e2e_pending",
    "bot_credentials_verified": True, "app_token_verified": False,
    "socket_mode_verified": False, "slack_e2e_verified": False,
    "llm_preserved": True, "secret_labels": sorted(NATIVE_REFS),
}
SAFE_WORKER_ERRORS = frozenset({
    "slack_bot_authentication_failed", "slack_workspace_mismatch", "slack_bot_identity_missing",
    "bot_identity_must_differ_from_owner", "llm_workspace_scope_mismatch",
    "prepared_native_instance_required", "unexpected_instance_credentials",
    "slack_already_attached", "provider_credential_changed", "unexpected_native_data_directory",
})


class AttachFailure(Exception):
    """Fixed non-sensitive failure code, never a provider exception."""


def fail(code: str):
    raise AttachFailure(code)


def _identity(value, prefix, code):
    if not isinstance(value, str) or not re.fullmatch(prefix + r"[A-Z0-9]{2,32}", value):
        fail(code)
    return value


def identifiers(team_id, channel_id, owner_user_id, app_id=None):
    result = {
        "team_id": _identity(team_id, "T", "invalid_team_id"),
        "channel_id": _identity(channel_id, "[CG]", "invalid_channel_id"),
        "owner_user_id": _identity(owner_user_id, "[UW]", "invalid_owner_user_id"),
    }
    if app_id:
        result["app_id"] = _identity(app_id, "A", "invalid_app_id")
    return result


def parse_input(raw: bytes):
    if not raw or len(raw) > MAX_INPUT_BYTES:
        fail("input_empty_or_oversized")
    try:
        data = json.loads(raw, object_pairs_hook=_IO._no_duplicates)
    except Exception:
        fail("invalid_or_duplicate_json")
    if (type(data) is not dict or set(data) != {"schema_version", "bot_token", "app_token"}
            or type(data["schema_version"]) is not int or data["schema_version"] != 1):
        fail("invalid_credential_schema")
    for name, prefix in (("bot_token", "xoxb-"), ("app_token", "xapp-")):
        value = data[name]
        if not isinstance(value, str) or not re.fullmatch(prefix + r"[A-Za-z0-9-]{10,8187}", value):
            fail("invalid_token_format")
    return data


def verify_bot_identity(bot_token, expected):
    from slack_sdk import WebClient
    silent = logging.Logger("noosphere.slack-attach.auth", level=logging.CRITICAL + 1)
    silent.disabled = True
    silent.propagate = False
    client = WebClient(token=bot_token, base_url="https://slack.com/api/", timeout=15,
                       retry_handlers=[], logger=silent)
    try:
        result = client.auth_test()
    except Exception:
        fail("slack_bot_authentication_failed")
    if result.get("ok") is not True or result.get("team_id") != expected["team_id"]:
        fail("slack_workspace_mismatch")
    bot = _identity(result.get("bot_id"), "B", "slack_bot_identity_missing")
    user = _identity(result.get("user_id"), "[UW]", "slack_bot_identity_missing")
    if user == expected["owner_user_id"]:
        fail("bot_identity_must_differ_from_owner")
    return bot, user


def slack_policy(expected, bot_id, user_id):
    result = {"version": 1, "team_id": expected["team_id"],
            "channel_ids": [expected["channel_id"]],
            "human_user_ids": [expected["owner_user_id"]],
            "self_bot_id": bot_id, "self_user_id": user_id,
            "peer_bot_ids": [], "peer_user_ids": [],
            "max_hops": 3, "max_turns_per_thread": 4, "max_text_chars": 4000}
    if "app_id" in expected:
        result.update(self_app_id=expected["app_id"], allow_peer_messages=False,
                      trusted_peers=[], max_dialog_seconds=900)
    return result


def _assert_stopped():
    try:
        result = subprocess.run(
            ["systemctl", "list-units", "--all", "--type=service",
             "--state=active,activating,reloading,deactivating", "--no-legend", "--plain", UNIT_PATTERN],
            capture_output=True, text=True, timeout=15, check=False,
            env={"PATH": os.defpath, "LANG": "C", "LC_ALL": "C"})
    except Exception:
        fail("unable_to_verify_stopped_pilot")
    if result.returncode != 0:
        fail("unable_to_verify_stopped_pilot")
    if result.stdout.strip():
        fail("pilot_must_be_stopped")


def _inspect_instance(instance: Path):
    if os.geteuid() != 0:
        fail("operator_root_required")
    _IO._outside_git(instance)
    descriptors = []
    try:
        for path in (instance.parent, instance):
            fd = _IO._directory_fd(path)
            descriptors.append(fd)
            _IO._private_directory(fd)
        receipt = json.loads((instance / "receipt.json").read_text())
        if receipt.get("agents") != 1 or receipt.get("provider") not in _IO.PROVIDERS:
            fail("prepared_single_instance_required")
        for path in [instance, *instance.rglob("*")]:
            info = path.lstat()
            if (not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
                    or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)
                    or info.st_mode & 0o007):
                fail("unsafe_instance_tree")
        data, config = instance / "data", instance / "config"
        data_info, config_info = data.stat(), config.stat()
        if (not data.is_dir() or stat.S_IMODE(data_info.st_mode) != 0o700
                or data_info.st_uid not in {0, 65534}
                or not config.is_dir() or config_info.st_uid != 0
                or stat.S_IMODE(config_info.st_mode) not in {0o700, 0o750}):
            fail("unsafe_instance_permissions")
        for name in ("vault.enc", "vault.key", "dot.db"):
            info = (data / name).lstat()
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
                fail("native_instance_files_required")
        for forbidden in ("vault.json", "vault.tmp"):
            if (data / forbidden).exists():
                fail("legacy_or_partial_vault_rejected")
        policy_path = config / "slack-policy.json"
        if policy_path.exists():
            fail("slack_already_attached")
        return data_info, config_info
    except AttachFailure:
        raise
    except Exception:
        fail("invalid_private_instance")
    finally:
        for fd in descriptors:
            os.close(fd)


def _clone_instance(instance, stage):
    shutil.copytree(instance, stage, dirs_exist_ok=True, symlinks=False)
    for source in [instance, *instance.rglob("*")]:
        destination = stage / source.relative_to(instance)
        info = source.lstat()
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            fail("instance_changed_during_copy")
        os.chown(destination, info.st_uid, info.st_gid)
        destination.chmod(stat.S_IMODE(info.st_mode))


def _exchange(left, right):
    """Publish the complete native instance in one filesystem operation."""
    if sys.platform != "linux":
        fail("atomic_directory_exchange_unavailable")
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, "renameat2", None)
    if rename is None:
        fail("atomic_directory_exchange_unavailable")
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(left), -100, os.fsencode(right), 2) != 0:
        fail("atomic_directory_exchange_failed")


def _sync_tree(root):
    paths = [root, *root.rglob("*")]
    for path in sorted(paths, key=lambda p: len(p.parts), reverse=True):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write_private_json(path, value, mode=0o600, gid=0):
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chown(path, 0, gid)
    path.chmod(mode)


def configure_native(source, stage, credentials, expected, verified_identity):
    """Only called in the clean isolated worker, against a disposable copy."""
    data, config = stage / "data", stage / "config"
    receipt = json.loads((stage / "receipt.json").read_text())
    provider = receipt.get("provider")
    if provider not in _IO.PROVIDERS:
        fail("prepared_native_instance_required")
    label = "LLM_" + provider.upper()
    data_info, config_info = data.stat(), config.stat()
    llm_policy = json.loads((config / "llm-policy.json").read_text())
    if llm_policy.get("slack_team_id") != expected["team_id"]:
        fail("llm_workspace_scope_mismatch")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(source))
    gatekeeper = importlib.import_module("opendot.gatekeeper")
    if Path(gatekeeper.__file__).absolute() != source / "opendot/gatekeeper.py":
        fail("unexpected_opendot_module")
    from opendot.db import db
    if gatekeeper.settings.DATA_DIR != data:
        fail("unexpected_native_data_directory")
    try:
        agents = db.q("SELECT id FROM agents")
        marker = db.kv_get("noosphere_lab", {})
        if len(agents) != 1 or marker.get("version") != 1 or marker.get("provider") != provider:
            fail("prepared_native_instance_required")
        original = gatekeeper.vault_all()
        if set(original) != {label} or not original[label]:
            fail("unexpected_instance_credentials")
        if db.kv_get("channel_config:slack", {}):
            fail("slack_already_attached")
        _IO._commit_with_gatekeeper(gatekeeper, {
            "SLACK_BOT_TOKEN": credentials["bot_token"], "SLACK_APP_TOKEN": credentials["app_token"]})
        if gatekeeper.vault_all().get(label) != original[label]:
            fail("provider_credential_changed")
        db.kv_set("channel_config:slack", dict(NATIVE_REFS))
        db.kv_set("noosphere_lab", {**marker, "slack_credentials_verified": True,
                                    "slack_ready": False, "slack_e2e_verified": False})
        bot_id, user_id = verified_identity
        _write_private_json(config / "slack-policy.json", slack_policy(expected, bot_id, user_id),
                            0o640 if config_info.st_mode & 0o050 else 0o600, config_info.st_gid)
        db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        db.conn.close()
    # Native vault replacement and SQLite sidecars may have been created by the
    # operator; restore the prepared runtime ownership without widening access.
    for path in [data, *data.rglob("*")]:
        if path.is_symlink():
            fail("unsafe_staged_data")
        os.chown(path, data_info.st_uid, data_info.st_gid)
        path.chmod(0o700 if path.is_dir() else 0o600)
    return dict(STAGED_RECEIPT)


def _worker(source_arg, stage_arg, expected):
    source, stage = _IO._source(source_arg), _IO._absolute(stage_arg)
    _inspect_instance(stage)
    credentials = parse_input(sys.stdin.buffer.read(MAX_INPUT_BYTES + 1))
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        identity = verify_bot_identity(credentials["bot_token"], expected)
        return configure_native(source, stage, credentials, expected, identity)


def attach_file(*, opendot_source, instance_dir, input_path, team_id, channel_id, owner_user_id,
                app_id=None):
    expected = identifiers(team_id, channel_id, owner_user_id, app_id)
    source = _IO._source(opendot_source)
    instance, incoming = _IO._absolute(instance_dir), _IO._absolute(input_path)
    _inspect_instance(instance)
    _IO._outside_git(incoming.parent)
    if incoming == instance or instance in incoming.parents:
        fail("input_must_be_outside_instance")
    input_parent = _IO._directory_fd(incoming.parent)
    input_fd = parent_fd = None
    stage = None
    committed = False
    try:
        _IO._private_directory(input_parent)
        input_fd = os.open(incoming.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=input_parent)
        initial = os.fstat(input_fd)
        _IO._private_regular(initial)
        if not 0 < initial.st_size <= MAX_INPUT_BYTES:
            fail("input_empty_or_oversized")
        raw = bytearray()
        while len(raw) <= MAX_INPUT_BYTES:
            part = os.read(input_fd, min(65536, MAX_INPUT_BYTES + 1 - len(raw)))
            if not part:
                break
            raw.extend(part)
        parse_input(bytes(raw))
        if _IO._fingerprint(os.fstat(input_fd)) != _IO._fingerprint(initial):
            fail("input_changed_during_read")
        parent_fd = _IO._directory_fd(instance.parent)
        fcntl.flock(parent_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _assert_stopped()
        stage = Path(tempfile.mkdtemp(prefix=".slack-attach-", dir=instance.parent))
        _clone_instance(instance, stage)
        environment = {"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                       "DOT_DATA_DIR": str(stage / "data"), "DOT_LANGUAGE": "en",
                       "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring"}
        completed = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).absolute()), "--_worker", str(source), str(stage),
             expected["team_id"], expected["channel_id"], expected["owner_user_id"],
             *([expected["app_id"]] if "app_id" in expected else [])],
            input=bytes(raw), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=stage, env=environment, timeout=60, check=False)
        if completed.returncode != 0:
            try:
                error = json.loads(completed.stderr) if len(completed.stderr) <= 1024 else {}
            except Exception:
                error = {}
            if (type(error) is dict and set(error) == {"ok", "error_code"}
                    and error["ok"] is False and error["error_code"] in SAFE_WORKER_ERRORS):
                fail(error["error_code"])
            fail("slack_verification_or_native_staging_failed")
        try:
            report = json.loads(completed.stdout)
        except Exception:
            fail("invalid_native_attachment_receipt")
        if report != STAGED_RECEIPT:
            fail("invalid_native_attachment_receipt")
        _sync_tree(stage)
        _assert_stopped()
        _exchange(instance, stage)
        committed = True
        report["native_configured"] = True
        try:
            os.fsync(parent_fd)
            report["durability_confirmed"] = True
        except OSError:
            report["durability_confirmed"] = False
        report["input_deleted"] = False
        try:
            current = os.stat(incoming.name, dir_fd=input_parent, follow_symlinks=False)
            if _IO._fingerprint(current) != _IO._fingerprint(initial):
                report["input_delete_status"] = "retained_changed_input"
            else:
                os.unlink(incoming.name, dir_fd=input_parent)
                os.fsync(input_parent)
                report["input_deleted"] = True
        except FileNotFoundError:
            report["input_delete_status"] = "input_already_absent"
        except OSError:
            report["input_delete_status"] = "retained_unlink_failed"
        try:
            shutil.rmtree(stage)
            stage = None
            report["old_instance_removed"] = True
        except OSError:
            report["old_instance_removed"] = False
        return report
    except AttachFailure:
        raise
    except Exception:
        fail("attachment_path_permission_or_worker_failure")
    finally:
        if stage is not None and not committed:
            with contextlib.suppress(OSError):
                shutil.rmtree(stage)
        for fd in (input_fd, input_parent, parent_fd):
            if fd is not None:
                os.close(fd)


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        fail("invalid_arguments")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    os.umask(0o077)
    try:
        if os.geteuid() != 0:
            fail("operator_root_required")
        if len(argv) in {6, 7} and argv[0] == "--_worker":
            report = _worker(argv[1], argv[2], identifiers(*argv[3:]))
        else:
            parser = SafeParser(description=__doc__)
            parser.add_argument("--opendot-source", required=True, type=Path)
            parser.add_argument("--instance-dir", required=True, type=Path)
            parser.add_argument("--input", required=True, type=Path)
            parser.add_argument("--team-id", required=True)
            parser.add_argument("--channel-id", required=True)
            parser.add_argument("--owner-user-id", required=True)
            parser.add_argument("--app-id")
            args = parser.parse_args(argv)
            report = attach_file(opendot_source=args.opendot_source, instance_dir=args.instance_dir,
                                 input_path=args.input, team_id=args.team_id, channel_id=args.channel_id,
                                 owner_user_id=args.owner_user_id, app_id=args.app_id)
        print(json.dumps(report, sort_keys=True))
        return 0
    except AttachFailure as error:
        code = str(error)
        if not re.fullmatch(r"[a-z_]{1,80}", code):
            code = "slack_attachment_failed"
        print(json.dumps({"ok": False, "error_code": code}), file=sys.stderr)
    except Exception:
        print(json.dumps({"ok": False, "error_code": "slack_attachment_failed"}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
