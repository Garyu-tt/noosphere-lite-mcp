#!/usr/bin/env python3
"""Run one prepared OpenDot pilot in a transient systemd filesystem sandbox.

This changes files only within the operator's staging directory. It does not
remount the host, create accounts, change other services, or enable a unit at boot.
The operator vault and the rest of the host filesystem are not mounted inside.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess


UID = GID = 65534


def build_command(root: Path, mode: str, case: str) -> list[str]:
    root = root.absolute()
    if os.geteuid() != 0 or root.is_symlink() or root.stat().st_mode & 0o077:
        raise ValueError("private_operator_root_required")
    instance = root / "instances/openrouter"
    receipt = json.loads((instance / "receipt.json").read_text())
    if receipt.get("agents") != 1 or receipt.get("provider") != "openrouter":
        raise ValueError("prepared_single_pilot_required")
    for path in (root / "upstream", root / ".venv-pilot", instance / "data",
                 instance / "config", root / "budget", root / "scripts/pilot_entry.py"):
        if not path.exists() or path.is_symlink():
            raise ValueError("expected_private_staging_layout_required")
    active = subprocess.run(["systemctl", "is-active", "noosphere-opendot-lab-r01.service"],
                            capture_output=True, text=True)
    if active.stdout.strip() in {"active", "activating", "reloading"}:
        raise ValueError("pilot_already_active")
    sandbox = root / "rootfs"
    sandbox.mkdir(mode=0o755, exist_ok=True)
    sandbox.chmod(0o755)
    for name in ("usr", "etc", "etc/ssl", "app", "env", "data", "config", "budget", "runner",
                 "run", "tmp", "dev", "proc", "sys"):
        path = sandbox / name
        if path.is_symlink():
            raise ValueError("sandbox_symlink_rejected")
        path.mkdir(mode=0o755, exist_ok=True)
        path.chmod(0o755)
    for name in ("bin", "sbin", "lib", "lib64"):
        path = sandbox / name
        target = "usr/" + name
        if path.is_symlink():
            if os.readlink(path) != target:
                raise ValueError("sandbox_link_changed")
        elif path.exists():
            raise ValueError("sandbox_layout_changed")
        else:
            path.symlink_to(target)
    for name in ("resolv.conf", "hosts", "nsswitch.conf"):
        dest = sandbox / "etc" / name
        if dest.is_symlink():
            raise ValueError("sandbox_etc_symlink_rejected")
        shutil.copyfile(Path("/etc") / name, dest)
        dest.chmod(0o644)
    for name, value in {
        "passwd": "root:x:0:0:root:/root:/usr/sbin/nologin\nnobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin\n",
        "group": "root:x:0:\nnogroup:x:65534:\n",
    }.items():
        path = sandbox / "etc" / name
        if path.is_symlink():
            raise ValueError("sandbox_etc_symlink_rejected")
        path.write_text(value)
        path.chmod(0o644)
    # Data and ledger are writable only to the unprivileged runtime. Their
    # root-owned 0700 ancestor prevents other host 'nobody' processes accessing them.
    for parent in (instance / "data", root / "budget"):
        for path in [parent, *parent.rglob("*")]:
            if path.is_symlink():
                raise ValueError("runtime_data_symlink_rejected")
            os.chown(path, UID, GID)
            path.chmod(0o700 if path.is_dir() else 0o600)
    for path in [instance / "config", *(instance / "config").rglob("*")]:
        if path.is_symlink():
            raise ValueError("runtime_config_symlink_rejected")
        os.chown(path, 0, GID)
        path.chmod(0o750 if path.is_dir() else 0o640)
    entry = root / "scripts/pilot_entry.py"
    entry.chmod(0o644)
    # Staging uses umask 077. Grant this runtime group read/traverse permission
    # only on public upstream code and installed dependencies, without following
    # symlinks into the host. The private operator ancestor stays 0700.
    for parent in (root / "upstream", root / ".venv-pilot"):
        for path in [parent, *parent.rglob("*")]:
            if path.is_symlink():
                continue
            execute = path.is_dir() or bool(path.stat().st_mode & 0o111)
            os.chown(path, 0, GID)
            path.chmod(0o750 if execute else 0o640)
    # Mount only this public source tree and virtualenv, never the operator scripts/vault.
    properties = {
        "User": str(UID), "Group": str(GID), "RootDirectory": str(sandbox),
        "WorkingDirectory": "/app", "UMask": "0077", "NoNewPrivileges": "yes",
        "PrivateTmp": "yes", "PrivateDevices": "yes", "ProtectSystem": "strict",
        "ProtectHome": "yes", "ProtectKernelTunables": "yes", "ProtectKernelModules": "yes",
        "ProtectControlGroups": "yes", "ProtectClock": "yes", "ProtectHostname": "yes",
        "ProtectProc": "invisible", "ProcSubset": "pid", "RestrictSUIDSGID": "yes",
        "LockPersonality": "yes", "CapabilityBoundingSet": "", "MemoryMax": "768M",
        "CPUQuota": "50%", "TasksMax": "128", "LimitCORE": "0", "Restart": "no",
        "RestrictAddressFamilies": "AF_UNIX AF_INET AF_INET6",
        "RuntimeMaxSec": "1800" if mode == "serve" else "150",
        "ReadWritePaths": "/data /budget /tmp /run",
        "BindReadOnlyPaths": " ".join([
            "/usr:/usr", "/etc/ssl/certs:/etc/ssl/certs",
            f"{root / 'upstream'}:/app", f"{root / '.venv-pilot'}:/env",
            f"{instance / 'config'}:/config", f"{entry}:/runner/pilot_entry.py",
        ]),
        "BindPaths": f"{instance / 'data'}:/data {root / 'budget'}:/budget",
    }
    unit = "noosphere-opendot-lab-r01" if mode == "serve" else f"noosphere-opendot-{mode}-{case}-r01"
    command = ["systemd-run", "--unit=" + unit, "--collect"]
    if mode != "serve":
        command.extend(["--wait", "--pipe"])
    for name, value in properties.items():
        command.append(f"--property={name}={value}")
    environment = {
        "PYTHONPATH": "/app", "PYTHONDONTWRITEBYTECODE": "1",
        "DOT_DATA_DIR": "/data", "DOT_TIMEZONE": "Europe/Kyiv", "DOT_MAX_STEPS": "3",
        "DOT_LLM_POLICY_FILE": "/config/llm-policy.json",
        "DOT_LLM_BUDGET_DB": "/budget/budget.sqlite3",
        "DOT_SLACK_TEST_POLICY_FILE": "/config/slack-policy.json",
        "LLM_MODEL": receipt["model"], "LLM_BASE_URL": "https://openrouter.ai/api/v1",
        "LLM_MAX_TOKENS": "256", "LLM_CONCURRENCY": "1",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
    }
    for name, value in environment.items():
        command.append(f"--setenv={name}={value}")
    command.extend(["/env/bin/python", "/runner/pilot_entry.py", mode, "--case", case])
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging-root", type=Path, required=True)
    parser.add_argument("mode", choices=["inspect", "smoke", "serve"])
    parser.add_argument("--case", choices=["transport", "architecture", "review"], default="transport")
    args = parser.parse_args()
    try:
        command = build_command(args.staging_root, args.mode, args.case)
    except Exception:
        print(json.dumps({"ok": False, "status": "sandbox_setup_failed"}))
        raise SystemExit(2) from None
    raise SystemExit(subprocess.run(command, check=False).returncode)


if __name__ == "__main__":
    main()
