#!/usr/bin/env python3
"""Activate one stopped native instance using an already reviewed free-only policy.

This is an operator configuration transaction, not a runtime or proof generator.
The input policy must be built from current provider evidence and, where needed,
the owner's account attestation. No inference or other network call is performed.
All lab units must be stopped; the existing shared ledger is never reset.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("native_attach_helpers", Path(__file__).with_name("attach_slack.py"))
HELPERS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HELPERS)


def activate_native(source: Path, stage: Path, provider: str, policy: dict, budget: Path):
    """Called in a clean process with only the stopped instance copy mounted logically."""
    sys.path.insert(0, str(source))
    from opendot import gatekeeper
    from opendot.db import db
    from opendot.ext.profiles import get_profile, save_profile
    from opendot.llm_policy import parse_policy
    from opendot.scheduler import heartbeat_enabled

    parsed = parse_policy(policy, str(budget))
    if len(parsed.routes) != 1 or parsed.routes[0].provider != provider:
        raise ValueError("single_own_route_required")
    route = parsed.routes[0]
    label = "LLM_" + provider.upper()
    agents = db.q("SELECT * FROM agents")
    marker = db.kv_get("noosphere_lab", {})
    if len(agents) != 1 or marker.get("provider") != provider or marker.get("version") != 1:
        raise ValueError("native_instance_mismatch")
    agent = agents[0]
    if heartbeat_enabled(agent["id"]) or db.one("SELECT id FROM automations WHERE enabled=1 LIMIT 1"):
        raise ValueError("unexpected_automation")
    if any(v != "deny" for v in gatekeeper.policy_for(agent["id"]).values()):
        raise ValueError("tools_must_be_denied")
    vault = gatekeeper.vault_all()
    if not vault.get(label) or not set(vault) <= {label, "SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"}:
        raise ValueError("own_credential_required")
    old = get_profile(db.kv_get(f"profile:{agent['id']}"))
    if not old or old.get("api_key") != "{{vault:" + label + "}}":
        raise ValueError("native_profile_mismatch")
    name = provider + "-free-lab"
    save_profile({"name": name, "model": route.model, "base_url": route.base_url,
                  "api_key": "{{vault:" + label + "}}"})
    db.kv_set(f"profile:{agent['id']}", name)
    db.kv_set("noosphere_lab", {**marker, "enabled": True, "inference_allowed": True})
    db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.conn.close()
    receipt = json.loads((stage / "receipt.json").read_text())
    receipt.update(enabled=True, inference_allowed=True, model=route.model, base_url=route.base_url,
                   profile_name=name, credential_label=label, blocked_reasons=[])
    for path, value in ((stage / "receipt.json", receipt),
                        (stage / "config/llm-policy.json", policy)):
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    return {"ok": True, "provider": provider, "profile_name": name, "model": route.model,
            "base_url": route.base_url, "inference_allowed": True, "generation_requests": 0}


def activate(root: Path, provider: str, policy_file: Path):
    if os.geteuid() != 0 or root.resolve() != root or root.stat().st_mode & 0o077:
        raise ValueError("private_operator_root_required")
    parent = root / "instances"
    if parent.resolve() != parent:
        raise ValueError("canonical_instances_directory_required")
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _activate_locked(root, provider, policy_file)
    finally:
        os.close(fd)


def _activate_locked(root: Path, provider: str, policy_file: Path):
    if os.geteuid() != 0 or root.resolve() != root or root.stat().st_mode & 0o077:
        raise ValueError("private_operator_root_required")
    if provider not in HELPERS._IO.PROVIDERS:
        raise ValueError("unknown_provider")
    instance, budget = root / "instances" / provider, root / "budget/budget.sqlite3"
    if (root / "upstream/.env").exists() or (root / "upstream/.env").is_symlink():
        raise ValueError("shared_dotenv_rejected")
    if instance.resolve() != instance or budget.resolve() != budget or not budget.is_file():
        raise ValueError("existing_canonical_layout_required")
    settings = {}
    for line in (instance / "config/runtime.env").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            key, value = line.split("=", 1)
            if key in settings:
                raise ValueError("duplicate_runtime_setting")
            settings[key] = json.loads(value) if value.startswith('"') else value
    if settings.get("DOT_LLM_BUDGET_DB") != str(budget):
        raise ValueError("shared_budget_path_mismatch")
    for path in [instance, *instance.rglob("*")]:
        info = path.lstat()
        if (not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
                or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1) or info.st_mode & 0o007):
            raise ValueError("unsafe_instance")
    policy = json.loads(policy_file.read_text())
    HELPERS._assert_stopped()
    stage = Path(tempfile.mkdtemp(prefix=".activation-", dir=instance.parent))
    exchanged = False
    try:
        HELPERS._clone_instance(instance, stage)
        environment = {"PATH": os.defpath, "LANG": "C.UTF-8", "DOT_DATA_DIR": str(stage / "data"),
                       "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
                       "LITELLM_LOCAL_MODEL_COST_MAP": "True", "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run([sys.executable, "-I", str(Path(__file__).absolute()), "--worker",
            str(root / "upstream"), str(stage), provider, str(budget)], input=json.dumps(policy).encode(),
            capture_output=True, env=environment, cwd=stage, timeout=60, check=False)
        if result.returncode != 0:
            raise ValueError("native_activation_failed")
        receipt = json.loads(result.stdout)
        if receipt.get("ok") is not True or receipt.get("provider") != provider:
            raise ValueError("activation_receipt_invalid")
        (stage / "config/runtime.env").write_text(
            "DOT_DATA_DIR=" + json.dumps(str(instance / "data")) + "\n" +
            "DOT_LLM_POLICY_FILE=" + json.dumps(str(instance / "config/llm-policy.json")) + "\n" +
            "DOT_LLM_BUDGET_DB=" + json.dumps(str(budget)) + "\n")
        for parent in ("data", "config"):
            original = (instance / parent).stat()
            for path in [stage / parent, *(stage / parent).rglob("*")]:
                os.chown(path, original.st_uid, original.st_gid)
                path.chmod((stat.S_IMODE(original.st_mode) if path.is_dir() else
                            0o640 if parent == "config" and original.st_mode & 0o050 else 0o600))
        (stage / "receipt.json").chmod(0o600)
        HELPERS._sync_tree(stage)
        HELPERS._assert_stopped()
        HELPERS._exchange(instance, stage)
        exchanged = True
        receipt["committed"] = True
        receipt["durability_confirmed"] = False
        receipt["old_instance_removed"] = False
        try:
            fd = os.open(instance.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
                receipt["durability_confirmed"] = True
            finally:
                os.close(fd)
        except OSError:
            pass  # The exchange is already committed; never claim it rolled back.
        try:
            shutil.rmtree(stage)
            receipt["old_instance_removed"] = True
        except OSError:
            pass
        return receipt
    finally:
        if not exchanged:
            shutil.rmtree(stage, ignore_errors=True)


def main():
    os.umask(0o077)
    try:
        if len(sys.argv) == 6 and sys.argv[1] == "--worker":
            with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                result = activate_native(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4],
                                         json.load(sys.stdin), Path(sys.argv[5]))
        else:
            parser = argparse.ArgumentParser(description=__doc__)
            parser.add_argument("--staging-root", type=Path, required=True)
            parser.add_argument("--provider", choices=sorted(HELPERS._IO.PROVIDERS), required=True)
            parser.add_argument("--policy", type=Path, required=True)
            args = parser.parse_args()
            result = activate(args.staging_root.absolute(), args.provider, args.policy)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception:
        print(json.dumps({"ok": False, "error": "activation_failed_no_model_request"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
