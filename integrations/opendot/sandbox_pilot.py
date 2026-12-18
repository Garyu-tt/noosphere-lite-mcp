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
import shutil
import socket
import subprocess
from pathlib import Path

UID = GID = 65534
PROVIDERS = ("openrouter", "kilo", "sea_lion", "opentyphoon", "routeway", "gemini",
             "cloudflare", "nvidia", "requesty", "aihubmix", "ollama", "pollinations",
             "kiwi", "agnes", "cohere", "mistral", "aionlabs")


def unit_name(provider: str) -> str:
    if provider not in PROVIDERS:
        raise ValueError("unknown_provider")
    return "noosphere-opendot-lab-r01" if provider == "openrouter" else f"noosphere-opendot-{provider}-r01"


def _check_available_port(port: int) -> None:
    # Match the asyncio TCP listener: a closed connection in TIME_WAIT is not
    # a live service. SO_REUSEADDR still rejects an active listening socket.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
        check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        check.bind(("127.0.0.1", port))


def runtime_contract(instance: Path, provider: str) -> tuple[dict, dict]:
    """Require an explicit, single activated route; native guard validates its proof again."""
    if provider not in PROVIDERS:
        raise ValueError("unknown_provider")
    receipt = json.loads((instance / "receipt.json").read_text())
    policy = json.loads((instance / "config/llm-policy.json").read_text())
    if receipt.get("agents") != 1 or receipt.get("provider") != provider:
        raise ValueError("prepared_single_instance_required")
    if receipt.get("enabled") is False or receipt.get("inference_allowed") is False:
        raise ValueError("instance_disabled")
    routes = policy.get("providers")
    if policy.get("enabled") is not True or not isinstance(routes, list) or len(routes) != 1:
        raise ValueError("single_active_policy_required")
    route = routes[0]
    if (route.get("provider") != provider or not route.get("model")
            or receipt.get("model") != route.get("model")
            or receipt.get("base_url", route.get("base_url")) != route.get("base_url")):
        raise ValueError("instance_policy_mismatch")
    output = route.get("limits", {}).get("max_output_tokens")
    hard_output_limit = 4096 if provider in {"openrouter", "kilo", "requesty"} else 1024
    if type(output) is not int or not 1 <= output <= hard_output_limit:
        raise ValueError("invalid_output_limit")
    return receipt, route


def build_command(root: Path, mode: str, case: str, provider: str = "openrouter", *,
                  runtime_seconds: int | None = None,
                  managed_lifecycle: bool = False) -> list[str]:
    service = unit_name(provider)
    if mode not in {"inspect", "smoke", "serve"} or case not in {"transport", "architecture", "review"}:
        raise ValueError("invalid_mode_or_case")
    if type(managed_lifecycle) is not bool:
        raise ValueError("invalid_managed_lifecycle")
    if managed_lifecycle and (mode != "serve" or runtime_seconds is not None):
        raise ValueError("managed_lifecycle_serve_only")
    serve_seconds = 1800
    if runtime_seconds is not None:
        if mode != "serve":
            raise ValueError("runtime_seconds_serve_only")
        if type(runtime_seconds) is not int or not 1 <= runtime_seconds <= 86400:
            raise ValueError("invalid_runtime_seconds")
        serve_seconds = runtime_seconds
    root = root.absolute()
    if (os.geteuid() != 0 or root.resolve() != root or root.is_symlink()
            or root.stat().st_mode & 0o077):
        raise ValueError("private_operator_root_required")
    instance = root / "instances" / provider
    if instance.resolve() != instance or instance.is_symlink():
        raise ValueError("instance_symlink_rejected")
    receipt, route = runtime_contract(instance, provider)
    # Never silently substitute a fresh counter for the preparer's chosen ledger.
    environment_file = instance / "config/runtime.env"
    configured = {}
    for line in environment_file.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            name, value = line.split("=", 1)
            if name in configured:
                raise ValueError("duplicate_runtime_setting")
            configured[name] = json.loads(value) if value.startswith('"') else value
    if configured.get("DOT_LLM_BUDGET_DB") != str(root / "budget/budget.sqlite3"):
        raise ValueError("shared_budget_path_mismatch")
    if (root / "upstream/.env").exists() or (root / "upstream/.env").is_symlink():
        raise ValueError("shared_dotenv_rejected")
    for path in (root / "upstream", root / ".venv-pilot", instance / "data",
                 instance / "config", root / "budget", root / "scripts/pilot_entry.py"):
        if not path.exists() or path.is_symlink():
            raise ValueError("expected_private_staging_layout_required")
    active = subprocess.run(["systemctl", "is-active", service + ".service"],
                            capture_output=True, text=True)
    if active.returncode not in {0, 3, 4}:
        raise ValueError("unit_state_unavailable")
    if active.stdout.strip() in {"active", "activating", "reloading"}:
        raise ValueError("pilot_already_active")
    port = 7891 + PROVIDERS.index(provider)
    if mode == "serve":
        _check_available_port(port)
    sandbox = root / ("rootfs" if provider == "openrouter" else f"rootfs-{provider}")
    if sandbox.is_symlink() or sandbox.resolve() != sandbox:
        raise ValueError("sandbox_symlink_rejected")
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
        "PrivateTmp": "yes", "PrivateDevices": "yes", "PrivatePIDs": "yes", "PrivateIPC": "yes",
        "ProtectSystem": "strict",
        "ProtectHome": "yes", "ProtectKernelTunables": "yes", "ProtectKernelModules": "yes",
        "ProtectControlGroups": "yes", "ProtectClock": "yes", "ProtectHostname": "yes",
        "ProtectProc": "invisible", "ProcSubset": "pid", "RestrictSUIDSGID": "yes",
        "LockPersonality": "yes", "CapabilityBoundingSet": "", "MemoryMax": "768M",
        "CPUQuota": "50%", "TasksMax": "128", "LimitCORE": "0", "Restart": "no",
        "RestrictAddressFamilies": "AF_UNIX AF_INET AF_INET6",
        "RuntimeMaxSec": ("infinity" if managed_lifecycle else str(serve_seconds))
                         if mode == "serve" else "150",
        "ReadWritePaths": "/data /budget /tmp /run",
        "BindReadOnlyPaths": " ".join([
            "/usr:/usr", "/etc/ssl/certs:/etc/ssl/certs",
            f"{root / 'upstream'}:/app", f"{root / '.venv-pilot'}:/env",
            f"{instance / 'config'}:/config", f"{entry}:/runner/pilot_entry.py",
        ]),
        "BindPaths": f"{instance / 'data'}:/data {root / 'budget'}:/budget",
    }
    unit = service if mode == "serve" else f"noosphere-opendot-{provider}-{mode}-{case}-r01"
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
        "LLM_MODEL": receipt["model"], "LLM_BASE_URL": route["base_url"],
        "LLM_MAX_TOKENS": str(route["limits"]["max_output_tokens"]), "LLM_CONCURRENCY": "1",
        "DOT_PORT": str(port),
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
    }
    for name, value in environment.items():
        command.append(f"--setenv={name}={value}")
    command.extend(["/env/bin/python", "/runner/pilot_entry.py", mode, "--case", case,
                    "--provider", provider, "--port", str(port)])
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging-root", type=Path, required=True)
    parser.add_argument("mode", choices=["inspect", "smoke", "serve"])
    parser.add_argument("--case", choices=["transport", "architecture", "review"], default="transport")
    parser.add_argument("--provider", choices=PROVIDERS, default="openrouter")
    parser.add_argument("--runtime-seconds", type=int, metavar="SECONDS",
                        help="serve only: process lifetime 1..86400 seconds (default: 1800); "
                             "does not extend model proof expiry or budgets")
    parser.add_argument("--managed-lifecycle", action="store_true",
                        help="serve only: owned process supervisor controls lifetime; "
                             "does not change model proofs, budgets, or job recovery")
    args = parser.parse_args()
    try:
        command = build_command(args.staging_root, args.mode, args.case, args.provider,
                                runtime_seconds=args.runtime_seconds,
                                managed_lifecycle=args.managed_lifecycle)
    except Exception:
        print(json.dumps({"ok": False, "status": "sandbox_setup_failed"}))
        raise SystemExit(2) from None
    raise SystemExit(subprocess.run(command, check=False).returncode)


if __name__ == "__main__":
    main()
