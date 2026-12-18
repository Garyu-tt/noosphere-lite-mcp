#!/usr/bin/env python3
"""Run the optional shared Slack connection in the existing isolated lab.

Only public transport code/dependencies, its Slack credentials, distinct native
transport credentials, and routing receipts are mounted. No provider vault,
native database, shared token ledger, repository, or admin credential is exposed.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import stat
import subprocess
from pathlib import Path

UID = GID = 65534
UNIT = "noosphere-opendot-slack-transport-r03"


def _check_available_port(port: int) -> None:
    # Match aiohttp/asyncio's TCP listener without sharing a live listener.
    # A previous health connection may leave this address in TIME_WAIT.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
        check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        check.bind(("127.0.0.1", port))


def build_command(root: Path, action: str, *, runtime_seconds: int | None = None,
                  managed_lifecycle: bool = False) -> list[str]:
    if action not in {"check", "serve"}:
        raise ValueError("invalid_action")
    if type(managed_lifecycle) is not bool:
        raise ValueError("invalid_managed_lifecycle")
    if managed_lifecycle and (action != "serve" or runtime_seconds is not None):
        raise ValueError("managed_lifecycle_serve_only")
    serve_seconds = 1800
    if runtime_seconds is not None:
        if action != "serve":
            raise ValueError("runtime_seconds_serve_only")
        if type(runtime_seconds) is not int or not 1 <= runtime_seconds <= 86400:
            raise ValueError("invalid_runtime_seconds")
        serve_seconds = runtime_seconds
    root = root.absolute()
    if (os.geteuid() != 0 or root.resolve() != root or root.is_symlink()
            or root.stat().st_mode & 0o077):
        raise ValueError("private_operator_root_required")
    relay = root / "shared-transport"
    script = root / "scripts/shared_slack_transport.py"
    for path in (relay, relay / "config", relay / "data", script, root / ".venv-pilot"):
        if not path.exists() or path.is_symlink() or path.resolve() != path:
            raise ValueError("canonical_transport_layout_required")
    config = json.loads((relay / "config/transport.json").read_text())
    port = config.get("listen_port")
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("invalid_listen_port")
    active = subprocess.run(["systemctl", "is-active", UNIT + ".service"],
                            capture_output=True, text=True)
    if active.returncode not in {0, 3, 4} or active.stdout.strip() in {
            "active", "activating", "reloading"}:
        raise ValueError("transport_active_or_unknown")
    if action == "serve":
        _check_available_port(port)
    # Native instances using this shared app must not also own Socket Mode.
    for row in config.get("instances", []):
        if row.get("enabled") is not True:
            continue
        slug = row.get("instance_id")
        if type(slug) is not str or not slug.replace("_", "").isalnum():
            raise ValueError("invalid_instance")
        native = root / "instances" / slug / "config/slack-policy.json"
        policy = json.loads(native.read_text())
        transport = policy.get("transport", {})
        if (transport.get("namespace") != "shared_slack_transport"
                or transport.get("instance_id") != slug
                or transport.get("outbound_url") !=
                f"http://127.0.0.1:{port}/transport/slack/v1/outbound"):
            raise ValueError("native_shared_transport_required")
    for parent in (relay / "config", relay / "data"):
        for path in [parent, *parent.rglob("*")]:
            info = path.lstat()
            if (not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
                    or (path.is_file() and info.st_nlink != 1)):
                raise ValueError("unsafe_private_transport_file")
            os.chown(path, UID, GID)
            path.chmod(0o700 if path.is_dir() else 0o600)
    sandbox = root / "rootfs-slack-transport"
    if sandbox.is_symlink() or sandbox.resolve() != sandbox:
        raise ValueError("sandbox_symlink_rejected")
    sandbox.mkdir(mode=0o755, exist_ok=True)
    sandbox.chmod(0o755)
    for name in ("usr", "etc", "etc/ssl", "app", "env", "config", "data", "run", "tmp",
                 "dev", "proc", "sys"):
        path = sandbox / name
        if path.is_symlink():
            raise ValueError("sandbox_symlink_rejected")
        path.mkdir(mode=0o755, exist_ok=True)
        path.chmod(0o755)
    for name in ("bin", "sbin", "lib", "lib64"):
        path, target = sandbox / name, "usr/" + name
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
            raise ValueError("sandbox_symlink_rejected")
        shutil.copyfile(Path("/etc") / name, dest)
        dest.chmod(0o644)
    for name, value in {
        "passwd": "root:x:0:0:root:/root:/usr/sbin/nologin\nnobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin\n",
        "group": "root:x:0:\nnogroup:x:65534:\n",
    }.items():
        path = sandbox / "etc" / name
        if path.is_symlink():
            raise ValueError("sandbox_symlink_rejected")
        path.write_text(value)
        path.chmod(0o644)
    script.chmod(0o644)
    properties = {
        "User": str(UID), "Group": str(GID), "RootDirectory": str(sandbox),
        "WorkingDirectory": "/app", "UMask": "0077", "NoNewPrivileges": "yes",
        "PrivateTmp": "yes", "PrivateDevices": "yes", "PrivatePIDs": "yes", "PrivateIPC": "yes",
        "ProtectSystem": "strict", "ProtectHome": "yes", "ProtectKernelTunables": "yes",
        "ProtectKernelModules": "yes", "ProtectControlGroups": "yes", "ProtectClock": "yes",
        "ProtectHostname": "yes", "ProtectProc": "invisible", "ProcSubset": "pid",
        "RestrictSUIDSGID": "yes", "LockPersonality": "yes", "CapabilityBoundingSet": "",
        "MemoryMax": "256M", "CPUQuota": "25%", "TasksMax": "64", "LimitCORE": "0",
        "Restart": "no", "RestrictAddressFamilies": "AF_UNIX AF_INET AF_INET6",
        "TimeoutStopSec": "15", "KillMode": "control-group", "SendSIGKILL": "yes",
        "RuntimeMaxSec": ("infinity" if managed_lifecycle else str(serve_seconds))
                         if action == "serve" else "30",
        "ReadWritePaths": "/data /tmp /run",
        "BindReadOnlyPaths": " ".join([
            "/usr:/usr", "/etc/ssl/certs:/etc/ssl/certs",
            f"{root / '.venv-pilot'}:/env", f"{script}:/app/shared_slack_transport.py",
            f"{relay / 'config'}:/config",
        ]),
        "BindPaths": f"{relay / 'data'}:/data",
        "UnsetEnvironment": "HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy PYTHONPATH",
    }
    command = ["systemd-run", "--unit=" + (UNIT if action == "serve" else UNIT + "-check"),
               "--collect"]
    if action == "check":
        command.extend(["--wait", "--pipe"])
    for name, value in properties.items():
        command.append(f"--property={name}={value}")
    command.extend(["--setenv=PYTHONDONTWRITEBYTECODE=1", "/env/bin/python", "-I", "-c",
        "import os,runpy,sys; assert os.getpid()==1 and os.geteuid()!=0; "
        "sys.argv=['shared_slack_transport.py'," + repr(action) + ", '--config', '/config/transport.json']; "
        "runpy.run_path('/app/shared_slack_transport.py',run_name='__main__')"])
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging-root", type=Path, required=True)
    parser.add_argument("action", choices=("check", "serve"))
    parser.add_argument("--runtime-seconds", type=int, metavar="SECONDS",
                        help="serve only: process lifetime 1..86400 seconds (default: 1800); "
                             "does not extend model proof expiry or budgets")
    parser.add_argument("--managed-lifecycle", action="store_true",
                        help="serve only: owned process supervisor controls lifetime; "
                             "does not change model proofs, budgets, or job recovery")
    args = parser.parse_args()
    try:
        command = build_command(args.staging_root, args.action, runtime_seconds=args.runtime_seconds,
                                managed_lifecycle=args.managed_lifecycle)
    except Exception:
        print(json.dumps({"ok": False, "error": "transport_sandbox_setup_failed"}))
        return 2
    return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
