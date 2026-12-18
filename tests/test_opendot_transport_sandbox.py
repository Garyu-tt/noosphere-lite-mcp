"""Check transport mount isolation and restart probes without external services."""
import errno
import importlib.util
import json
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PATH = Path(__file__).resolve().parents[1] / "integrations/opendot/sandbox_transport.py"
SPEC = importlib.util.spec_from_file_location("transport_sandbox_under_test", PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class TransportSandboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o700)
        for name in ("shared-transport/config", "shared-transport/data", "scripts",
                     ".venv-pilot", "instances/openrouter/config"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        (self.root / "scripts/shared_slack_transport.py").write_text("# public transport")
        self.config = self.root / "shared-transport/config/transport.json"
        self.config.write_text(json.dumps({"listen_port": 19099, "instances": [
            {"instance_id": "openrouter", "enabled": True}]}))
        self.native = self.root / "instances/openrouter/config/slack-policy.json"
        self.native.write_text(json.dumps({"transport": {
            "namespace": "shared_slack_transport", "instance_id": "openrouter",
            "outbound_url": "http://127.0.0.1:19099/transport/slack/v1/outbound"}}))

    def command(self, action="serve", runtime_seconds=None, managed_lifecycle=False):
        inactive = subprocess.CompletedProcess([], 3, "inactive\n", "")
        with mock.patch.object(module.os, "geteuid", return_value=0), \
             mock.patch.object(module.os, "chown"), \
             mock.patch.object(module.subprocess, "run", return_value=inactive), \
             mock.patch.object(module.socket, "socket"):
            return module.build_command(self.root, action, runtime_seconds=runtime_seconds,
                                        managed_lifecycle=managed_lifecycle)

    def test_supervised_transport_preserves_secret_mount_boundary(self):
        original = self.command()
        managed = self.command(managed_lifecycle=True)
        self.assertEqual(managed, ["--property=RuntimeMaxSec=infinity"
                                  if x == "--property=RuntimeMaxSec=1800" else x for x in original])
        mounts = " ".join(x for x in managed if "Bind" in x)
        for forbidden in ("instances", "admin-vault", "budget", "upstream"):
            self.assertNotIn(forbidden, mounts)
        self.assertIn("--property=Restart=no", managed)

    def test_namespace_init_shutdown_has_one_bounded_control_group_kill_contract(self):
        expected = {"TimeoutStopSec": "15", "KillMode": "control-group", "SendSIGKILL": "yes"}
        for action, managed in (("serve", False), ("serve", True), ("check", False)):
            with self.subTest(action=action, managed=managed):
                command = self.command(action, managed_lifecycle=managed)
                pairs = [arg.removeprefix("--property=").split("=", 1)
                         for arg in command if arg.startswith("--property=")]
                self.assertEqual(len(pairs), len({key for key, _ in pairs}))
                properties = dict(pairs)
                self.assertEqual({key: properties[key] for key in expected}, expected)
                self.assertEqual(properties["PrivatePIDs"], "yes")
                self.assertEqual(properties["NoNewPrivileges"], "yes")
                self.assertEqual(properties["Restart"], "no")

    def test_supervision_is_strict_serve_only_opt_in(self):
        for action, seconds, managed in (("check", None, True), ("serve", 1, True),
                                         ("serve", None, 1)):
            with self.subTest(action=action, seconds=seconds, managed=managed), \
                 mock.patch.object(module.os, "geteuid") as identity, \
                 mock.patch.object(module.subprocess, "run") as service, \
                 self.assertRaises(ValueError):
                module.build_command(self.root, action, runtime_seconds=seconds,
                                     managed_lifecycle=managed)
            identity.assert_not_called()
            service.assert_not_called()

    def test_explicit_serve_lifetime_changes_only_runtime_limit(self):
        before = {path: path.read_bytes() for path in (self.config, self.native)}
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
                module.build_command(self.root, "serve", runtime_seconds=seconds)
            identity.assert_not_called()
            service.assert_not_called()
            self.assertFalse((self.root / "rootfs-slack-transport").exists())

    def test_check_keeps_short_limit_and_rejects_runtime_override(self):
        self.assertIn("--property=RuntimeMaxSec=30", self.command("check"))
        with mock.patch.object(module.os, "geteuid") as identity, \
             mock.patch.object(module.subprocess, "run") as service, \
             self.assertRaisesRegex(ValueError, "runtime_seconds_serve_only"):
            module.build_command(self.root, "check", runtime_seconds=86400)
        identity.assert_not_called()
        service.assert_not_called()

    def test_cli_passes_explicit_lifetime_to_existing_serve_only(self):
        argv = [str(PATH), "--staging-root", str(self.root), "serve", "--runtime-seconds", "86400"]
        result = subprocess.CompletedProcess([], 0)
        with mock.patch("sys.argv", argv), \
             mock.patch.object(module, "build_command", return_value=["synthetic-systemd"]) as build, \
             mock.patch.object(module.subprocess, "run", return_value=result) as run:
            self.assertEqual(module.main(), 0)
        build.assert_called_once_with(self.root, "serve", runtime_seconds=86400,
                                      managed_lifecycle=False)
        run.assert_called_once_with(["synthetic-systemd"], check=False)

    def test_only_transport_files_are_mounted_and_namespace_is_mandatory(self):
        command = self.command()
        mounts = " ".join(x for x in command if "Bind" in x)
        self.assertIn("shared-transport/config:/config", mounts)
        self.assertIn("shared-transport/data:/data", mounts)
        for forbidden in ("instances", "admin-vault", "budget", "upstream", "vault.enc"):
            self.assertNotIn(forbidden, mounts)
        self.assertIn("--property=PrivatePIDs=yes", command)
        self.assertIn("--property=PrivateIPC=yes", command)
        self.assertIn("--property=Restart=no", command)
        self.assertIn("--property=ReadWritePaths=/data /tmp /run", command)
        self.assertIn("os.getpid()==1 and os.geteuid()!=0", command[-1])
        self.assertIn("--wait", self.command("check"))

    def test_a_direct_native_socket_owner_prevents_relay_start(self):
        self.native.write_text(json.dumps({"enabled": True}))
        with self.assertRaisesRegex(ValueError, "native_shared_transport_required"):
            self.command()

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
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as plain, \
             self.assertRaises(OSError) as caught:
            plain.bind(("127.0.0.1", port))
        self.assertEqual(caught.exception.errno, errno.EADDRINUSE)
        module._check_available_port(port)

    def test_active_or_unknown_service_prevents_even_the_tcp_probe(self):
        for result in (subprocess.CompletedProcess([], 0, "active\n", ""),
                       subprocess.CompletedProcess([], 0, "activating\n", ""),
                       subprocess.CompletedProcess([], 0, "reloading\n", ""),
                       subprocess.CompletedProcess([], 1, "", "unavailable")):
            with mock.patch.object(module.os, "geteuid", return_value=0), \
                 mock.patch.object(module.subprocess, "run", return_value=result), \
                 mock.patch.object(module, "_check_available_port") as probe, \
                 self.assertRaisesRegex(ValueError, "transport_active_or_unknown"):
                module.build_command(self.root, "serve")
            probe.assert_not_called()
        self.assertFalse((self.root / "rootfs-slack-transport").exists())

    def test_busy_tcp_preflight_precedes_layout_or_ownership_changes(self):
        inactive = subprocess.CompletedProcess([], 3, "inactive\n", "")
        with mock.patch.object(module.os, "geteuid", return_value=0), \
             mock.patch.object(module.subprocess, "run", return_value=inactive), \
             mock.patch.object(module.os, "chown") as ownership, \
             mock.patch.object(module, "_check_available_port", side_effect=OSError(errno.EADDRINUSE, "busy")) as probe, \
             self.assertRaises(OSError):
            module.build_command(self.root, "serve")
        probe.assert_called_once_with(19099)
        ownership.assert_not_called()
        self.assertFalse((self.root / "rootfs-slack-transport").exists())

    def test_link_to_provider_data_or_secret_cannot_enter_transport_mount(self):
        target = self.root / "shared-transport/config/native-data"
        target.symlink_to(self.root / "instances/openrouter")
        with self.assertRaisesRegex(ValueError, "unsafe_private_transport_file"):
            self.command()


if __name__ == "__main__":
    unittest.main()
