"""Supervise only the operator's existing isolated OpenDot services.

This is process lifecycle control, not a task scheduler. It never imports native
OpenDot, reads a vault, changes a model proof, repairs a token ledger, or replays a
job. Native recovery and inference admission remain the native runtime's job.
Installation is a separate, manifest-bound operator action; preparing files does
not enable or start any systemd unit.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import http.client
import json
import math
import os
import re
import select
import signal
import stat
import subprocess
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

PROVIDERS = ("openrouter", "kilo", "sea_lion", "opentyphoon", "routeway", "gemini",
             "cloudflare", "nvidia", "requesty", "aihubmix", "ollama", "pollinations",
             "kiwi", "agnes", "cohere", "mistral", "aionlabs")
MANAGER_UNIT = "noosphere-opendot-lifecycle-r04.service"
MAINTENANCE_UNIT = "noosphere-opendot-maintenance-r04.service"
MAINTENANCE_TIMER = "noosphere-opendot-maintenance-r04.timer"
COORDINATION_UNIT = "noosphere-opendot-coordination-r04.service"
COORDINATION_TIMER = "noosphere-opendot-coordination-r04.timer"
KNOWLEDGE_UNIT = "noosphere-opendot-knowledge-r04.service"
KNOWLEDGE_TIMER = "noosphere-opendot-knowledge-r04.timer"
TRANSPORT_UNIT = "noosphere-opendot-slack-transport-r03.service"
AUTO_MAINTENANCE = ("openrouter", "kilo", "routeway", "requesty")
KNOWLEDGE_MEMORY_MODULE = Path("/srv/mirbi/memory/homes/mirbi/mirbi-infra/memory_store.py")
KNOWLEDGE_UNIFIED_MODULE = Path("/srv/mirbi/memory/homes/mirbi/.cache/servitor-lab/unified_knowledge.py")
KNOWLEDGE_DATABASE = Path("/srv/mirbi/memory/homes/mirbi/.cache/servitor-lab/state/noosphere/knowledge.sqlite3")
KNOWLEDGE_OBJECTS = Path("/srv/mirbi/memory/objects")
QUOTA_SOURCE = "https://openrouter.ai/api/v1/key"
# Keep only the maintainer's fixed codes, never an exception or an API body.
# An offline contract test checks this enum against that reviewed source.
MAINTENANCE_REASONS = frozenset({
    "invalid_arguments", "invalid_policy", "policy_disabled", "single_route_required",
    "unsupported_route", "human_evidence_required", "credential_binding_mismatch",
    "credential_unavailable", "credential_changed", "enrollment_required",
    "enrollment_exists", "enrollment_invalid", "policy_contract_changed", "unsafe_path",
    "private_file_required", "operator_directory_required", "policy_changed_during_check",
    "native_guard_unavailable", "metadata_endpoint_not_allowed", "metadata_unavailable",
    "metadata_status_not_ok", "metadata_redirect_rejected", "metadata_too_large",
    "metadata_invalid_json", "metadata_stale", "metadata_request_limit",
    "metadata_logging_not_allowed", "catalog_invalid", "model_missing_or_duplicate",
    "model_not_available", "price_not_zero", "price_schema_unknown",
    "output_cap_not_supported", "model_context_too_small", "public_terms_unverified",
    "byok_boundary_unverified", "account_auth_denied", "account_metadata_unknown",
    "provider_quota_exhausted", "key_expired", "persistence_failed",
    "fresh_public_route_evidence",
})
INSTALL_DIRECTORY = Path("/etc/systemd/system")
CADENCE = 30
STARTUP_GRACE = 90
STABLE_SECONDS = 300
MAX_ATTEMPTS = 5
ATTEMPT_WINDOW = 3600
BACKOFF_BASE = 15
BACKOFF_MAX = 300
HEALTH_FAILURES = 3
STOP_GRACE_SECONDS = 6
STOP_POLL_SECONDS = 0.1
CODE_FILES = ("service_manager.py", "sandbox_pilot.py", "sandbox_transport.py")
CLEAN_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "PYTHONDONTWRITEBYTECODE": "1"}
ROOT_UID = 0
PROPERTIES = ("Id", "LoadState", "ActiveState", "SubState", "MainPID", "InvocationID",
              "User", "Group", "RootDirectory", "WorkingDirectory", "FragmentPath",
              "ExecStart", "BindPaths", "BindReadOnlyPaths", "NoNewPrivileges",
              "PrivatePIDs", "PrivateIPC", "ProtectSystem", "Restart")
STATUSES = {"new", "paused", "ready", "starting", "unhealthy", "backoff", "starting_requested",
            "start_failed", "ownership_blocked", "state_unavailable", "configuration_changed"}


class LifecycleBlocked(Exception):
    """Fixed local diagnostic only; exception text from dependencies is not exposed."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise LifecycleBlocked(code)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def _json(raw: bytes):
    try:
        return json.loads(raw, object_pairs_hook=_pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except LifecycleBlocked:
        raise
    except (ValueError, UnicodeError, TypeError):
        raise LifecycleBlocked("invalid_json") from None


def _bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode()


def _read(path: Path, *, private: bool = True, limit: int = 1024 * 1024,
          owners: tuple[int, ...] | None = None) -> bytes:
    """Read one root-owned regular file without following a final symlink."""
    require(path.is_absolute() and path.resolve() == path, "noncanonical_path")
    owners = (ROOT_UID,) if owners is None else owners
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid in owners,
                    "unsafe_operator_file")
            require(not (info.st_mode & (0o077 if private else 0o022)), "unsafe_operator_mode")
            require(info.st_size <= limit, "operator_file_too_large")
            data = handle.read(limit + 1)
            require(len(data) <= limit, "operator_file_too_large")
            return data
    except LifecycleBlocked:
        raise
    except OSError:
        raise LifecycleBlocked("operator_file_unavailable") from None


def _directory(path: Path, *, private: bool = True) -> None:
    require(path.is_absolute() and path.resolve() == path and not path.is_symlink(),
            "noncanonical_directory")
    info = path.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == ROOT_UID
            and not info.st_mode & (0o077 if private else 0o022), "unsafe_operator_directory")


def _atomic(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    _directory(path.parent, private=mode == 0o600)
    if path.exists() or path.is_symlink():
        _read(path, private=mode == 0o600)
    fd, temporary = tempfile.mkstemp(prefix=".opendot-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


@contextlib.contextmanager
def _lock(path: Path, *, nonblocking: bool = False):
    _directory(path.parent)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == ROOT_UID
                and not info.st_mode & 0o077, "unsafe_lifecycle_lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        except BlockingIOError:
            raise LifecycleBlocked("manager_already_running") from None
        yield
    finally:
        os.close(fd)


def operator_root(value: Path) -> Path:
    root = value.absolute()
    require(os.geteuid() == 0, "operator_root_required")
    require(str(root) != "/" and re.fullmatch(r"/[A-Za-z0-9_./-]+", str(root)) is not None
            and "%" not in str(root), "invalid_staging_path")
    _directory(root)
    return root


def unit_name(target: str) -> str:
    if target == "transport":
        return TRANSPORT_UNIT
    require(target in PROVIDERS, "unknown_target")
    return ("noosphere-opendot-lab-r01.service" if target == "openrouter"
            else f"noosphere-opendot-{target}-r01.service")


def validate_config(value) -> dict:
    required = {"schema_version", "providers", "transport"}
    require(isinstance(value, dict) and required <= set(value) <= required | {
        "maintenance", "coordination", "knowledge"}
            and type(value["schema_version"]) is int and value["schema_version"] == 1,
            "invalid_lifecycle_config")
    providers = value["providers"]
    require(isinstance(providers, list) and len(providers) <= len(PROVIDERS)
            and all(type(x) is str and x in PROVIDERS for x in providers)
            and len(set(providers)) == len(providers), "invalid_provider_list")
    require(type(value["transport"]) is bool and (providers or value["transport"]),
            "empty_lifecycle_config")
    maintenance = value.get("maintenance", [])
    require(isinstance(maintenance, list) and all(type(x) is str and x in AUTO_MAINTENANCE
            and x in providers for x in maintenance) and len(maintenance) == len(set(maintenance)),
            "invalid_maintenance_list")
    require(type(value.get("coordination", False)) is bool
            and (not value.get("coordination") or bool(providers)), "invalid_coordination_config")
    require(type(value.get("knowledge", False)) is bool and (
            not value.get("knowledge") or value.get("coordination") is True
            and "openrouter" in providers), "invalid_knowledge_config")
    return value


def prepare(root: Path, providers: list[str], transport: bool, *, maintenance=None,
            coordination: bool = False, knowledge: bool = False) -> dict:
    root = operator_root(root)
    config = {"schema_version": 1, "providers": providers, "transport": transport}
    if maintenance is not None:
        config["maintenance"] = maintenance
    require(type(coordination) is bool, "invalid_coordination_config")
    if coordination:
        config["coordination"] = True
    require(type(knowledge) is bool, "invalid_knowledge_config")
    if knowledge:
        config["knowledge"] = True
    config = validate_config(config)
    directory = root / "lifecycle"
    if not directory.exists():
        directory.mkdir(mode=0o700)
    _directory(directory)
    path = directory / "config.json"
    if path.exists() or path.is_symlink():
        require(validate_config(_json(_read(path))) == config, "configuration_already_exists")
    else:
        _atomic(path, _bytes(config))
    if config.get("maintenance"):
        enrollments = directory / "enrollments"
        if not enrollments.exists():
            enrollments.mkdir(mode=0o700)
        _directory(enrollments)
    if config.get("coordination"):
        coordinator = directory / "coordinator"
        if not coordinator.exists():
            coordinator.mkdir(mode=0o700)
        _directory(coordinator)
    if config.get("knowledge"):
        publication = directory / "shared-knowledge"
        if not publication.exists():
            publication.mkdir(mode=0o700)
        _directory(publication)
    return {"status": "lifecycle_prepared", "providers": providers, "transport": transport,
            "maintenance": config.get("maintenance", []), "services_started": False,
            "coordination": config.get("coordination", False),
            "knowledge": config.get("knowledge", False), "boot_enabled": False}


def _mounts(value: str) -> set[tuple[str, str]] | None:
    result = set()
    for item in value.split():
        fields = item.split(":")
        if len(fields) not in {2, 3} or (len(fields) == 3 and fields[2] != "rbind"):
            return None
        pair = tuple(fields[:2])
        if pair in result:
            return None
        result.add(pair)
    return result


def expected(root: Path, target: str) -> dict:
    """Full service identity; a similar name alone never authorizes control."""
    shared = {(str(root / ".venv-pilot"), "/env"), ("/usr", "/usr"),
              ("/etc/ssl/certs", "/etc/ssl/certs")}
    if target == "transport":
        sandbox = root / "rootfs-slack-transport"
        readonly = shared | {(str(root / "scripts/shared_slack_transport.py"),
                              "/app/shared_slack_transport.py"),
                             (str(root / "shared-transport/config"), "/config")}
        writable = {(str(root / "shared-transport/data"), "/data")}
        code = ("import os,runpy,sys; assert os.getpid()==1 and os.geteuid()!=0; "
                "sys.argv=['shared_slack_transport.py','serve', '--config', '/config/transport.json']; "
                "runpy.run_path('/app/shared_slack_transport.py',run_name='__main__')")
        arguments = {"/env/bin/python -I -c " + code}
    else:
        require(target in PROVIDERS, "unknown_target")
        instance = root / "instances" / target
        sandbox = root / ("rootfs" if target == "openrouter" else f"rootfs-{target}")
        readonly = shared | {(str(root / "upstream"), "/app"),
                             (str(instance / "config"), "/config"),
                             (str(root / "scripts/pilot_entry.py"), "/runner/pilot_entry.py")}
        writable = {(str(instance / "data"), "/data"), (str(root / "budget"), "/budget")}
        arguments = {f"/env/bin/python /runner/pilot_entry.py serve --case {case} "
                     f"--provider {target} --port {7891 + PROVIDERS.index(target)}"
                     for case in ("transport", "architecture", "review")}
    return {"root_directory": str(sandbox), "readonly": readonly,
            "writable": writable, "arguments": arguments}


def owned(root: Path, target: str, properties: dict) -> bool:
    contract = expected(root, target)
    fixed = {"Id": unit_name(target), "User": "65534", "Group": "65534",
             "RootDirectory": contract["root_directory"], "WorkingDirectory": "/app",
             "FragmentPath": "/run/systemd/transient/" + unit_name(target),
             "NoNewPrivileges": "yes", "PrivatePIDs": "yes", "PrivateIPC": "yes",
             "ProtectSystem": "strict", "Restart": "no"}
    if any(properties.get(key) != value for key, value in fixed.items()):
        return False
    command = properties.get("ExecStart", "")
    if len(re.findall(r"\{ path=", command)) != 1 or "path=/env/bin/python ;" not in command:
        return False
    match = re.search(r"argv\[\]=(.*?) ; ignore_errors=", command)
    return bool(match and match.group(1) in contract["arguments"]
                and _mounts(properties.get("BindPaths", "")) == contract["writable"]
                and _mounts(properties.get("BindReadOnlyPaths", "")) == contract["readonly"])


def _command(argv: list[str], *, timeout: float = 10) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              check=False, env=CLEAN_ENV)
    except (OSError, subprocess.SubprocessError):
        raise LifecycleBlocked("service_command_failed") from None


@contextlib.contextmanager
def _process_exited(pid: str):
    """Pin one process for read-only liveness checks; never signal a host PID."""
    if pid == "0":
        yield lambda: True
        return
    try:
        descriptor = os.pidfd_open(int(pid), 0)
    except ProcessLookupError:
        yield lambda: True
        return
    except (AttributeError, OSError):
        raise LifecycleBlocked("unit_process_unavailable") from None
    try:
        poller = select.poll()
        poller.register(descriptor, select.POLLIN)

        def exited():
            try:
                events = poller.poll(0)
            except OSError:
                raise LifecycleBlocked("unit_process_unavailable") from None
            require(all(fd == descriptor and event & (select.POLLIN | select.POLLHUP)
                        and not event & ~(select.POLLIN | select.POLLHUP) for fd, event in events),
                    "unit_process_unavailable")
            return bool(events)

        yield exited
    finally:
        os.close(descriptor)


class ServiceBackend:
    """Only exact systemd units and unauthenticated loopback readiness probes."""

    def __init__(self, root: Path):
        self.root = root

    def observe(self, target: str, *, timeout: float = 10) -> dict:
        arguments = ["/usr/bin/systemctl", "--no-pager", "--no-ask-password", "show",
                     unit_name(target)]
        for prop in PROPERTIES:
            arguments += ["-p", prop]
        reply = _command(arguments, timeout=timeout)
        require(reply.returncode in {0, 4}, "unit_state_unavailable")
        result = dict(line.split("=", 1) for line in reply.stdout.splitlines() if "=" in line)
        require(result.get("LoadState") in {"loaded", "not-found"}, "unit_state_unavailable")
        require(result.get("ActiveState") in {"active", "activating", "deactivating",
                "reloading", "inactive", "failed"}, "unit_state_unavailable")
        return result

    def healthy(self, target: str) -> bool:
        connection = None
        try:
            if target == "transport":
                config = _json(_read(self.root / "shared-transport/config/transport.json",
                                    private=False, owners=(0, 65534)))
                port = config.get("listen_port")
                require(type(port) is int and 1024 <= port <= 65535, "invalid_transport_port")
                path = "/noosphere/slack/health"
            else:
                port = 7891 + PROVIDERS.index(target)
                path = "/api/health"
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            connection.request("GET", path, headers={"Connection": "close"})
            response = connection.getresponse()
            if response.status != 200:
                return False
            body = response.read(4097)
            require(len(body) <= 4096, "invalid_health_response")
            value = _json(body)
            if target == "transport":
                return (isinstance(value, dict) and value.get("ok") is True
                        and value.get("connected") is True
                        and value.get("team_id") == config.get("team_id")
                        and type(value.get("team_id")) is str
                        and isinstance(config.get("channel_ids"), list)
                        and len(config["channel_ids"]) == 1
                        and value.get("channel_id") == config["channel_ids"][0]
                        and type(value.get("channel_id")) is str
                        and type(value.get("instance_count")) is int
                        and isinstance(config.get("instances"), list)
                        and value["instance_count"] == len(config["instances"]))
            return isinstance(value, dict) and value.get("ok") is True and value.get("name") == "OpenDot"
        except Exception:  # noqa: BLE001 - Network/parser errors must not expose response data.
            return False
        finally:
            if connection is not None:
                connection.close()

    def stop(self, target: str, observed: dict) -> None:
        require(owned(self.root, target, observed), "unit_ownership_changed")
        invocation = observed.get("InvocationID", "")
        require(type(invocation) is str and re.fullmatch(r"[a-f0-9]{32}", invocation),
                "invalid_service_invocation")
        original_pid = observed.get("MainPID", "")
        require(type(original_pid) is str and re.fullmatch(r"0|[1-9][0-9]{0,9}", original_pid)
                and (original_pid == "0" or 1 < int(original_pid) <= 2**31 - 1),
                "invalid_service_process")

        with _process_exited(original_pid) as exited:
            def verify(current):
                if current.get("LoadState") == "not-found":
                    require(current.get("Id", unit_name(target)) == unit_name(target)
                            and current.get("ActiveState") == "inactive"
                            and current.get("MainPID", "0") == "0"
                            and not current.get("InvocationID"), "unit_ownership_changed")
                    require(exited(), "unit_process_still_running")
                    return "missing"
                require(owned(self.root, target, current)
                        and current.get("InvocationID") == invocation, "unit_ownership_changed")
                pid = current.get("MainPID")
                require(pid in {original_pid, "0"}, "unit_process_changed")
                if pid == "0":
                    require(current.get("ActiveState") in {"inactive", "failed", "deactivating"},
                            "invalid_service_process")
                    require(exited(), "unit_process_still_running")
                    return "exited"
                require(current.get("ActiveState") in {"active", "activating", "reloading", "deactivating"},
                        "invalid_service_process")
                return "exited" if exited() else "running"

            current = self.observe(target, timeout=1)
            phase = verify(current)
            if phase == "missing":
                return
            if phase == "running":
                # PrivatePIDs can make MainPID alien to systemd v257. Its
                # StopUnit can escalate immediately, before the TERM handler
                # finishes. Send TERM to the verified unit's main process first.
                try:
                    result = _command(["/usr/bin/systemctl", "--no-ask-password", "kill",
                                       "--kill-whom=main", "--signal=SIGTERM", unit_name(target)],
                                      timeout=5)
                    sent = result.returncode == 0
                except LifecycleBlocked:
                    sent = False
                deadline = time.monotonic() + STOP_GRACE_SECONDS
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    current = self.observe(target, timeout=min(1, remaining))
                    phase = verify(current)
                    if phase == "missing":
                        return
                    if phase == "exited":
                        break
                    require(sent, "unit_stop_failed")
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        time.sleep(min(STOP_POLL_SECONDS, remaining))

            # Recheck after the last wait, immediately before the fallback.
            # Never stop a replacement invocation or a different main process.
            current = self.observe(target, timeout=1)
            if verify(current) == "missing":
                return
            _command(["/usr/bin/systemctl", "--no-ask-password", "stop", unit_name(target)],
                     timeout=20)
            # A transient unit may be collected between show and StopUnit.
            # A zero exit code alone also cannot prove the process has exited.
            current = self.observe(target, timeout=1)
            phase = verify(current)
            require(phase == "missing" or
                    (phase == "exited" and current.get("ActiveState") in {"inactive", "failed"}),
                    "unit_stop_failed")

    def start(self, target: str) -> None:
        script = "sandbox_transport.py" if target == "transport" else "sandbox_pilot.py"
        path = self.root / "scripts" / script
        _read(path, private=False)
        # A separate bounded process also bounds filesystem preparation. No
        # native runtime is imported into this privileged controller.
        arguments = ["/usr/bin/python3", "-I", "-B", str(path), "--staging-root",
                     str(self.root), "serve", "--managed-lifecycle"]
        if target != "transport":
            require(target in PROVIDERS, "unknown_target")
            arguments += ["--provider", target, "--case", "transport"]
        result = _command(arguments, timeout=60)
        require(result.returncode == 0, "unit_start_failed")


def _entry() -> dict:
    return {"attempts": [], "failures": 0, "next_attempt": 0, "unhealthy": 0,
            "stable_since": 0, "first_seen": 0, "invocation": "", "paused": False,
            "checked_at": 0, "status": "new"}


def _timestamp(value) -> bool:
    return type(value) in {int, float} and math.isfinite(value) and value >= 0


def _validate_state(value: dict, targets: tuple[str, ...]) -> dict:
    require(isinstance(value, dict) and set(value) == {"schema_version", "services"}
            and type(value["schema_version"]) is int and value["schema_version"] == 1
            and isinstance(value["services"], dict)
            and set(value["services"]) <= {*PROVIDERS, "transport"}, "invalid_lifecycle_state")
    for row in value["services"].values():
        require(isinstance(row, dict) and set(row) == set(_entry()), "invalid_lifecycle_state")
        require(isinstance(row["attempts"], list) and len(row["attempts"]) <= MAX_ATTEMPTS
                and all(_timestamp(x) for x in row["attempts"])
                and row["attempts"] == sorted(row["attempts"]), "invalid_attempt_history")
        require(all(type(row[key]) is int and 0 <= row[key] <= 1000000
                    for key in ("failures", "unhealthy")), "invalid_lifecycle_state")
        require(all(_timestamp(row[key]) for key in (
                    "next_attempt", "stable_since", "first_seen", "checked_at"))
                and type(row["paused"]) is bool and row["status"] in STATUSES
                and type(row["invocation"]) is str
                and (row["invocation"] == "" or re.fullmatch(r"[a-f0-9]{32}", row["invocation"])),
                "invalid_lifecycle_state")
    for target in targets:
        value["services"].setdefault(target, _entry())
    return value


class Manager:
    def __init__(self, root: Path, *, backend=None, clock=time.time):
        self.root = operator_root(root)
        self.directory = self.root / "lifecycle"
        _directory(self.directory)
        self.config_bytes = _read(self.directory / "config.json")
        self.config = validate_config(_json(self.config_bytes))
        self.targets = tuple(self.config["providers"] + (["transport"] if self.config["transport"] else []))
        self.state_path = self.directory / "state.json"
        self.backend = backend or ServiceBackend(self.root)
        self.clock = clock

    def _pinned(self):
        require(_read(self.directory / "config.json") == self.config_bytes, "configuration_changed")

    def _load(self):
        if not self.state_path.exists() and not self.state_path.is_symlink():
            return {"schema_version": 1, "services": {name: _entry() for name in self.targets}}
        return _validate_state(_json(_read(self.state_path)), self.targets)

    def _save(self, state):
        _validate_state(state, self.targets)
        _atomic(self.state_path, _bytes(state))

    def _summary(self, state):
        return {"status": "lifecycle_observed", "services": [
            {"target": target, "unit": unit_name(target), "status": row["status"],
             "paused": row["paused"], "attempts_in_window": sum(
                 stamp > self.clock() - ATTEMPT_WINDOW for stamp in row["attempts"]),
             "next_attempt": row["next_attempt"], "checked_at": row["checked_at"],
             "stale": row["checked_at"] == 0 or self.clock() - row["checked_at"] > 2 * CADENCE + 60}
            for target in self.targets for row in (state["services"][target],)], "model_calls": False,
            "proofs_or_budgets_changed": False}

    def status(self):
        with _lock(self.directory / "state.lock"):
            return self._summary(self._load())

    def pause(self, target: str, *, paused: bool, stop: bool = False):
        require(target in self.targets or target == "all", "unknown_target")
        require(type(paused) is bool and (paused or not stop), "invalid_pause_request")
        with _lock(self.directory / "state.lock"):
            self._pinned()
            state = self._load()
            selected = self.targets if target == "all" else (target,)
            for name in selected:
                state["services"][name]["paused"] = paused
                if paused:
                    state["services"][name]["status"] = "paused"
            self._save(state)  # Pause is durable even if a later service stop fails.
            if stop:
                for name in selected:
                    current = self.backend.observe(name)
                    if current.get("LoadState") == "not-found":
                        continue
                    require(owned(self.root, name, current), "unit_ownership_changed")
                    self._pinned()
                    self.backend.stop(name, current)
            return self._summary(state)

    def _attempt(self, target: str, row: dict, state: dict, current: dict, now: float):
        row["attempts"] = [stamp for stamp in row["attempts"] if stamp > now - ATTEMPT_WINDOW]
        if len(row["attempts"]) >= MAX_ATTEMPTS:
            row["next_attempt"] = max(row["next_attempt"], row["attempts"][0] + ATTEMPT_WINDOW)
        if now < row["next_attempt"] or len(row["attempts"]) >= MAX_ATTEMPTS:
            row["status"] = "backoff"
            return
        self._pinned()
        row["attempts"].append(now)
        row["failures"] = min(row["failures"] + 1, 1000000)
        row["next_attempt"] = now + min(BACKOFF_MAX, BACKOFF_BASE * 2 ** min(row["failures"] - 1, 5))
        row["stable_since"] = row["unhealthy"] = 0
        row["status"] = "starting_requested"
        self._save(state)  # A crash cannot erase or immediately repeat this admission.
        try:
            if current.get("LoadState") != "not-found":
                self.backend.stop(target, current)
            self._pinned()
            self.backend.start(target)
            row["first_seen"] = now
            row["invocation"] = ""
        except Exception:  # noqa: BLE001 - Child errors are private; the durable admission remains.
            row["status"] = "start_failed"

    def _tick_target(self, target: str, row: dict, state: dict, now: float):
        if row["paused"]:
            row["status"] = "paused"
            return
        self._pinned()
        try:
            current = self.backend.observe(target)
        except Exception:  # noqa: BLE001 - Never echo systemd/dependency output to receipts.
            row["status"] = "state_unavailable"
            return
        missing = current.get("LoadState") == "not-found"
        if not missing and not owned(self.root, target, current):
            row["status"] = "ownership_blocked"
            return
        active = current.get("ActiveState")
        if missing:
            require(active == "inactive", "inconsistent_unit_state")
        if not missing and active in {"activating", "deactivating", "reloading"}:
            row["status"] = "starting"
            return
        if not missing and active == "active":
            require(current.get("SubState") == "running"
                    and str(current.get("MainPID", "")).isdigit()
                    and int(current["MainPID"]) > 0, "invalid_service_process")
            invocation = current.get("InvocationID", "")
            require(type(invocation) is str and re.fullmatch(r"[a-f0-9]{32}", invocation),
                    "invalid_service_invocation")
            if invocation != row["invocation"]:
                row.update(invocation=invocation, first_seen=now, stable_since=0, unhealthy=0)
            self._pinned()
            if self.backend.healthy(target):
                row["unhealthy"] = 0
                row["status"] = "ready"
                row["stable_since"] = row["stable_since"] or now
                if now - row["stable_since"] >= STABLE_SECONDS:
                    row["failures"] = 0
                return
            row["unhealthy"] = min(row["unhealthy"] + 1, 1000000)
            row["stable_since"] = 0
            row["status"] = "unhealthy"
            if now - row["first_seen"] < STARTUP_GRACE or row["unhealthy"] < HEALTH_FAILURES:
                return
        self._attempt(target, row, state, current, now)

    def tick(self):
        now = self.clock()
        require(_timestamp(now), "invalid_clock")
        with _lock(self.directory / "state.lock"):
            self._pinned()
            state = self._load()
            for target in self.targets:
                self._tick_target(target, state["services"][target], state, now)
                state["services"][target]["checked_at"] = now
                self._save(state)
            return self._summary(state)

    def serve(self, stopped: threading.Event):
        with _lock(self.directory / "manager.lock", nonblocking=True):
            previous = None
            while not stopped.is_set():
                result = self.tick()
                summary = [(row["target"], row["status"], row["paused"],
                            row["attempts_in_window"], row["next_attempt"])
                           for row in result["services"]]
                if summary != previous:
                    print(json.dumps(result, sort_keys=True), flush=True)
                    previous = summary
                stopped.wait(CADENCE)


def render_unit(root: Path) -> bytes:
    root = operator_root(root)
    # This control-plane unit never gets provider credentials in argv/environment.
    return (f"""# Noosphere OpenDot lifecycle v1; generated and digest-bound for operator review.
[Unit]
Description=Noosphere OpenDot scoped process lifecycle
Wants=network-online.target
After=local-fs.target network-online.target
RequiresMountsFor={root}
StartLimitIntervalSec=600
StartLimitBurst=3

[Service]
Type=simple
User=root
Group=root
ExecStart=/usr/bin/python3 -I -B {root}/scripts/service_manager.py --staging-root {root} serve
WorkingDirectory={root}/lifecycle
UMask=0077
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONNOUSERSITE=1
UnsetEnvironment=HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy PYTHONPATH
Restart=on-failure
RestartSec=30
TimeoutStopSec=30
KillMode=control-group
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
LockPersonality=yes
RestrictSUIDSGID=yes
RestrictAddressFamilies=AF_UNIX AF_INET
CapabilityBoundingSet=CAP_CHOWN CAP_FOWNER CAP_DAC_OVERRIDE
ReadWritePaths={root}
InaccessiblePaths=-{root}/admin-vault
IPAddressDeny=any
IPAddressAllow=localhost
MemoryMax=128M
CPUQuota=10%
TasksMax=32
LimitCORE=0

[Install]
WantedBy=multi-user.target
""").encode()


def render_maintenance_units(root: Path, providers: list[str]) -> dict[str, bytes]:
    """The only network-enabled periodic unit: fixed enrolled GET-only refreshes."""
    require(providers and len(providers) == len(set(providers))
            and all(name in AUTO_MAINTENANCE for name in providers), "invalid_maintenance_list")
    configurations = " ".join(str(root / "instances" / name / "config") for name in providers)
    service = f"""# Noosphere OpenDot lifecycle v1; reviewed metadata maintenance only.
[Unit]
Description=Noosphere OpenDot enrolled free-route metadata maintenance
Wants=network-online.target
After=local-fs.target network-online.target
RequiresMountsFor={root}

[Service]
Type=oneshot
User=root
Group=root
ExecStart=/usr/bin/python3 -I -B {root}/scripts/service_manager.py --staging-root {root} maintenance
WorkingDirectory={root}/lifecycle
UMask=0077
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONNOUSERSITE=1
UnsetEnvironment=HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy PYTHONPATH
Restart=no
TimeoutStartSec=270
TimeoutStopSec=15
KillMode=control-group
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
LockPersonality=yes
RestrictSUIDSGID=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
CapabilityBoundingSet=CAP_DAC_READ_SEARCH CAP_CHOWN CAP_FOWNER
ReadWritePaths={root}/lifecycle {configurations}
InaccessiblePaths=-{root}/admin-vault
ReadOnlyPaths={root}/budget {root}/upstream {root}/.venv-pilot {root}/scripts
MemoryMax=256M
CPUQuota=20%
TasksMax=32
LimitCORE=0
"""
    timer = f"""# Noosphere OpenDot lifecycle v1; reviewed metadata cadence only.
[Unit]
Description=Noosphere OpenDot free-route metadata cadence

[Timer]
OnBootSec=60
OnCalendar=*-*-* *:00/5:00
AccuracySec=1s
RandomizedDelaySec=0
Persistent=yes
Unit={MAINTENANCE_UNIT}

[Install]
WantedBy=timers.target
"""
    return {MAINTENANCE_UNIT: service.encode(), MAINTENANCE_TIMER: timer.encode()}


def _unknown_quota() -> dict:
    return {"status": "unknown", "remaining_requests": None, "remaining_tokens": None,
            "limit_requests": None, "used_requests": None, "window": None,
            "observed_at": None, "reset_at": None, "source": None}


def _receipt_time(value) -> float:
    require(type(value) is str and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)",
        value) is not None, "invalid_maintenance_receipt")
    try:
        moment = datetime.fromisoformat(value)
        require(moment.tzinfo == UTC and moment.timestamp() >= 0,
                "invalid_maintenance_receipt")
        return moment.timestamp()
    except (ValueError, OverflowError):
        raise LifecycleBlocked("invalid_maintenance_receipt") from None


def _maintenance_metadata(provider: str, receipt: dict, now: float) -> dict:
    """Preserve only typed, provider-bound counters and their real observation time.

    A fresh process receipt never refreshes an older quota observation. Unknown
    provider quota remains null; consumers must check observed_at themselves.
    """
    reason = receipt.get("reason")
    require(reason is None or type(reason) is str and reason in MAINTENANCE_REASONS,
            "invalid_maintenance_receipt")
    checked, expires = receipt.get("checked_at"), receipt.get("proof_expires_at")
    if checked is not None:
        require(_receipt_time(checked) <= now + 1, "invalid_maintenance_receipt")
    if expires is not None:
        _receipt_time(expires)
    quota = receipt.get("provider_quota", _unknown_quota())
    require(type(quota) is dict and set(quota) == set(_unknown_quota())
            and type(quota.get("status")) is str, "invalid_maintenance_receipt")
    if quota.get("status") == "unknown":
        require(all(value is None for key, value in quota.items() if key != "status"),
                "invalid_maintenance_receipt")
    else:
        require(provider == "openrouter" and receipt.get("provider") == provider
                and quota.get("status") in {"known", "exhausted"}
                and quota.get("source") == QUOTA_SOURCE
                and quota.get("window") == "provider_daily"
                and quota.get("remaining_tokens") is None and quota.get("reset_at") is None,
                "invalid_maintenance_receipt")
        left, limit, used = (quota.get(key) for key in ("remaining_requests", "limit_requests", "used_requests"))
        require(all(type(value) is int and 0 <= value <= 10**12 for value in (left, limit, used))
                and left == max(0, limit - used) and left <= limit
                and (quota["status"] == "exhausted") == (left == 0), "invalid_maintenance_receipt")
        require(checked is not None and _receipt_time(quota.get("observed_at")) == _receipt_time(checked),
                "invalid_maintenance_receipt")
    return {"reason": reason, "checked_at": checked, "proof_expires_at": expires,
            "provider_quota": dict(quota)}


def maintenance(root: Path) -> dict:
    """Run four or fewer separately enrolled fixed commands, never enroll/retry."""
    manager = Manager(root)
    providers = manager.config.get("maintenance", [])
    require(providers, "maintenance_not_configured")
    script = manager.root / "scripts/maintain_free_routes.py"
    _read(script, private=False)
    enrollments = manager.directory / "enrollments"
    _directory(enrollments)
    rows = []
    with _lock(manager.directory / "maintenance.lock", nonblocking=True):
        for provider in providers:
            manager._pinned()
            state = enrollments / (provider + ".json")
            row = {"provider": provider, "status": "blocked", "generation_requests": 0,
                   "policy_changed": False, "reason": "enrollment_required", "checked_at": None,
                   "proof_expires_at": None, "provider_quota": _unknown_quota()}
            launched = False
            try:
                # Only test the enrollment's permissions. Its credential binding
                # is interpreted exclusively by the existing maintenance script.
                info = state.lstat()
                require(state.resolve() == state and stat.S_ISREG(info.st_mode)
                        and info.st_uid == ROOT_UID and not info.st_mode & 0o077
                        and info.st_nlink == 1, "unsafe_enrollment")
                arguments = [str(manager.root / ".venv-pilot/bin/python"), "-I", "-B", str(script),
                    "refresh", "--source", str(manager.root / "upstream"),
                    "--instance", str(manager.root / "instances" / provider),
                    "--state", str(state), "--budget-db", str(manager.root / "budget/budget.sqlite3"),
                    "--ttl-seconds", "900"]
                launched = True
                result = _command(arguments, timeout=60)
                require(len(result.stdout) <= 65536, "invalid_maintenance_receipt")
                receipt = _json(result.stdout.encode())
                require(isinstance(receipt, dict) and result.returncode in {0, 2}
                        and receipt.get("status") in {"ready", "blocked", "disabled", "human_dependent"}
                        and type(receipt.get("generation_requests")) is int
                        and receipt["generation_requests"] == 0
                        and type(receipt.get("policy_changed")) is bool,
                        "invalid_maintenance_receipt")
                metadata = _maintenance_metadata(provider, receipt, time.time())
                row.update(status=receipt["status"], policy_changed=receipt["policy_changed"], **metadata)
            except Exception:  # noqa: BLE001 - Never persist raw child stdout/stderr or credentials.
                # A child killed after atomic publication may have changed a
                # proof even without a receipt. Do not claim it was unchanged.
                row.update(status="blocked", policy_changed=None if launched else False,
                           reason="metadata_unavailable" if launched else "enrollment_required")
            rows.append(row)
        report = {"status": "maintenance_checked", "checked_at": time.time(),
                  "providers": rows, "generation_requests": 0}
        _atomic(manager.directory / "maintenance-last.json", _bytes(report))
    return report


def render_coordination_units(root: Path, providers: list[str]) -> dict[str, bytes]:
    """Schedule the reviewed native-RPC adapter, never a second model/job loop."""
    require(providers and len(providers) == len(set(providers))
            and all(name in PROVIDERS for name in providers), "invalid_provider_list")
    configurations = " ".join(str(root / "instances" / name / "config") for name in providers)
    hidden = " ".join("-" + str(root / "instances" / name / "data") for name in PROVIDERS)
    service = f"""# Noosphere OpenDot lifecycle v1; reviewed local native-RPC coordination only.
[Unit]
Description=Noosphere OpenDot scoped native coordination
After=local-fs.target
RequiresMountsFor={root}

[Service]
Type=oneshot
User=root
Group=root
ExecStart={root}/.venv-pilot/bin/python -I -B {root}/scripts/coordination.py --staging-root {root} once
WorkingDirectory={root}/lifecycle/coordinator
UMask=0077
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONNOUSERSITE=1
UnsetEnvironment=HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy PYTHONPATH
Restart=no
TimeoutStartSec=45
TimeoutStopSec=10
KillMode=control-group
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
LockPersonality=yes
RestrictSUIDSGID=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
CapabilityBoundingSet=CAP_DAC_READ_SEARCH CAP_CHOWN CAP_FOWNER
ReadWritePaths={root}/lifecycle/coordinator {configurations}
ReadOnlyPaths={root}/budget {root}/upstream {root}/.venv-pilot {root}/scripts
InaccessiblePaths=-{root}/admin-vault {hidden}
IPAddressDeny=any
IPAddressAllow=localhost
MemoryMax=128M
CPUQuota=10%
TasksMax=32
LimitCORE=0
"""
    timer = f"""# Noosphere OpenDot lifecycle v1; reviewed native coordination cadence only.
[Unit]
Description=Noosphere OpenDot native coordination cadence

[Timer]
OnBootSec=30
OnUnitActiveSec=60
AccuracySec=1s
RandomizedDelaySec=0
Unit={COORDINATION_UNIT}

[Install]
WantedBy=timers.target
"""
    return {COORDINATION_UNIT: service.encode(), COORDINATION_TIMER: timer.encode()}


def render_knowledge_units(root: Path) -> dict[str, bytes]:
    """Publish approved exports through the existing memory_store ingest/get API.

    The pinned publisher calls only the OpenRouter authority on 127.0.0.1:7891.
    systemd restricts the address; the fixed reviewed client restricts its port.
    No model client, native data mount, replacement DB, or general admin API is used.
    """
    coordinator = root / "lifecycle/coordinator"
    hidden_keys = " ".join("-" + str(coordinator / "keys" / (name + ".key"))
                           for name in (*PROVIDERS, "gateway") if name != "openrouter")
    service = f"""# Noosphere OpenDot lifecycle v1; reviewed shared-knowledge publication only.
[Unit]
Description=Noosphere OpenDot approved export publication
After=local-fs.target
RequiresMountsFor={root} {KNOWLEDGE_DATABASE.parent} {KNOWLEDGE_OBJECTS}

[Service]
Type=oneshot
User=root
Group=root
ExecStart=/usr/bin/python3 -I -B {root}/scripts/publish_knowledge.py --staging-root {root} once
WorkingDirectory={root}/lifecycle/shared-knowledge
UMask=0077
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONNOUSERSITE=1
Environment=UNIFIED_NOOSPHERE_DB={KNOWLEDGE_DATABASE}
Environment=UNIFIED_NOOSPHERE_OBJECTS={KNOWLEDGE_OBJECTS}
UnsetEnvironment=HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy PYTHONPATH PYTHONHOME
Restart=no
TimeoutStartSec=45
TimeoutStopSec=10
KillMode=control-group
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
LockPersonality=yes
RestrictSUIDSGID=yes
RestrictAddressFamilies=AF_INET
CapabilityBoundingSet=CAP_DAC_OVERRIDE CAP_SETUID CAP_SETGID
ReadWritePaths={root}/lifecycle/shared-knowledge {KNOWLEDGE_DATABASE.parent} {KNOWLEDGE_OBJECTS}
ReadOnlyPaths={coordinator}/config.json {coordinator}/state.json {coordinator}/keys/openrouter.key {root}/scripts {KNOWLEDGE_MEMORY_MODULE} {KNOWLEDGE_UNIFIED_MODULE}
InaccessiblePaths=-{root}/admin-vault -{root}/instances -{root}/budget -{root}/shared-transport -{root}/upstream -{root}/.venv-pilot {hidden_keys}
IPAddressDeny=any
IPAddressAllow=127.0.0.1/32
MemoryMax=128M
CPUQuota=10%
TasksMax=32
LimitCORE=0
"""
    timer = f"""# Noosphere OpenDot lifecycle v1; reviewed publication cadence only.
[Unit]
Description=Noosphere OpenDot approved export publication cadence

[Timer]
OnBootSec=30
OnUnitActiveSec=60
AccuracySec=1s
RandomizedDelaySec=0
Unit={KNOWLEDGE_UNIT}

[Install]
WantedBy=timers.target
"""
    return {KNOWLEDGE_UNIT: service.encode(), KNOWLEDGE_TIMER: timer.encode()}


def _installation(root: Path) -> tuple[dict[str, bytes], dict[str, str]]:
    manager = Manager(root)
    files = {MANAGER_UNIT: render_unit(root)}
    names = CODE_FILES
    if manager.config.get("maintenance"):
        files.update(render_maintenance_units(root, manager.config["maintenance"]))
        names += ("maintain_free_routes.py",)
    if manager.config.get("coordination"):
        files.update(render_coordination_units(root, manager.config["providers"]))
        names += ("coordination.py",)
    if manager.config.get("knowledge"):
        files.update(render_knowledge_units(root))
        names += ("publish_knowledge.py",)
    code = {name: hashlib.sha256(_read(root / "scripts" / name, private=False)).hexdigest()
            for name in names}
    return files, code


def prepare_install(root: Path) -> dict:
    root = operator_root(root)
    directory = root / "lifecycle"
    files, code = _installation(root)
    entries = {}
    for name, content in files.items():
        destination = INSTALL_DIRECTORY / name
        previous = None
        if destination.exists() or destination.is_symlink():
            previous_bytes = _read(destination, private=False)
            require(previous_bytes.startswith(b"# Noosphere OpenDot lifecycle v1;"),
                    "existing_unit_not_owned")
            previous = hashlib.sha256(previous_bytes).hexdigest()
        entries[name] = {"sha256": hashlib.sha256(content).hexdigest(), "previous_sha256": previous}
    manifest = {"schema_version": 1, "files": entries, "code_sha256": code}
    for name, content in files.items():
        _atomic(directory / name, content, mode=0o644)
    _atomic(directory / "install-manifest.json", _bytes(manifest))
    return {"status": "installation_prepared", "units": list(files),
            "unit_sha256": {name: value["sha256"] for name, value in entries.items()},
            "services_started": False, "boot_enabled": False}


def install_reviewed(root: Path) -> dict:
    """Copy exactly the reviewed allowlisted files; enabling/starting is separate.

    Run this only through an operator-approved privileged systemd operation when
    the control-plane's own filesystem namespace is read-only. There is no
    remount, namespace escape, sudo, arbitrary destination, or fallback installer.
    """
    root = operator_root(root)
    directory = root / "lifecycle"
    with _lock(directory / "install.lock"):
        manifest = _json(_read(directory / "install-manifest.json"))
        require(isinstance(manifest, dict) and set(manifest) == {
            "schema_version", "files", "code_sha256"}
            and type(manifest["schema_version"]) is int and manifest["schema_version"] == 1
            and isinstance(manifest["files"], dict), "invalid_install_manifest")
        files, code = _installation(root)
        require(set(manifest["files"]) == set(files), "invalid_install_manifest")
        require(code == manifest["code_sha256"], "reviewed_code_changed")
        _directory(INSTALL_DIRECTORY, private=False)
        originals, changed = {}, []
        for name, content in files.items():
            entry = manifest["files"][name]
            require(isinstance(entry, dict) and set(entry) == {"sha256", "previous_sha256"},
                    "invalid_install_manifest")
            require(_read(directory / name, private=False) == content
                    and hashlib.sha256(content).hexdigest() == entry["sha256"], "reviewed_unit_changed")
            destination = INSTALL_DIRECTORY / name
            previous = _read(destination, private=False) if (
                destination.exists() or destination.is_symlink()) else None
            originals[name] = previous
            if previous == content:
                continue
            if previous is not None:
                require(hashlib.sha256(previous).hexdigest() == entry["previous_sha256"]
                        and previous.startswith(b"# Noosphere OpenDot lifecycle v1;"), "installed_unit_changed")
            else:
                require(entry["previous_sha256"] is None, "installed_unit_changed")
            changed.append(name)
        # Every preimage is checked before any destination changes. Backups are
        # private; a partial copy failure restores only the just-written files.
        for name in changed:
            if originals[name] is not None:
                _atomic(directory / (name + ".previous"), originals[name])
        attempted = []
        try:
            for name in changed:
                attempted.append(name)
                _atomic(INSTALL_DIRECTORY / name, files[name], mode=0o644)
        except Exception:  # Restore exact preimages, never retry via another mechanism.
            for name in reversed(attempted):
                destination = INSTALL_DIRECTORY / name
                current = _read(destination, private=False) if (
                    destination.exists() or destination.is_symlink()) else None
                if current == originals[name]:
                    continue
                require(current == files[name], "installation_rollback_changed")
                if originals[name] is None:
                    destination.unlink()
                else:
                    _atomic(destination, originals[name], mode=0o644)
            raise
        return {"status": "unit_installed" if changed else "unit_already_installed", "units": list(files),
                "boot_enabled": False, "services_started": False}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging-root", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    setup = commands.add_parser("prepare")
    setup.add_argument("--providers", nargs="*", choices=PROVIDERS, default=[])
    setup.add_argument("--transport", action="store_true")
    setup.add_argument("--maintenance", nargs="*", choices=AUTO_MAINTENANCE)
    setup.add_argument("--coordination", action="store_true")
    setup.add_argument("--knowledge", action="store_true")
    for name in ("status", "once", "serve", "maintenance", "prepare-install", "install-reviewed"):
        commands.add_parser(name)
    for name in ("pause", "resume"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--target", choices=(*PROVIDERS, "transport", "all"), required=True)
        if name == "pause":
            cmd.add_argument("--stop", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            result = prepare(args.staging_root, args.providers, args.transport,
                             maintenance=args.maintenance, coordination=args.coordination,
                             knowledge=args.knowledge)
        elif args.action == "prepare-install":
            result = prepare_install(args.staging_root)
        elif args.action == "install-reviewed":
            result = install_reviewed(args.staging_root)
        elif args.action == "maintenance":
            result = maintenance(args.staging_root)
        else:
            manager = Manager(args.staging_root)
            if args.action == "serve":
                stopped = threading.Event()
                signal.signal(signal.SIGTERM, lambda *_: stopped.set())
                signal.signal(signal.SIGINT, lambda *_: stopped.set())
                manager.serve(stopped)
                result = {"status": "manager_stopped", "children_stopped": False}
            elif args.action == "once":
                with _lock(manager.directory / "manager.lock", nonblocking=True):
                    result = manager.tick()
            elif args.action == "status":
                result = manager.status()
            else:
                result = manager.pause(args.target, paused=args.action == "pause",
                                       stop=getattr(args, "stop", False))
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception:  # noqa: BLE001 - CLI errors cannot expose subprocess output or private paths.
        print(json.dumps({"status": "lifecycle_operation_blocked", "model_calls": False}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
