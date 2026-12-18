"""Check real transport mount isolation and Socket Mode ownership without I/O."""
import importlib.util
import json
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

    def command(self, action="serve", runtime_seconds=None):
        inactive = subprocess.CompletedProcess([], 3, "inactive\n", "")
        with mock.patch.object(module.os, "geteuid", return_value=0), \
             mock.patch.object(module.os, "chown"), \
             mock.patch.object(module.subprocess, "run", return_value=inactive), \
             mock.patch.object(module.socket, "socket"):
            return module.build_command(self.root, action, runtime_seconds=runtime_seconds)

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
        build.assert_called_once_with(self.root, "serve", runtime_seconds=86400)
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

    def test_link_to_provider_data_or_secret_cannot_enter_transport_mount(self):
        target = self.root / "shared-transport/config/native-data"
        target.symlink_to(self.root / "instances/openrouter")
        with self.assertRaisesRegex(ValueError, "unsafe_private_transport_file"):
            self.command()


if __name__ == "__main__":
    unittest.main()
