"""Lifecycle recovery and installation boundaries; no real service or network calls."""
import ast
import contextlib
import copy
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "integrations/opendot/service_manager.py"
SPEC = importlib.util.spec_from_file_location("service_manager_under_test", SCRIPT)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def absent():
    return {"LoadState": "not-found", "ActiveState": "inactive"}


def maintenance_receipt(provider="openrouter", *, known=True):
    checked = datetime.fromtimestamp(1800000000, UTC).isoformat()
    quota = {"status": "unknown", "remaining_requests": None, "remaining_tokens": None,
             "limit_requests": None, "used_requests": None, "window": None,
             "observed_at": None, "reset_at": None, "source": None}
    if known:
        quota.update(status="known", remaining_requests=3, limit_requests=20, used_requests=17,
                     window="provider_daily", observed_at=checked, source="https://openrouter.ai/api/v1/key")
    return {"provider": provider, "status": "ready", "generation_requests": 0,
            "policy_changed": True, "reason": "fresh_public_route_evidence", "checked_at": checked,
            "proof_expires_at": datetime.fromtimestamp(1800000900, UTC).isoformat(),
            "provider_quota": quota}


def service(root, target="openrouter", *, active="active", invocation="1" * 32):
    contract = module.expected(root, target)
    return {
        "Id": module.unit_name(target), "User": "65534", "Group": "65534",
        "LoadState": "loaded", "ActiveState": active,
        "SubState": "running" if active == "active" else "dead", "MainPID": "1234",
        "InvocationID": invocation, "RootDirectory": contract["root_directory"],
        "WorkingDirectory": "/app", "FragmentPath": "/run/systemd/transient/" + module.unit_name(target),
        "NoNewPrivileges": "yes", "PrivatePIDs": "yes", "PrivateIPC": "yes",
        "ProtectSystem": "strict", "Restart": "no",
        "ExecStart": "{ path=/env/bin/python ; argv[]=" + min(contract["arguments"])
                     + " ; ignore_errors=no ; start_time=[n/a] ; pid=1234 ; }",
        "BindPaths": " ".join(a + ":" + b + ":rbind" for a, b in sorted(contract["writable"])),
        "BindReadOnlyPaths": " ".join(a + ":" + b + ":rbind" for a, b in sorted(contract["readonly"])),
    }


class FakeBackend:
    def __init__(self):
        self.observed = {}
        self.health = True
        self.calls = []
        self.start_error = None
        self.before_start = None

    def observe(self, target):
        value = self.observed.get(target, absent())
        if isinstance(value, BaseException):
            raise value
        return copy.deepcopy(value)

    def healthy(self, target):
        self.calls.append(("health", target))
        return self.health

    def stop(self, target, observed):
        self.calls.append(("stop", target))
        self.observed[target] = absent()

    def start(self, target):
        self.calls.append(("start", target))
        if self.before_start is not None:
            self.before_start()
        if self.start_error is not None:
            raise self.start_error


class LifecycleFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        # Local CI can run unprivileged. Ownership checks still compare actual
        # st_uid against one fixed operator UID; production's constant is zero.
        self.owner = os.geteuid()
        patcher = mock.patch.object(module, "ROOT_UID", self.owner)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(module.os, "geteuid", return_value=0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.now = 10000.0
        self.backend = FakeBackend()
        module.prepare(self.root, ["openrouter", "kilo"], True)
        self.manager = self.reopen()
        self.sentinels = {}
        for name, value in {
            "instances/openrouter/data/dot.db": b"native queued/running jobs must remain native",
            "instances/openrouter/data/vault.enc": b"opaque vault ciphertext",
            "budget/budget.sqlite3": b"uncertain reservation: never reset",
            "instances/openrouter/config/llm-policy.json": b'{"proof_expired":true}',
        }.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
            self.sentinels[path] = value

    def reopen(self):
        return module.Manager(self.root, backend=self.backend, clock=lambda: self.now)

    def state(self):
        return json.loads(self.manager.state_path.read_text())

    def only_openrouter(self):
        for target in ("kilo", "transport"):
            self.manager.pause(target, paused=True)

    def assert_state_untouched(self):
        for path, expected in self.sentinels.items():
            self.assertEqual(path.read_bytes(), expected)


class LifecycleTests(LifecycleFixture):
    def test_prepare_is_idempotent_and_does_not_start_or_overwrite_roster(self):
        with mock.patch.object(module.subprocess, "run") as calls:
            result = module.prepare(self.root, ["openrouter", "kilo"], True)
            self.assertFalse(result["services_started"])
            self.assertFalse(result["boot_enabled"])
            with self.assertRaisesRegex(module.LifecycleBlocked, "already_exists"):
                module.prepare(self.root, ["gemini"], False)
        calls.assert_not_called()

    def test_no_invented_targets_duplicate_or_arbitrary_config_fields(self):
        base = {"schema_version": 1, "providers": ["openrouter"], "transport": False}
        invalid = [dict(base, providers=["mirbi-infra"]), dict(base, providers=["../kilo"]),
                   dict(base, providers=["kilo", "kilo"]), dict(base, command="unsafe"),
                   dict(base, schema_version=True), dict(base, transport=1)]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(module.LifecycleBlocked):
                module.validate_config(value)
        self.assertEqual(len({module.unit_name(x) for x in module.PROVIDERS}), 17)

    def test_healthy_existing_services_are_adopted_without_restart_or_model_preflight(self):
        for target in self.manager.targets:
            self.backend.observed[target] = service(self.root, target)
        result = self.manager.tick()
        self.assertEqual({row["status"] for row in result["services"]}, {"ready"})
        self.assertFalse(any(call[0] in {"start", "stop"} for call in self.backend.calls))
        self.assert_state_untouched()  # Includes deliberately expired proof and uncertain ledger.

    def test_readiness_receipt_expires_without_a_fresh_process_observation(self):
        for target in self.manager.targets:
            self.backend.observed[target] = service(self.root, target)
        self.manager.tick()
        self.assertTrue(all(not row["stale"] for row in self.manager.status()["services"]))
        self.now += 121
        self.assertTrue(all(row["stale"] for row in self.manager.status()["services"]))
        self.assertFalse(any(call[0] in {"start", "stop"} for call in self.backend.calls))

    def test_missing_units_start_only_configured_targets_and_admission_is_durable_first(self):
        def verify_before_launch():
            attempts = [row["attempts"] for row in self.state()["services"].values()]
            self.assertTrue(any(items == [self.now] for items in attempts))
        self.backend.before_start = verify_before_launch
        self.manager.tick()
        self.assertEqual(self.backend.calls, [("start", "openrouter"), ("start", "kilo"),
                                             ("start", "transport")])
        self.assert_state_untouched()

    def test_manager_crash_after_admission_cannot_erase_backoff_or_retry_immediately(self):
        self.only_openrouter()
        self.backend.start_error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.manager.tick()
        self.assertEqual(self.state()["services"]["openrouter"]["attempts"], [self.now])
        self.backend.start_error = None
        self.backend.calls.clear()
        restarted = self.reopen()
        result = restarted.tick()
        self.assertEqual(result["services"][0]["status"], "backoff")
        self.assertEqual(self.backend.calls, [])
        self.assert_state_untouched()

    def test_five_per_hour_exponential_retry_cap_survives_restarts(self):
        self.only_openrouter()
        self.backend.start_error = RuntimeError("synthetic opaque upstream error")
        delays = []
        for attempt in range(5):
            self.reopen().tick()
            row = self.state()["services"]["openrouter"]
            delays.append(row["next_attempt"] - self.now)
            self.assertEqual(len(row["attempts"]), attempt + 1)
            self.now = row["next_attempt"]
        self.assertEqual(delays, [15, 30, 60, 120, 240])
        count = len(self.backend.calls)
        self.reopen().tick()
        self.assertEqual(len(self.backend.calls), count)
        self.assertEqual(self.state()["services"]["openrouter"]["next_attempt"], 13600)
        self.now = 13600
        self.reopen().tick()
        self.assertEqual(len(self.backend.calls), count + 1)
        self.assert_state_untouched()

    def test_unhealthy_service_waits_for_grace_and_consecutive_failures_then_restarts_once(self):
        self.only_openrouter()
        self.backend.observed["openrouter"] = service(self.root)
        self.backend.health = False
        for delta in (0, 30, 60):
            self.now = 10000 + delta
            self.manager.tick()
            self.assertFalse(any(call[0] == "stop" for call in self.backend.calls))
        self.now = 10090
        self.manager.tick()
        self.assertEqual(self.backend.calls[-2:], [("stop", "openrouter"), ("start", "openrouter")])
        self.assert_state_untouched()

    def test_unknown_or_foreign_unit_is_never_stopped_or_replaced(self):
        self.only_openrouter()
        baseline = service(self.root)
        changes = [{"RootDirectory": "/srv/another-dot"}, {"User": "root"},
                   {"Group": "1000"}, {"Restart": "always"}, {"PrivatePIDs": "no"},
                   {"FragmentPath": "/etc/systemd/system/mirbi-infra.service"},
                   {"ExecStart": baseline["ExecStart"].replace("serve", "smoke")},
                   {"BindPaths": baseline["BindPaths"] + " /srv/private:/private:rbind"}]
        for changed in changes:
            with self.subTest(changed=changed):
                self.backend.observed["openrouter"] = {**baseline, **changed}
                self.backend.calls.clear()
                result = self.manager.tick()
                self.assertEqual(result["services"][0]["status"], "ownership_blocked")
                self.assertEqual(self.backend.calls, [])
        self.backend.observed["openrouter"] = RuntimeError("synthetic sensitive exception")
        self.assertEqual(self.manager.tick()["services"][0]["status"], "state_unavailable")

    def test_pause_is_durable_before_stop_and_resume_does_not_reset_retry_history(self):
        self.only_openrouter()
        self.manager.tick()
        history = self.state()["services"]["openrouter"]["attempts"]
        self.backend.observed["openrouter"] = service(self.root)
        original_stop = self.backend.stop
        def check_pause(target, current):
            self.assertTrue(self.state()["services"][target]["paused"])
            original_stop(target, current)
        self.backend.stop = check_pause
        self.manager.pause("openrouter", paused=True, stop=True)
        self.backend.calls.clear()
        self.reopen().tick()
        self.assertEqual(self.backend.calls, [])
        self.manager.pause("openrouter", paused=False)
        self.reopen().tick()
        self.assertEqual(self.backend.calls, [])  # Existing backoff still applies.
        self.assertEqual(self.state()["services"]["openrouter"]["attempts"], history)

    def test_roster_change_stops_new_actions_until_manager_restart_without_erasing_history(self):
        self.only_openrouter()
        self.manager.tick()
        path = self.root / "lifecycle/config.json"
        path.write_text(json.dumps({"schema_version": 1, "providers": ["kilo"], "transport": False}))
        with self.assertRaisesRegex(module.LifecycleBlocked, "configuration_changed"):
            self.manager.tick()
        new = self.reopen()
        result = new.tick()
        self.assertEqual([x["target"] for x in result["services"]], ["kilo"])
        self.assertEqual(self.state()["services"]["openrouter"]["attempts"], [10000])

    def test_singleton_flock_and_corrupt_state_fail_closed(self):
        with module._lock(self.root / "lifecycle/manager.lock", nonblocking=True), \
             self.assertRaisesRegex(module.LifecycleBlocked, "already_running"), \
             module._lock(self.root / "lifecycle/manager.lock", nonblocking=True):
            self.fail("second manager admitted")
        self.manager.state_path.write_text('{"schema_version":1,"schema_version":1}')
        self.manager.state_path.chmod(0o600)
        with self.assertRaises(module.LifecycleBlocked):
            self.manager.tick()
        self.assertEqual(self.backend.calls, [])

    def test_world_readable_symlink_hardlink_and_nonroot_operator_are_rejected(self):
        config = self.root / "lifecycle/config.json"
        config.chmod(0o644)
        with self.assertRaisesRegex(module.LifecycleBlocked, "unsafe_operator_mode"):
            self.reopen()
        config.chmod(0o600)
        backup = config.with_suffix(".backup")
        config.rename(backup)
        config.symlink_to(backup)
        with self.assertRaises(module.LifecycleBlocked):
            self.reopen()
        config.unlink()
        os.link(backup, config)
        with self.assertRaisesRegex(module.LifecycleBlocked, "unsafe_operator_file"):
            self.reopen()
        with mock.patch.object(module.os, "geteuid", return_value=1001), \
             self.assertRaisesRegex(module.LifecycleBlocked, "operator_root_required"):
            module.operator_root(self.root)

    def test_process_errors_never_leak_to_cli_or_receipt(self):
        marker = "SYNTHETIC_opaque_exception_must_not_appear"
        out = io.StringIO()
        with mock.patch.object(module, "Manager", side_effect=RuntimeError(marker)), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(module.main(["--staging-root", str(self.root), "once"]), 2)
        self.assertNotIn(marker, out.getvalue())
        self.assertEqual(json.loads(out.getvalue())["status"], "lifecycle_operation_blocked")

    def test_backend_stop_rechecks_full_identity_and_invocation_before_mutation(self):
        backend = module.ServiceBackend(self.root)
        observed = service(self.root)
        changed = service(self.root, invocation="2" * 32)
        with mock.patch.object(module, "_process_exited", return_value=contextlib.nullcontext(lambda: False)), \
             mock.patch.object(backend, "observe", return_value=changed), \
             mock.patch.object(module, "_command") as command, \
             self.assertRaisesRegex(module.LifecycleBlocked, "ownership_changed"):
            backend.stop("openrouter", observed)
        command.assert_not_called()

    def test_backend_launch_is_one_bounded_serve_subprocess_with_clean_environment(self):
        scripts = self.root / "scripts"
        scripts.mkdir()
        (scripts / "sandbox_pilot.py").write_text("# reviewed synthetic launcher")
        (scripts / "sandbox_pilot.py").chmod(0o644)
        with mock.patch.object(module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            module.ServiceBackend(self.root).start("openrouter")
        arguments, = run.call_args.args
        self.assertEqual(arguments[:3], ["/usr/bin/python3", "-I", "-B"])
        self.assertIn("--managed-lifecycle", arguments)
        self.assertIn("serve", arguments)
        self.assertNotIn("smoke", arguments)
        self.assertEqual(run.call_args.kwargs["timeout"], 60)
        self.assertEqual(run.call_args.kwargs["env"], module.CLEAN_ENV)
        self.assertNotIn("SYNTHETIC_SECRET", run.call_args.kwargs["env"])

    def test_health_probe_never_uses_admin_credentials_redirects_or_provider_urls(self):
        response = mock.Mock(status=200)
        response.read.return_value = b'{"ok":true,"name":"OpenDot","model":"synthetic"}'
        connection = mock.Mock()
        connection.getresponse.return_value = response
        with mock.patch.object(module.http.client, "HTTPConnection", return_value=connection) as construct:
            self.assertTrue(module.ServiceBackend(self.root).healthy("openrouter"))
        construct.assert_called_once_with("127.0.0.1", 7891, timeout=2)
        connection.request.assert_called_once_with("GET", "/api/health", headers={"Connection": "close"})
        response.status = 302
        with mock.patch.object(module.http.client, "HTTPConnection", return_value=connection):
            self.assertFalse(module.ServiceBackend(self.root).healthy("openrouter"))

    def test_gateway_health_requires_actual_connection_and_private_config_identity(self):
        path = self.root / "shared-transport/config/transport.json"
        path.parent.mkdir(parents=True)
        config = {"listen_port": 19099, "team_id": "TTEST", "channel_ids": ["CTEST"],
                  "instances": [{"instance_id": "openrouter"}]}
        path.write_text(json.dumps(config))
        path.chmod(0o600)
        healthy = {"ok": True, "connected": True, "team_id": "TTEST", "channel_id": "CTEST",
                   "instance_count": 1}
        response = mock.Mock(status=200)
        connection = mock.Mock()
        connection.getresponse.return_value = response
        backend = module.ServiceBackend(self.root)
        # Production relay config is owned by runtime UID65534, unlike lifecycle
        # manifests. Only this metadata read permits that specific second UID.
        original_read = module._read
        def metadata_read(file, **kwargs):
            if file == path:
                self.assertEqual(kwargs["owners"], (0, 65534))
                kwargs["owners"] = (self.owner,)
            return original_read(file, **kwargs)
        with mock.patch.object(module, "_read", side_effect=metadata_read), \
             mock.patch.object(module.http.client, "HTTPConnection", return_value=connection):
            response.read.return_value = json.dumps(healthy).encode()
            self.assertTrue(backend.healthy("transport"))
            connection.request.assert_called_with("GET", "/noosphere/slack/health",
                                                  headers={"Connection": "close"})
            for change in ({"connected": False}, {"connected": 1}, {"team_id": "TOTHER"},
                           {"channel_id": "COTHER"}, {"instance_count": 2}, {"instance_count": True}):
                with self.subTest(change=change):
                    response.read.return_value = json.dumps({**healthy, **change}).encode()
                    self.assertFalse(backend.healthy("transport"))


class ServiceStopTests(LifecycleFixture):
    @contextlib.contextmanager
    def scenario(self, snapshots, *, replies=(), after_stop=None, observed=None):
        """Only systemd reports, process liveness, and a monotonic clock are faked."""
        backend = module.ServiceBackend(self.root)
        observed = observed or service(self.root)
        state = {"now": 0.0, "exited": False, "last": (observed, False),
                 "snapshots": list(snapshots), "sleeps": [], "opened": False, "closed": False}
        responses = iter(replies)

        def observe(target, *, timeout=10):
            self.assertEqual(target, "openrouter")
            self.assertGreater(timeout, 0)
            if state["snapshots"]:
                state["last"] = state["snapshots"].pop(0)
            current, state["exited"] = state["last"]
            if isinstance(current, BaseException):
                raise current
            return copy.deepcopy(current)

        def command(argv, *, timeout=10):
            self.assertEqual(argv[-1], module.unit_name("openrouter"))
            reply = next(responses, 0)
            if isinstance(reply, BaseException):
                raise reply
            if "stop" in argv:
                self.assertEqual(timeout, 20)
                state["last"] = after_stop if after_stop is not None else (absent(), True)
            return subprocess.CompletedProcess(argv, reply, stdout="", stderr="synthetic private error")

        def sleep(delay):
            self.assertGreater(delay, 0)
            self.assertLessEqual(delay, 0.1)
            state["sleeps"].append(delay)
            state["now"] += delay

        @contextlib.contextmanager
        def watch(pid):
            self.assertEqual(pid, observed["MainPID"])
            state["opened"] = True
            try:
                yield lambda: state["exited"]
            finally:
                state["closed"] = True

        with mock.patch.object(backend, "observe", side_effect=observe) as observations, \
             mock.patch.object(module, "_process_exited", side_effect=watch), \
             mock.patch.object(module, "_command", side_effect=command) as commands, \
             mock.patch.object(module.time, "monotonic", side_effect=lambda: state["now"]), \
             mock.patch.object(module.time, "sleep", side_effect=sleep):
            try:
                yield backend, observed, commands, observations, state
            finally:
                if state["opened"]:
                    self.assertTrue(state["closed"])

    def test_one_main_term_waits_for_cleanup_then_stops_only_same_loaded_invocation(self):
        running = service(self.root)
        ended = {**running, "ActiveState": "inactive", "SubState": "dead", "MainPID": "0"}
        with self.scenario([(running, False), (running, False), (ended, True), (ended, True)]) as fixture:
            backend, observed, commands, observations, state = fixture
            backend.stop("openrouter", observed)
            self.assertEqual(commands.call_args_list, [
                mock.call(["/usr/bin/systemctl", "--no-ask-password", "kill", "--kill-whom=main",
                           "--signal=SIGTERM", module.unit_name("openrouter")], timeout=5),
                mock.call(["/usr/bin/systemctl", "--no-ask-password", "stop",
                           module.unit_name("openrouter")], timeout=20),
            ])
            self.assertEqual(state["sleeps"], [0.1])
            self.assertEqual(observations.call_count, 5)
        self.assert_state_untouched()

    def test_successful_term_and_collected_unit_never_issue_later_stop(self):
        running = service(self.root)
        with self.scenario([(running, False), (absent(), True)]) as fixture:
            backend, observed, commands, _, state = fixture
            backend.stop("openrouter", observed)
            self.assertEqual(commands.call_count, 1)
            self.assertIn("kill", commands.call_args.args[0])
            self.assertEqual(state["sleeps"], [])

    def test_timeout_keeps_one_term_and_uses_one_bounded_ordinary_stop(self):
        with self.scenario([(service(self.root), False)]) as fixture:
            backend, observed, commands, observations, state = fixture
            backend.stop("openrouter", observed)
            self.assertAlmostEqual(state["now"], 6.0)
            self.assertEqual(commands.call_count, 2)
            self.assertEqual(sum("kill" in call.args[0] for call in commands.call_args_list), 1)
            self.assertTrue(all(call.kwargs["timeout"] <= 1
                                for call in observations.call_args_list if call.kwargs))
        self.assert_state_untouched()

    def test_changed_invocation_pid_or_identity_after_term_aborts_without_stop(self):
        original = service(self.root)
        for delta in ({"InvocationID": "2" * 32}, {"MainPID": "9876"},
                      {"RootDirectory": "/srv/another-dot"}, {"PrivatePIDs": "no"}):
            with self.subTest(delta=delta), self.scenario([
                    (original, False), ({**original, **delta}, False)]) as fixture:
                backend, observed, commands, _, _ = fixture
                with self.assertRaises(module.LifecycleBlocked):
                    backend.stop("openrouter", observed)
                self.assertEqual(commands.call_count, 1)
                self.assertIn("kill", commands.call_args.args[0])

    def test_invocation_change_after_exit_before_final_stop_is_not_touched(self):
        original = service(self.root)
        ended = {**original, "ActiveState": "inactive", "MainPID": "0"}
        with self.scenario([(original, False), (ended, True),
                           (service(self.root, invocation="2" * 32), True)]) as fixture:
            backend, observed, commands, _, _ = fixture
            with self.assertRaisesRegex(module.LifecycleBlocked, "unit_ownership_changed"):
                backend.stop("openrouter", observed)
            self.assertEqual(commands.call_count, 1)

    def test_failed_term_is_safe_only_when_original_process_has_already_exited(self):
        original = service(self.root)
        for failure in (5, module.LifecycleBlocked("service_command_failed")):
            for gone in (False, True):
                with self.subTest(failure=type(failure).__name__, gone=gone), self.scenario([
                        (original, False), (absent() if gone else original, gone)],
                        replies=[failure]) as fixture:
                    backend, observed, commands, _, _ = fixture
                    if gone:
                        backend.stop("openrouter", observed)
                    else:
                        with self.assertRaisesRegex(module.LifecycleBlocked, "unit_stop_failed"):
                            backend.stop("openrouter", observed)
                    self.assertEqual(commands.call_count, 1)

    def test_gc_or_zero_pid_report_never_proves_a_live_original_process_has_exited(self):
        original = service(self.root)
        for reported in (absent(), {**original, "MainPID": "0", "ActiveState": "inactive"}):
            with self.subTest(reported=reported["LoadState"]), self.scenario([
                    (original, False), (reported, False)]) as fixture:
                backend, observed, commands, _, _ = fixture
                with self.assertRaisesRegex(module.LifecycleBlocked, "unit_process_still_running"):
                    backend.stop("openrouter", observed)
                self.assertEqual(commands.call_count, 1)

    def test_stop_code_alone_is_not_success_for_active_or_deactivating_unit(self):
        original = service(self.root)
        ended = {**original, "ActiveState": "inactive", "MainPID": "0"}
        for code in (0, 5):
            for active in ("active", "deactivating"):
                with self.subTest(code=code, active=active), self.scenario([
                        (original, False), (ended, True), (ended, True)], replies=[0, code],
                        after_stop=({**original, "ActiveState": active}, True)) as fixture:
                    backend, observed, commands, _, _ = fixture
                    with self.assertRaisesRegex(module.LifecycleBlocked, "unit_stop_failed"):
                        backend.stop("openrouter", observed)
                    self.assertEqual(commands.call_count, 2)

    def test_loaded_failed_unit_with_no_process_is_cleaned_without_a_term(self):
        original = {**service(self.root, active="failed"), "MainPID": "0"}
        with self.scenario([(original, True)], observed=original) as fixture:
            backend, observed, commands, _, _ = fixture
            backend.stop("openrouter", observed)
            self.assertEqual(commands.call_count, 1)
            self.assertIn("stop", commands.call_args.args[0])

    def test_invalid_original_pid_or_invocation_fails_before_process_or_systemd_actions(self):
        for delta in ({"MainPID": "1"}, {"MainPID": "-2"}, {"MainPID": "01"},
                      {"MainPID": "2147483648"}, {"MainPID": 1234}, {"InvocationID": ""}):
            with self.subTest(delta=delta), \
                 mock.patch.object(module, "_process_exited") as watched, \
                 mock.patch.object(module, "_command") as commands:
                with self.assertRaises(module.LifecycleBlocked):
                    module.ServiceBackend(self.root).stop("openrouter", {**service(self.root), **delta})
                watched.assert_not_called()
                commands.assert_not_called()

    def test_real_show_status_four_after_term_is_accepted_only_with_pidfd_exit(self):
        original = service(self.root)
        dead = {"Id": module.unit_name("openrouter"), "LoadState": "not-found",
                "ActiveState": "inactive", "SubState": "dead", "MainPID": "0", "InvocationID": ""}
        for exited in (False, True):
            state = {"gone": False}
            def command(argv, *, timeout=10, state=state, exited=exited):
                if "kill" in argv:
                    state["gone"] = exited
                    return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
                value = dead if state.get("shown") else original
                state["shown"] = True
                return subprocess.CompletedProcess(argv, 4 if value is dead else 0,
                    stdout="\n".join(key + "=" + item for key, item in value.items()), stderr="")
            with self.subTest(exited=exited), \
                 mock.patch.object(module, "_process_exited", return_value=contextlib.nullcontext(
                     lambda state=state: state["gone"])), \
                 mock.patch.object(module, "_command", side_effect=command) as calls:
                backend = module.ServiceBackend(self.root)
                if exited:
                    backend.stop("openrouter", original)
                else:
                    with self.assertRaisesRegex(module.LifecycleBlocked, "unit_process_still_running"):
                        backend.stop("openrouter", original)
                self.assertEqual(calls.call_count, 3)
                self.assertFalse(any("stop" in call.args[0] for call in calls.call_args_list))

    def test_nonzero_final_stop_after_gc_is_not_misclassified_as_process_failure(self):
        original = service(self.root)
        ended = {**original, "ActiveState": "inactive", "MainPID": "0"}
        with self.scenario([(original, False), (ended, True), (ended, True)], replies=[0, 5]) as fixture:
            backend, observed, commands, _, _ = fixture
            backend.stop("openrouter", observed)
            self.assertEqual(commands.call_count, 2)

    def test_unknown_process_identity_cannot_signal_or_stop_any_unit(self):
        for error in (PermissionError("private error"), OSError("private error")):
            with self.subTest(error=type(error).__name__), \
                 mock.patch.object(module.os, "pidfd_open", side_effect=error), \
                 mock.patch.object(module, "_command") as commands:
                with self.assertRaisesRegex(module.LifecycleBlocked, "unit_process_unavailable"):
                    module.ServiceBackend(self.root).stop("openrouter", service(self.root))
                commands.assert_not_called()

    def test_actual_pidfd_tracks_child_exit_and_is_closed_without_signalling(self):
        child = subprocess.Popen([sys.executable, "-I", "-c", "import sys; sys.stdin.buffer.read(1)"],
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        real_open = os.pidfd_open
        descriptors = []
        def capture(pid, flags):
            fd = real_open(pid, flags)
            descriptors.append(fd)
            return fd
        try:
            with mock.patch.object(module.os, "pidfd_open", side_effect=capture):
                with module._process_exited(str(child.pid)) as exited:
                    self.assertFalse(exited())
                    child.communicate(b"x", timeout=3)
                    self.assertEqual(child.returncode, 0)
                    self.assertTrue(exited())
                with self.assertRaises(OSError):
                    os.fstat(descriptors[0])
        finally:
            if child.poll() is None:
                child.communicate(b"x", timeout=3)


class InstallationTests(LifecycleFixture):
    def setUp(self):
        super().setUp()
        scripts = self.root / "scripts"
        scripts.mkdir()
        for name in module.CODE_FILES:
            (scripts / name).write_bytes((SCRIPT.parent / name).read_bytes())
            (scripts / name).chmod(0o644)
        self.install = self.root / "synthetic-system-units"
        self.install.mkdir(mode=0o755)
        patcher = mock.patch.object(module, "INSTALL_DIRECTORY", self.install)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_generated_unit_has_mount_dependency_sandboxed_children_and_bounded_manager_restarts(self):
        text = module.render_unit(self.root).decode()
        self.assertIn("RequiresMountsFor=" + str(self.root), text)
        self.assertIn("After=local-fs.target network-online.target", text)
        self.assertIn("StartLimitBurst=3", text)
        self.assertIn("RestartSec=30", text)
        self.assertIn("ProtectSystem=strict", text)
        self.assertIn("IPAddressDeny=any", text)
        self.assertIn("InaccessiblePaths=-" + str(self.root / "admin-vault"), text)
        for unwanted in ("sudo", "nsenter", "remount", "LLM_", "xoxb-", "WantedBy=mirbi"):
            self.assertNotIn(unwanted, text)

    def test_reviewed_install_is_exact_idempotent_and_never_enables_or_starts(self):
        marker = self.install / "mirbi-infra.service"
        marker.write_bytes(b"existing infrastructure untouched")
        with mock.patch.object(module.subprocess, "run") as calls:
            prepared = module.prepare_install(self.root)
            self.assertEqual(prepared["status"], "installation_prepared")
            self.assertFalse((self.install / module.MANAGER_UNIT).exists())
            first = module.install_reviewed(self.root)
            second = module.install_reviewed(self.root)
        calls.assert_not_called()
        self.assertEqual(first["status"], "unit_installed")
        self.assertEqual(second["status"], "unit_already_installed")
        self.assertEqual(marker.read_bytes(), b"existing infrastructure untouched")
        self.assertEqual((self.install / module.MANAGER_UNIT).stat().st_mode & 0o777, 0o644)
        self.assertFalse(first["boot_enabled"])

    def test_unit_code_or_manifest_changed_after_review_cannot_install(self):
        for field in ("unit", "code", "manifest"):
            with self.subTest(field=field):
                module.prepare_install(self.root)
                if field == "unit":
                    path = self.root / "lifecycle" / module.MANAGER_UNIT
                    path.write_bytes(path.read_bytes() + b"ExecStart=/bin/unsafe\n")
                elif field == "code":
                    path = self.root / "scripts/sandbox_pilot.py"
                    path.write_bytes(path.read_bytes() + b"# changed after review\n")
                else:
                    path = self.root / "lifecycle/install-manifest.json"
                    value = json.loads(path.read_text())
                    value["unit"] = "mirbi-infra.service"
                    path.write_text(json.dumps(value))
                with self.assertRaises(module.LifecycleBlocked):
                    module.install_reviewed(self.root)
                self.assertFalse((self.install / module.MANAGER_UNIT).exists())

    def test_replacement_is_review_bound_and_keeps_previous_file_backup(self):
        destination = self.install / module.MANAGER_UNIT
        previous = b"# Noosphere OpenDot lifecycle v1; older reviewed revision\n"
        destination.write_bytes(previous)
        destination.chmod(0o644)
        module.prepare_install(self.root)
        module.install_reviewed(self.root)
        self.assertEqual((self.root / "lifecycle" / (module.MANAGER_UNIT + ".previous")).read_bytes(), previous)
        self.assertEqual(destination.read_bytes(), module.render_unit(self.root))

    def test_unrelated_or_raced_existing_unit_never_overwritten(self):
        destination = self.install / module.MANAGER_UNIT
        destination.write_bytes(b"[Service]\nExecStart=/bin/unrelated\n")
        with self.assertRaisesRegex(module.LifecycleBlocked, "existing_unit_not_owned"):
            module.prepare_install(self.root)
        destination.unlink()
        module.prepare_install(self.root)
        destination.write_bytes(b"# Noosphere OpenDot lifecycle v1; raced install\n")
        with self.assertRaisesRegex(module.LifecycleBlocked, "installed_unit_changed"):
            module.install_reviewed(self.root)
        self.assertIn(b"raced install", destination.read_bytes())

    def test_atomic_install_failure_preserves_previous_unit_and_never_uses_fallback(self):
        destination = self.install / module.MANAGER_UNIT
        old = b"# Noosphere OpenDot lifecycle v1; old\n"
        destination.write_bytes(old)
        module.prepare_install(self.root)
        replace = module.os.replace
        def reject_unit(source, target):
            if Path(target) == destination:
                raise PermissionError("SYNTHETIC_READ_ONLY_OR_APPROVAL_FAILURE")
            return replace(source, target)
        with mock.patch.object(module.os, "replace", side_effect=reject_unit), \
             mock.patch.object(module.subprocess, "run") as commands, \
             self.assertRaises(PermissionError):
            module.install_reviewed(self.root)
        self.assertEqual(destination.read_bytes(), old)
        commands.assert_not_called()

    def enable_maintenance(self):
        config = {"schema_version": 1, "providers": list(module.AUTO_MAINTENANCE),
                  "transport": True, "maintenance": list(module.AUTO_MAINTENANCE)}
        (self.root / "lifecycle/config.json").write_text(json.dumps(config))
        script = self.root / "scripts/maintain_free_routes.py"
        script.write_text("# reviewed synthetic GET-only fixture")
        script.chmod(0o644)
        enrollments = self.root / "lifecycle/enrollments"
        enrollments.mkdir(mode=0o700, exist_ok=True)
        return enrollments

    def test_maintenance_units_are_explicit_network_enabled_and_write_only_policy_and_receipts(self):
        self.enable_maintenance()
        prepared = module.prepare_install(self.root)
        self.assertEqual(set(prepared["units"]), {module.MANAGER_UNIT, module.MAINTENANCE_UNIT,
                                                 module.MAINTENANCE_TIMER})
        service_text = (self.root / "lifecycle" / module.MAINTENANCE_UNIT).read_text()
        timer = (self.root / "lifecycle" / module.MAINTENANCE_TIMER).read_text()
        self.assertIn("RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6", service_text)
        self.assertNotIn("IPAddressDeny=any", service_text)
        self.assertIn("TimeoutStartSec=270", service_text)
        self.assertIn("Restart=no", service_text)
        self.assertIn("OnCalendar=*-*-* *:00/5:00", timer)
        self.assertIn("Persistent=yes", timer)
        writable = next(x for x in service_text.splitlines() if x.startswith("ReadWritePaths="))
        self.assertNotIn("budget", writable)
        self.assertNotIn("/data", writable)
        self.assertNotIn("admin-vault", writable)
        for provider in module.AUTO_MAINTENANCE:
            self.assertIn(str(self.root / "instances" / provider / "config"), writable)
        self.assertIn("InaccessiblePaths=-" + str(self.root / "admin-vault"), service_text)
        self.assertFalse(any((self.root / "lifecycle/enrollments").iterdir()))

    def test_three_file_installer_rejects_all_unreviewed_names_and_rolls_back_partial_copy(self):
        self.enable_maintenance()
        module.prepare_install(self.root)
        manifest_path = self.root / "lifecycle/install-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["files"]["mirbi-infra.service"] = manifest["files"][module.MANAGER_UNIT]
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(module.LifecycleBlocked, "invalid_install_manifest"):
            module.install_reviewed(self.root)
        self.assertEqual(list(self.install.iterdir()), [])
        module.prepare_install(self.root)
        original_atomic = module._atomic
        def partial_failure(path, value, **kwargs):
            if path == self.install / module.MAINTENANCE_UNIT:
                original_atomic(path, value, **kwargs)
                raise OSError("synthetic post-replace fsync failure")
            return original_atomic(path, value, **kwargs)
        with mock.patch.object(module, "_atomic", side_effect=partial_failure), \
             self.assertRaises(OSError):
            module.install_reviewed(self.root)
        self.assertEqual(list(self.install.iterdir()), [])
        module.install_reviewed(self.root)
        self.assertEqual({x.name for x in self.install.iterdir()}, {
            module.MANAGER_UNIT, module.MAINTENANCE_UNIT, module.MAINTENANCE_TIMER})

    def test_maintenance_never_enrolls_and_four_checks_are_bounded_independent_and_redacted(self):
        enrollments = self.enable_maintenance()
        with mock.patch.object(module, "_command") as run:
            initial = module.maintenance(self.root)
        run.assert_not_called()
        self.assertEqual({row["status"] for row in initial["providers"]}, {"blocked"})
        self.assertEqual(list(enrollments.iterdir()), [])
        for provider in module.AUTO_MAINTENANCE:
            path = enrollments / (provider + ".json")
            path.write_bytes(b'{"synthetic_enrollment":"opaque-binding-not-inspected"}')
            path.chmod(0o600)
        marker = "SYNTHETIC_opaque_child_error_or_extra_field"
        good = subprocess.CompletedProcess([], 0, json.dumps({"status": "ready",
            "generation_requests": 0, "policy_changed": True, "private_extra": marker}), marker)
        replies = [good, module.LifecycleBlocked("service_command_failed"), good, good]
        with mock.patch.object(module, "_command", side_effect=replies) as run:
            result = module.maintenance(self.root)
        self.assertEqual(run.call_count, 4)
        self.assertEqual([row["status"] for row in result["providers"]],
                         ["ready", "blocked", "ready", "ready"])
        self.assertIsNone(result["providers"][1]["policy_changed"])
        for call, provider in zip(run.call_args_list, module.AUTO_MAINTENANCE):
            command = call.args[0]
            self.assertIn("refresh", command)
            self.assertNotIn("enroll", command)
            self.assertNotIn("--replace-enrollment", command)
            self.assertIn(str(self.root / "instances" / provider), command)
            self.assertIn(str(enrollments / (provider + ".json")), command)
            self.assertEqual(call.kwargs["timeout"], 60)
            self.assertEqual(command[-2:], ["--ttl-seconds", "900"])
        receipt = (self.root / "lifecycle/maintenance-last.json").read_text()
        self.assertNotIn(marker, receipt)
        self.assertNotIn("opaque-binding", receipt)
        self.assert_state_untouched()

    def test_maintenance_cannot_select_human_proof_routes_or_nonconfigured_instances(self):
        base = {"schema_version": 1, "providers": ["openrouter", "gemini"], "transport": True}
        for selected in (["gemini"], ["kiwi"], ["kilo"], ["openrouter", "openrouter"], True):
            with self.subTest(selected=selected), self.assertRaises(module.LifecycleBlocked):
                module.validate_config({**base, "maintenance": selected})

    def test_maintenance_preserves_provider_bound_quota_time_and_only_safe_metadata(self):
        enrollments = self.enable_maintenance()
        for provider in module.AUTO_MAINTENANCE:
            path = enrollments / (provider + ".json")
            path.write_bytes(b'{"synthetic_enrollment":true}')
            path.chmod(0o600)
        marker = "SYNTHETIC_opaque_account_or_provider_body"
        receipts = [maintenance_receipt(provider, known=provider == "openrouter")
                    for provider in module.AUTO_MAINTENANCE]
        for receipt in receipts:
            receipt.update(account={"secret_extra": marker}, private_extra=marker,
                           requests=[{"raw": marker}])
        responses = [subprocess.CompletedProcess([], 0, json.dumps(value), marker) for value in receipts]
        with mock.patch.object(module, "_command", side_effect=responses), \
             mock.patch.object(module.time, "time", return_value=1800000010):
            result = module.maintenance(self.root)
        row = result["providers"][0]
        self.assertEqual(row["provider_quota"], receipts[0]["provider_quota"])
        self.assertEqual(row["checked_at"], receipts[0]["checked_at"])
        self.assertNotEqual(module._receipt_time(row["checked_at"]), result["checked_at"])
        self.assertEqual(row["proof_expires_at"], receipts[0]["proof_expires_at"])
        self.assertEqual(row["reason"], "fresh_public_route_evidence")
        for row in result["providers"][1:]:
            self.assertEqual(row["provider_quota"]["status"], "unknown")
            self.assertIsNone(row["provider_quota"]["remaining_requests"])
        saved = (self.root / "lifecycle/maintenance-last.json").read_text()
        self.assertNotIn(marker, saved)
        self.assertNotIn('"account"', saved)
        self.assertNotIn('"requests"', saved)
        self.assert_state_untouched()

    def test_invalid_quota_metadata_never_leaves_a_known_counter_or_raw_error(self):
        cases = [
            ("remaining_requests", True), ("remaining_requests", -1),
            ("remaining_requests", 3.0), ("limit_requests", 10**12 + 1),
            ("used_requests", 18), ("remaining_tokens", 100),
            ("source", "https://openrouter.ai/api/v1/key?secret=SYNTHETIC_SECRET"),
            ("window", "local_day"), ("observed_at", "SYNTHETIC_SECRET"),
            ("observed_at", "2027-01-15T08:00:00+02:00"),
            ("status", "unknown"), ("status", {"private": "SYNTHETIC_SECRET"}),
        ]
        for field, value in cases:
            receipt = maintenance_receipt()
            receipt["provider_quota"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(module.LifecycleBlocked):
                module._maintenance_metadata("openrouter", receipt, 1800000010)
        for provider in ("kilo", "routeway", "requesty"):
            with self.subTest(provider=provider), self.assertRaises(module.LifecycleBlocked):
                module._maintenance_metadata(provider, maintenance_receipt(provider), 1800000010)
        for field, value in (("provider", "kilo"), ("reason", "SYNTHETIC_SECRET"),
                             ("checked_at", "2027-01-15T09:00:00+00:00"),
                             ("proof_expires_at", "SYNTHETIC_SECRET")):
            receipt = maintenance_receipt()
            receipt[field] = value
            with self.subTest(field=field), self.assertRaises(module.LifecycleBlocked):
                module._maintenance_metadata("openrouter", receipt, 1800000010)
        enrollments = self.enable_maintenance()
        for provider in module.AUTO_MAINTENANCE:
            path = enrollments / (provider + ".json")
            path.write_bytes(b'{"synthetic_enrollment":true}')
            path.chmod(0o600)
        malformed = maintenance_receipt()
        malformed["reason"] = "SYNTHETIC_SECRET"
        response = subprocess.CompletedProcess([], 0, json.dumps(malformed), "SYNTHETIC_SECRET")
        with mock.patch.object(module, "_command", return_value=response):
            result = module.maintenance(self.root)
        for row in result["providers"]:
            self.assertEqual(row["status"], "blocked")
            self.assertIsNone(row["policy_changed"])
            self.assertEqual(row["provider_quota"], module._unknown_quota())
        self.assertNotIn("SYNTHETIC_SECRET", (self.root / "lifecycle/maintenance-last.json").read_text())

    def test_exhausted_quota_is_preserved_without_turning_unknown_into_zero(self):
        receipt = maintenance_receipt()
        receipt.update(status="blocked", reason="provider_quota_exhausted")
        receipt["provider_quota"].update(status="exhausted", remaining_requests=0, used_requests=20)
        metadata = module._maintenance_metadata("openrouter", receipt, 1800000010)
        self.assertEqual(metadata["provider_quota"]["remaining_requests"], 0)
        self.assertEqual(metadata["provider_quota"]["status"], "exhausted")
        unknown = module._maintenance_metadata("requesty", maintenance_receipt("requesty", known=False), 1800000010)
        self.assertIsNone(unknown["provider_quota"]["remaining_requests"])
        self.assertIsNone(unknown["provider_quota"]["remaining_tokens"])

    def test_metadata_reason_enum_matches_reviewed_maintainer_without_importing_it(self):
        source = ast.parse((SCRIPT.parent / "maintain_free_routes.py").read_text())
        assignment = next(node for node in source.body if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == "ERROR_CODES"
                                  for target in node.targets))
        codes = ast.literal_eval(assignment.value.args[0])
        self.assertEqual(module.MAINTENANCE_REASONS, codes | {"fresh_public_route_evidence"})

    def test_coordination_has_explicit_opt_in_local_rpc_only_and_no_native_data_access(self):
        config_path = self.root / "lifecycle/config.json"
        config = json.loads(config_path.read_text())
        for value in (1, "true", None):
            with self.subTest(value=value), self.assertRaises(module.LifecycleBlocked):
                module.validate_config({**config, "coordination": value})
        config["coordination"] = True
        config_path.write_text(json.dumps(config))
        script = self.root / "scripts/coordination.py"
        script.write_text("# reviewed synthetic local-RPC-only CLI")
        script.chmod(0o644)
        prepared = module.prepare_install(self.root)
        self.assertEqual(set(prepared["units"]), {module.MANAGER_UNIT, module.COORDINATION_UNIT,
                                                 module.COORDINATION_TIMER})
        text = (self.root / "lifecycle" / module.COORDINATION_UNIT).read_text()
        timer = (self.root / "lifecycle" / module.COORDINATION_TIMER).read_text()
        self.assertIn("coordination.py --staging-root " + str(self.root) + " once", text)
        self.assertIn("IPAddressDeny=any\nIPAddressAllow=localhost", text)
        self.assertIn("TimeoutStartSec=45", text)
        self.assertIn("Restart=no", text)
        self.assertIn("OnBootSec=30", timer)
        self.assertIn("OnUnitActiveSec=60", timer)
        self.assertIn("MemoryMax=128M", text)
        self.assertIn("CPUQuota=10%", text)
        hidden = next(x for x in text.splitlines() if x.startswith("InaccessiblePaths="))
        for name in module.PROVIDERS:
            self.assertIn(str(self.root / "instances" / name / "data"), hidden)
        writable = next(x for x in text.splitlines() if x.startswith("ReadWritePaths="))
        self.assertIn(str(self.root / "lifecycle/coordinator"), writable)
        self.assertNotIn("budget", writable)
        self.assertNotIn("/data", writable)
        self.assertNotIn("admin-vault", writable)
        self.assertNotIn(str(self.root / "instances/gemini/config"), writable)

    def test_five_exact_unit_bundle_requires_reviewed_coordinator_code_and_is_atomic(self):
        self.enable_maintenance()
        config_path = self.root / "lifecycle/config.json"
        config = json.loads(config_path.read_text())
        config["coordination"] = True
        config_path.write_text(json.dumps(config))
        script = self.root / "scripts/coordination.py"
        script.write_text("# reviewed local RPC coordinator")
        script.chmod(0o644)
        prepared = module.prepare_install(self.root)
        self.assertEqual(len(prepared["units"]), 5)
        script.write_text("# changed after operator review")
        with self.assertRaisesRegex(module.LifecycleBlocked, "reviewed_code_changed"):
            module.install_reviewed(self.root)
        self.assertEqual(list(self.install.iterdir()), [])
        module.prepare_install(self.root)
        installed = module.install_reviewed(self.root)
        self.assertEqual(set(installed["units"]), {module.MANAGER_UNIT, module.MAINTENANCE_UNIT,
            module.MAINTENANCE_TIMER, module.COORDINATION_UNIT, module.COORDINATION_TIMER})
        self.assertFalse(installed["services_started"])

    def enable_knowledge(self):
        config_path = self.root / "lifecycle/config.json"
        config = json.loads(config_path.read_text())
        config.update(coordination=True, knowledge=True)
        config_path.write_text(json.dumps(config))
        for name in ("coordination.py", "publish_knowledge.py"):
            script = self.root / "scripts" / name
            script.write_text("# reviewed synthetic operator adapter\n")
            script.chmod(0o644)

    def test_knowledge_requires_boolean_opt_in_and_the_scoped_authority(self):
        base = {"schema_version": 1, "providers": ["openrouter"], "transport": True,
                "coordination": True}
        for value in (1, "true", None):
            with self.subTest(value=value), self.assertRaises(module.LifecycleBlocked):
                module.validate_config({**base, "knowledge": value})
        for changed in ({"coordination": False}, {"providers": ["kilo"]}):
            with self.subTest(changed=changed), self.assertRaises(module.LifecycleBlocked):
                module.validate_config({**base, "knowledge": True, **changed})
        initial = module.prepare_install(self.root)
        self.assertNotIn(module.KNOWLEDGE_UNIT, initial["units"])
        fresh = self.root / "fresh"
        fresh.mkdir(mode=0o700)
        with mock.patch.object(module.subprocess, "run") as commands:
            result = module.prepare(fresh, ["openrouter"], True, coordination=True, knowledge=True)
        commands.assert_not_called()
        self.assertTrue(result["knowledge"])
        self.assertFalse(result["services_started"])
        self.assertEqual((fresh / "lifecycle/shared-knowledge").stat().st_mode & 0o777, 0o700)
        with mock.patch.object(module, "prepare", return_value={"status": "prepared"}) as prepare, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(["--staging-root", str(fresh), "prepare", "--providers",
                                          "openrouter", "--coordination", "--knowledge"]), 0)
        self.assertTrue(prepare.call_args.kwargs["knowledge"])

    def test_knowledge_unit_has_only_existing_backend_writes_and_authority_rpc_access(self):
        self.enable_knowledge()
        prepared = module.prepare_install(self.root)
        self.assertEqual(set(prepared["units"]), {module.MANAGER_UNIT, module.COORDINATION_UNIT,
            module.COORDINATION_TIMER, module.KNOWLEDGE_UNIT, module.KNOWLEDGE_TIMER})
        text = (self.root / "lifecycle" / module.KNOWLEDGE_UNIT).read_text()
        timer = (self.root / "lifecycle" / module.KNOWLEDGE_TIMER).read_text()
        lines = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        self.assertEqual(lines["ExecStart"], "/usr/bin/python3 -I -B " + str(self.root / "scripts/publish_knowledge.py")
                         + " --staging-root " + str(self.root) + " once")
        self.assertEqual(set(lines["ReadWritePaths"].split()), {
            str(self.root / "lifecycle/shared-knowledge"), str(module.KNOWLEDGE_DATABASE.parent),
            str(module.KNOWLEDGE_OBJECTS)})
        self.assertEqual(set(lines["ReadOnlyPaths"].split()), {
            str(self.root / "lifecycle/coordinator/config.json"),
            str(self.root / "lifecycle/coordinator/state.json"),
            str(self.root / "lifecycle/coordinator/keys/openrouter.key"),
            str(self.root / "scripts"), str(module.KNOWLEDGE_MEMORY_MODULE),
            str(module.KNOWLEDGE_UNIFIED_MODULE)})
        for hidden in ("admin-vault", "instances", "budget", "shared-transport", "upstream", ".venv-pilot"):
            self.assertIn("-" + str(self.root / hidden), lines["InaccessiblePaths"].split())
        for provider in (*module.PROVIDERS, "gateway"):
            if provider != "openrouter":
                self.assertIn("-" + str(self.root / "lifecycle/coordinator/keys" / (provider + ".key")),
                              lines["InaccessiblePaths"].split())
        self.assertEqual(lines["ProtectSystem"], "strict")
        self.assertEqual(lines["ProtectHome"], "yes")
        self.assertEqual(lines["RestrictAddressFamilies"], "AF_INET")
        self.assertEqual(lines["CapabilityBoundingSet"], "CAP_DAC_OVERRIDE CAP_SETUID CAP_SETGID")
        self.assertEqual(lines["IPAddressDeny"], "any")
        self.assertEqual(lines["IPAddressAllow"], "127.0.0.1/32")
        self.assertEqual(lines["TimeoutStartSec"], "45")
        self.assertEqual(lines["Restart"], "no")
        self.assertIn("OnUnitActiveSec=60", timer)
        self.assertIn("OnBootSec=30", timer)
        self.assert_state_untouched()

    def test_knowledge_paths_match_existing_backend_contract_without_importing_a_database(self):
        source = ast.parse((SCRIPT.parent / "publish_knowledge.py").read_text())
        constants = {node.targets[0].id: node.value for node in source.body
                     if isinstance(node, ast.Assign) and len(node.targets) == 1
                     and isinstance(node.targets[0], ast.Name)}
        for native, local in (("MEMORY_MODULE", "KNOWLEDGE_MEMORY_MODULE"),
                              ("UNIFIED_MODULE", "KNOWLEDGE_UNIFIED_MODULE"),
                              ("DATABASE", "KNOWLEDGE_DATABASE"), ("OBJECTS", "KNOWLEDGE_OBJECTS")):
            with self.subTest(constant=native):
                self.assertEqual(str(getattr(module, local)), ast.literal_eval(constants[native].args[0]))

    def test_seven_unit_bundle_pins_publisher_and_rolls_back_partial_knowledge_install(self):
        self.enable_maintenance()
        self.enable_knowledge()
        prepared = module.prepare_install(self.root)
        self.assertEqual(len(prepared["units"]), 7)
        script = self.root / "scripts/publish_knowledge.py"
        script.write_text("# changed after operator review\n")
        with self.assertRaisesRegex(module.LifecycleBlocked, "reviewed_code_changed"):
            module.install_reviewed(self.root)
        self.assertEqual(list(self.install.iterdir()), [])
        module.prepare_install(self.root)
        original_atomic = module._atomic
        def partial_failure(path, value, **kwargs):
            if path == self.install / module.KNOWLEDGE_UNIT:
                original_atomic(path, value, **kwargs)
                raise OSError("synthetic post-replace failure in knowledge unit")
            return original_atomic(path, value, **kwargs)
        with mock.patch.object(module, "_atomic", side_effect=partial_failure), self.assertRaises(OSError):
            module.install_reviewed(self.root)
        self.assertEqual(list(self.install.iterdir()), [])
        with mock.patch.object(module.subprocess, "run") as commands:
            result = module.install_reviewed(self.root)
        commands.assert_not_called()
        self.assertEqual(set(result["units"]), {module.MANAGER_UNIT, module.MAINTENANCE_UNIT,
            module.MAINTENANCE_TIMER, module.COORDINATION_UNIT, module.COORDINATION_TIMER,
            module.KNOWLEDGE_UNIT, module.KNOWLEDGE_TIMER})
        self.assertFalse(result["services_started"])
        self.assertFalse(result["boot_enabled"])

    @unittest.skipUnless(shutil.which("systemd-analyze"), "Read-only systemd unit verifier unavailable")
    def test_generated_units_pass_real_systemd_verifier_without_starting_services(self):
        # verify parses unit definitions; it does not enable/start any unit or
        # execute ExecStart. All input artifacts live in this isolated tempdir.
        binary = self.root / ".venv-pilot/bin/python"
        binary.parent.mkdir(parents=True)
        binary.symlink_to("/usr/bin/python3")
        files = {module.MANAGER_UNIT: module.render_unit(self.root)}
        files.update(module.render_maintenance_units(self.root, list(module.AUTO_MAINTENANCE)))
        files.update(module.render_coordination_units(self.root, ["openrouter", "kilo"]))
        files.update(module.render_knowledge_units(self.root))
        paths = []
        for name, value in files.items():
            path = self.root / "lifecycle" / name
            path.write_bytes(value)
            paths.append(str(path))
        result = subprocess.run([shutil.which("systemd-analyze"), "verify", "--man=no", *paths],
                                capture_output=True, text=True, timeout=20, check=False,
                                env=module.CLEAN_ENV)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
