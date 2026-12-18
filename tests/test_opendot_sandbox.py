"""Synthetic filesystem and loopback TCP checks; no system services or providers."""
import errno
import importlib.util
import json
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "integrations/opendot/sandbox_pilot.py"
SPEC = importlib.util.spec_from_file_location("sandbox_under_test", SCRIPT)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        for name in ("upstream", ".venv-pilot", "budget", "scripts"):
            (self.root / name).mkdir()
        (self.root / "scripts/pilot_entry.py").write_text("# synthetic entry")
        self.budget = self.root / "budget/budget.sqlite3"
        self.budget.write_bytes(b"existing ledger history")
        self.create_instance("openrouter", "https://openrouter.ai/api/v1")
        self.create_instance("kilo", "https://ai-gateway.kilo.ai/api/v1")

    def create_instance(self, provider, base):
        instance = self.root / "instances" / provider
        (instance / "data").mkdir(parents=True)
        (instance / "config").mkdir()
        (instance / "config/runtime.env").write_text(
            "DOT_LLM_BUDGET_DB=" + str(self.budget) + "\n")
        (instance / "data/vault.enc").write_bytes(b"opaque native vault")
        (instance / "receipt.json").write_text(json.dumps({
            "agents": 1, "provider": provider, "model": "synthetic/model:free", "base_url": base,
            "enabled": True, "inference_allowed": True}))
        (instance / "config/llm-policy.json").write_text(json.dumps({
            "enabled": True, "providers": [{"provider": provider, "base_url": base,
                "model": "synthetic/model:free", "limits": {"max_output_tokens": 1024}}]}))
        return instance

    def command(self, provider="openrouter", mode="serve", runtime_seconds=None,
                managed_lifecycle=False):
        inactive = subprocess.CompletedProcess([], 3, "inactive\n", "")
        with mock.patch.object(module.os, "geteuid", return_value=0), \
             mock.patch.object(module.os, "chown"), \
             mock.patch.object(module.subprocess, "run", return_value=inactive), \
             mock.patch.object(module.socket, "socket"):
            return module.build_command(self.root, mode, "transport", provider,
                                        runtime_seconds=runtime_seconds,
                                        managed_lifecycle=managed_lifecycle)

    def test_explicit_supervised_serve_removes_only_process_expiry(self):
        original = self.command()
        managed = self.command(managed_lifecycle=True)
        self.assertEqual(managed, ["--property=RuntimeMaxSec=infinity"
                                  if x == "--property=RuntimeMaxSec=1800" else x for x in original])
        self.assertIn("--property=Restart=no", managed)
        self.assertEqual(self.budget.read_bytes(), b"existing ledger history")

    def test_supervision_never_extends_smoke_or_combines_with_bounded_override(self):
        for mode, seconds, managed in (("smoke", None, True), ("inspect", None, True),
                                       ("serve", 86400, True), ("serve", None, "true")):
            with self.subTest(mode=mode, seconds=seconds, managed=managed), \
                 mock.patch.object(module.os, "geteuid") as identity, \
                 mock.patch.object(module.subprocess, "run") as service, \
                 self.assertRaises(ValueError):
                module.build_command(self.root, mode, "transport", runtime_seconds=seconds,
                                     managed_lifecycle=managed)
            identity.assert_not_called()
            service.assert_not_called()

    def test_explicit_serve_lifetime_changes_only_runtime_limit(self):
        policy = self.root / "instances/openrouter/config/llm-policy.json"
        environment = self.root / "instances/openrouter/config/runtime.env"
        before = {path: path.read_bytes() for path in (policy, environment, self.budget)}
        original = self.command()
        self.assertIn("--property=RuntimeMaxSec=1800", original)
        for seconds in (1, 86400):
            with self.subTest(seconds=seconds):
                extended = self.command(runtime_seconds=seconds)
                expected = [f"--property=RuntimeMaxSec={seconds}"
                            if arg == "--property=RuntimeMaxSec=1800" else arg for arg in original]
                self.assertEqual(extended, expected)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertIn("--property=Restart=no", original)
        self.assertIn("--collect", original)

    def test_invalid_runtime_rejected_before_operator_or_service_access(self):
        for seconds in (0, -1, 86401, True, False, 1800.0, "1800"):
            with self.subTest(seconds=seconds), \
                 mock.patch.object(module.os, "geteuid") as identity, \
                 mock.patch.object(module.subprocess, "run") as service, \
                 self.assertRaisesRegex(ValueError, "invalid_runtime_seconds"):
                module.build_command(self.root, "serve", "transport", runtime_seconds=seconds)
            identity.assert_not_called()
            service.assert_not_called()
            self.assertFalse((self.root / "rootfs").exists())
        self.assertEqual(self.budget.read_bytes(), b"existing ledger history")

    def test_inspect_and_smoke_keep_short_limits_and_reject_runtime_override(self):
        for mode in ("inspect", "smoke"):
            self.assertIn("--property=RuntimeMaxSec=150", self.command(mode=mode))
            with self.subTest(mode=mode), \
                 mock.patch.object(module.os, "geteuid") as identity, \
                 mock.patch.object(module.subprocess, "run") as service, \
                 self.assertRaisesRegex(ValueError, "runtime_seconds_serve_only"):
                module.build_command(self.root, mode, "transport", runtime_seconds=86400)
            identity.assert_not_called()
            service.assert_not_called()

    def test_cli_passes_explicit_lifetime_to_existing_serve_only(self):
        argv = [str(SCRIPT), "--staging-root", str(self.root), "serve",
                "--provider", "kilo", "--runtime-seconds", "86400"]
        result = subprocess.CompletedProcess([], 0)
        with mock.patch("sys.argv", argv), \
             mock.patch.object(module, "build_command", return_value=["synthetic-systemd"]) as build, \
             mock.patch.object(module.subprocess, "run", return_value=result) as run, \
             self.assertRaises(SystemExit) as stopped:
            module.main()
        self.assertEqual(stopped.exception.code, 0)
        build.assert_called_once_with(self.root, "serve", "transport", "kilo", runtime_seconds=86400,
                                      managed_lifecycle=False)
        run.assert_called_once_with(["synthetic-systemd"], check=False)

    def test_native_entry_own_instance_only_and_shared_budget_unchanged(self):
        command = self.command("kilo")
        line = " ".join(command)
        self.assertIn(f"{self.root}/instances/kilo/data:/data", line)
        self.assertNotIn("instances/openrouter", line)
        self.assertNotIn("admin-vault", line)
        self.assertIn(f"{self.root}/budget:/budget", line)
        self.assertIn("--setenv=LLM_BASE_URL=https://ai-gateway.kilo.ai/api/v1", command)
        self.assertIn("--setenv=LLM_MAX_TOKENS=1024", command)
        self.assertIn("--setenv=DOT_PORT=7892", command)
        self.assertEqual(command[-4:], ["--provider", "kilo", "--port", "7892"])
        self.assertEqual(self.budget.read_bytes(), b"existing ledger history")

    def test_provider_units_ports_rootfs_do_not_collide(self):
        first, second = self.command(), self.command("kilo")
        for prefix in ("--unit=", "--property=RootDirectory=", "--setenv=DOT_PORT="):
            self.assertNotEqual(next(x for x in first if x.startswith(prefix)),
                                next(x for x in second if x.startswith(prefix)))
        self.assertIn("--property=Restart=no", second)
        self.assertIn("--property=NoNewPrivileges=yes", second)
        self.assertIn("--property=PrivatePIDs=yes", second)
        self.assertIn("--property=PrivateIPC=yes", second)

    def test_explicit_reasoning_budget_reaches_wire_without_changing_other_providers(self):
        instance = self.root / "instances/kilo"
        path = instance / "config/llm-policy.json"
        policy = json.loads(path.read_text())
        policy["providers"][0]["limits"]["max_output_tokens"] = 4096
        path.write_text(json.dumps(policy))
        self.assertIn("--setenv=LLM_MAX_TOKENS=4096", self.command("kilo"))
        requesty = self.create_instance("requesty", "https://router.requesty.ai/v1")
        requesty_path = requesty / "config/llm-policy.json"
        requesty_policy = json.loads(requesty_path.read_text())
        requesty_policy["providers"][0]["limits"]["max_output_tokens"] = 4096
        requesty_path.write_text(json.dumps(requesty_policy))
        self.assertIn("--setenv=LLM_MAX_TOKENS=4096", self.command("requesty"))
        policy["providers"][0]["limits"]["max_output_tokens"] = 4097
        path.write_text(json.dumps(policy))
        with self.assertRaisesRegex(ValueError, "invalid_output_limit"):
            self.command("kilo")
        other = self.create_instance("sea_lion", "https://api.sea-lion.ai/v1")
        path = other / "config/llm-policy.json"
        policy = json.loads(path.read_text())
        policy["providers"][0]["limits"]["max_output_tokens"] = 4096
        path.write_text(json.dumps(policy))
        with self.assertRaisesRegex(ValueError, "invalid_output_limit"):
            module.runtime_contract(other, "sea_lion")

    def test_disabled_missing_or_conflicting_activation_never_starts(self):
        instance = self.root / "instances/kilo"
        receipt_path = instance / "receipt.json"
        original = json.loads(receipt_path.read_text())
        for changed in ({"enabled": False}, {"inference_allowed": False},
                        {"model": "different:free"}, {"provider": "openrouter"}):
            receipt_path.write_text(json.dumps({**original, **changed}))
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.command("kilo")
        receipt_path.write_text(json.dumps(original))
        (instance / "config/llm-policy.json").write_text(json.dumps({"enabled": False, "providers": []}))
        with self.assertRaises(ValueError):
            self.command("kilo")

    def test_traversal_and_external_symlinks_rejected(self):
        for provider in ("../openrouter", "kilo/../../admin-vault", "unknown"):
            with self.assertRaises(ValueError):
                self.command(provider)
        data = self.root / "instances/kilo/data"
        (data / "escape").symlink_to(self.root / "instances/openrouter/data")
        with self.assertRaisesRegex(ValueError, "runtime_data_symlink_rejected"):
            self.command("kilo")

    def test_active_or_unknown_service_status_fails_closed(self):
        for result in (subprocess.CompletedProcess([], 0, "active\n", ""),
                       subprocess.CompletedProcess([], 0, "activating\n", ""),
                       subprocess.CompletedProcess([], 0, "reloading\n", ""),
                       subprocess.CompletedProcess([], 1, "", "unavailable")):
            with mock.patch.object(module.os, "geteuid", return_value=0), \
                 mock.patch.object(module.subprocess, "run", return_value=result), \
                 mock.patch.object(module, "_check_available_port") as probe, \
                 self.assertRaises(ValueError):
                module.build_command(self.root, "serve", "transport", "kilo")
            probe.assert_not_called()

    def test_tcp_preflight_accepts_time_wait_but_rejects_an_active_listener(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.settimeout(2)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            with self.assertRaises(OSError) as caught:
                module._check_available_port(port)
            self.assertEqual(caught.exception.errno, errno.EADDRINUSE)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
                client.settimeout(2)
                client.connect(("127.0.0.1", port))
                peer, _ = listener.accept()
                with peer:
                    peer.settimeout(2)
                    peer.shutdown(socket.SHUT_WR)
                    self.assertEqual(client.recv(1), b"")
                    client.shutdown(socket.SHUT_WR)
                    self.assertEqual(peer.recv(1), b"")
        # The server actively closed this connection. The old plain bind fails
        # on its real TIME_WAIT socket; the runtime-compatible probe succeeds.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as plain, \
             self.assertRaises(OSError) as caught:
            plain.bind(("127.0.0.1", port))
        self.assertEqual(caught.exception.errno, errno.EADDRINUSE)
        module._check_available_port(port)

    def test_busy_tcp_preflight_precedes_layout_or_ownership_changes(self):
        inactive = subprocess.CompletedProcess([], 3, "inactive\n", "")
        with mock.patch.object(module.os, "geteuid", return_value=0), \
             mock.patch.object(module.subprocess, "run", return_value=inactive), \
             mock.patch.object(module.os, "chown") as ownership, \
             mock.patch.object(module, "_check_available_port", side_effect=OSError(errno.EADDRINUSE, "busy")) as probe, \
             self.assertRaises(OSError):
            module.build_command(self.root, "serve", "transport", "openrouter")
        probe.assert_called_once_with(7891)
        ownership.assert_not_called()
        self.assertFalse((self.root / "rootfs").exists())
        self.assertEqual(self.budget.read_bytes(), b"existing ledger history")

    def test_wrong_ledger_and_shared_dotenv_are_rejected(self):
        env = self.root / "instances/kilo/config/runtime.env"
        env.write_text("DOT_LLM_BUDGET_DB=/tmp/fresh.sqlite3\n")
        with self.assertRaisesRegex(ValueError, "shared_budget_path_mismatch"):
            self.command("kilo")
        env.write_text("DOT_LLM_BUDGET_DB=" + str(self.budget) + "\n")
        (self.root / "upstream/.env").write_text("SYNTHETIC_UNEXPECTED_SETTING=1")
        with self.assertRaisesRegex(ValueError, "shared_dotenv_rejected"):
            self.command("kilo")


if __name__ == "__main__":
    unittest.main()
