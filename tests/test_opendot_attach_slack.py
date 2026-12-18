"""Synthetic, offline owner-attachment tests using OpenDot's real native vault.

auth.test is mocked at the Slack SDK boundary. Subprocess socket connections are
forbidden; no real Slack credentials or provider requests are used.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet

SCRIPT = Path(os.environ.get("OPENDOT_ATTACH_SCRIPT", str(
    Path(__file__).resolve().parents[1] / "integrations/opendot/attach_slack.py")))
SPEC = importlib.util.spec_from_file_location("attach_slack_test_target", SCRIPT)
attach = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(attach)
NATIVE_SOURCE = Path(os.environ.get("OPENDOT_TEST_SOURCE", str(SCRIPT.parents[3] / "OpenDot")))
TEAM, CHANNEL, OWNER, BOT, BOT_USER = "TTESTLAB", "CTESTLAB", "UOWNER123", "BTESTBOT", "UTESTBOT"
TOKENS = {"schema_version": 1, "bot_token": "xoxb-offline-synthetic-bot-secret-12345",
          "app_token": "xapp-offline-synthetic-app-secret-67890"}


def identity_response(team=TEAM):
    return {"ok": True, "team_id": team, "bot_id": BOT, "user_id": BOT_USER}


def write_json(path, value):
    path.write_text(json.dumps(value))
    path.chmod(0o600)


class BoundaryTests(unittest.TestCase):
    def test_exact_input_schema_and_required_identifier_validation(self):
        self.assertEqual(attach.parse_input(json.dumps(TOKENS).encode()), TOKENS)
        bad = [b'{"schema_version":1,"schema_version":1}', b"{}", b"\xff",
               b"x" * (attach.MAX_INPUT_BYTES + 1), json.dumps({**TOKENS, "extra": "no"}).encode(),
               json.dumps({**TOKENS, "schema_version": True}).encode(),
               json.dumps({**TOKENS, "bot_token": "xoxp-not-a-bot-token"}).encode(),
               json.dumps({**TOKENS, "app_token": "xapp-white space"}).encode()]
        for raw in bad:
            with self.subTest(case=bad.index(raw)), self.assertRaises(attach.AttachFailure):
                attach.parse_input(raw)
        for values in (("not-team", CHANNEL, OWNER), (TEAM, "..", OWNER), (TEAM, CHANNEL, BOT)):
            with self.assertRaises(attach.AttachFailure):
                attach.identifiers(*values)

    def test_sdk_auth_test_checks_workspace_and_never_uses_message_methods(self):
        expected = attach.identifiers(TEAM, CHANNEL, OWNER)
        with mock.patch("slack_sdk.WebClient") as sdk:
            client = sdk.return_value
            client.auth_test.return_value = identity_response()
            self.assertEqual(attach.verify_bot_identity(TOKENS["bot_token"], expected), (BOT, BOT_USER))
            self.assertEqual(client.method_calls, [mock.call.auth_test()])
            self.assertEqual(sdk.call_args.kwargs["base_url"], "https://slack.com/api/")
            self.assertEqual(sdk.call_args.kwargs["retry_handlers"], [])
            client.auth_test.return_value = identity_response("TWRONGTEAM")
            with self.assertRaisesRegex(attach.AttachFailure, "slack_workspace_mismatch"):
                attach.verify_bot_identity(TOKENS["bot_token"], expected)

    def test_explicit_app_identity_is_stored_but_peer_mode_stays_off(self):
        expected = attach.identifiers(TEAM, CHANNEL, OWNER, "ALABAPP")
        policy = attach.slack_policy(expected, BOT, BOT_USER)
        self.assertEqual(policy["self_app_id"], "ALABAPP")
        self.assertFalse(policy["allow_peer_messages"])
        self.assertEqual(policy["trusted_peers"], [])
        with self.assertRaises(attach.AttachFailure):
            attach.identifiers(TEAM, CHANNEL, OWNER, "BWRONGTYPE")

    def test_stopped_check_fails_closed_for_live_unit_or_unknown_systemd_state(self):
        for result in (subprocess.CompletedProcess([], 0, "noosphere-opendot-lab-r01.service active", ""),
                       subprocess.CompletedProcess([], 1, "", "synthetic private detail")):
            with mock.patch.object(attach.subprocess, "run", return_value=result):
                with self.assertRaises(attach.AttachFailure):
                    attach._assert_stopped()

    def test_cli_receipt_never_echoes_third_party_or_argument_secrets(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        argv = ["--opendot-source", "src", "--instance-dir", "instance", "--input", "input",
                "--team-id", TEAM, "--channel-id", CHANNEL, "--owner-user-id", OWNER]
        with mock.patch.object(attach, "attach_file", side_effect=RuntimeError(TOKENS["bot_token"])), \
                mock.patch("sys.stdout", stdout), mock.patch("sys.stderr", stderr):
            self.assertEqual(attach.main(argv), 1)
            self.assertEqual(attach.main(["--unknown", TOKENS["app_token"]]), 1)
        captured = stdout.getvalue() + stderr.getvalue()
        self.assertNotIn(TOKENS["bot_token"], captured)
        self.assertNotIn(TOKENS["app_token"], captured)


@unittest.skipUnless(os.geteuid() == 0 and (NATIVE_SOURCE / "opendot/gatekeeper.py").is_file(),
                     "Native operator tests require root and the real sibling OpenDot checkout")
class NativeAttachTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="noosphere-slack-attach-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.instances = self.root / "instances"
        self.instance = self.instances / "openrouter"
        self.data = self.instance / "data"
        self.config = self.instance / "config"
        self.inbox = self.root / "private-input"
        for path in (self.instances, self.instance, self.data, self.config, self.inbox):
            path.mkdir(mode=0o700)
        self.input = self.inbox / "slack.json"
        write_json(self.input, TOKENS)
        write_json(self.instance / "receipt.json", {"agents": 1, "provider": "openrouter"})
        write_json(self.config / "llm-policy.json", {"slack_team_id": TEAM})
        self.budget = self.root / "existing-budget.sqlite3"
        self.budget.write_bytes(b"synthetic existing budget must not be reset")
        setup = """
import os, sys
os.umask(0o077)
sys.path.insert(0, sys.argv[1])
from opendot import gatekeeper
from opendot.db import db
gatekeeper.vault_set('LLM_OPENROUTER', 'SYNTHETIC_PRESERVED_PROVIDER_SECRET')
db.insert('agents', id='ag_fixture', name='Pilot')
db.kv_set('noosphere_lab', {'version': 1, 'provider': 'openrouter', 'slack_ready': False})
db.conn.close()
"""
        result = subprocess.run([sys.executable, "-I", "-c", setup, str(NATIVE_SOURCE)],
            env={"PATH": os.defpath, "LANG": "C.UTF-8", "DOT_DATA_DIR": str(self.data),
                 "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring"},
            capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, "native synthetic fixture bootstrap failed")
        self.worker_auth = identity_response()
        self.fail_native_config = False
        self.replace_input_after_worker = False
        self.staged_failure_labels = set()

    def snapshot(self):
        return {str(p.relative_to(self.instance)): p.read_bytes()
                for p in self.instance.rglob("*") if p.is_file()}

    def vault(self):
        return json.loads(Fernet((self.data / "vault.key").read_bytes()).decrypt(
            (self.data / "vault.enc").read_bytes()))

    def run_attach(self):
        real_run = subprocess.run
        response = dict(self.worker_auth)
        fault = self.fail_native_config
        environments = []

        def offline_worker(command, **kwargs):
            self.assertEqual(command[3], "--_worker")
            environments.append(kwargs["env"])
            harness = """
import importlib.util, json, os, sys
from unittest import mock
os.umask(0o077)
script, response, fault = sys.argv[1:4]
spec = importlib.util.spec_from_file_location('offline_slack_attach', script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
with mock.patch('slack_sdk.WebClient.auth_test', return_value=json.loads(response)), \\
     mock.patch('socket.socket.connect', side_effect=AssertionError('network forbidden')):
    if fault == 'yes':
        sys.path.insert(0, sys.argv[5])
        with mock.patch('opendot.db.DB.kv_set', side_effect=RuntimeError('synthetic staging failure')):
            raise SystemExit(module.main(sys.argv[4:]))
    raise SystemExit(module.main(sys.argv[4:]))
"""
            result = real_run([sys.executable, "-I", "-c", harness, str(SCRIPT), json.dumps(response),
                               "yes" if fault else "no", *command[3:]], **kwargs)
            if fault:
                staged_data = Path(command[5]) / "data"
                staged_vault = json.loads(Fernet((staged_data / "vault.key").read_bytes()).decrypt(
                    (staged_data / "vault.enc").read_bytes()))
                self.staged_failure_labels = set(staged_vault)
            if self.replace_input_after_worker:
                replacement = self.inbox / "replacement.json"
                write_json(replacement, {"synthetic": "new owner input"})
                replacement.replace(self.input)
            return result

        with mock.patch.object(attach, "_assert_stopped"), \
                mock.patch.object(attach.subprocess, "run", side_effect=offline_worker):
            result = attach.attach_file(opendot_source=NATIVE_SOURCE, instance_dir=self.instance,
                input_path=self.input, team_id=TEAM, channel_id=CHANNEL, owner_user_id=OWNER)
        self.assertEqual(len(environments), 1)
        self.assertNotIn("LLM_API_KEY", environments[0])
        self.assertNotIn("SLACK_BOT_TOKEN", environments[0])
        return result

    def test_native_vault_refs_atomic_policy_and_input_delete(self):
        key_before = (self.data / "vault.key").read_bytes()
        result = self.run_attach()
        self.assertTrue(result["bot_credentials_verified"] and result["native_configured"])
        self.assertFalse(result["app_token_verified"] or result["slack_e2e_verified"])
        self.assertTrue(result["input_deleted"] and result["old_instance_removed"])
        self.assertFalse(self.input.exists())
        self.assertEqual((self.data / "vault.key").read_bytes(), key_before)
        self.assertEqual(self.vault(), {"LLM_OPENROUTER": "SYNTHETIC_PRESERVED_PROVIDER_SECRET",
            "SLACK_BOT_TOKEN": TOKENS["bot_token"], "SLACK_APP_TOKEN": TOKENS["app_token"]})
        with sqlite3.connect(self.data / "dot.db") as db:
            stored = json.loads(db.execute("SELECT v FROM kv WHERE k='channel_config:slack'").fetchone()[0])
        self.assertEqual(stored, attach.NATIVE_REFS)
        policy = json.loads((self.config / "slack-policy.json").read_text())
        self.assertEqual(policy, attach.slack_policy(attach.identifiers(TEAM, CHANNEL, OWNER), BOT, BOT_USER))
        self.assertEqual(self.budget.read_bytes(), b"synthetic existing budget must not be reset")
        self.assertFalse(list(self.instances.glob(".slack-attach-*")))
        for value in (TOKENS["bot_token"], TOKENS["app_token"]):
            self.assertNotIn(value, json.dumps(result))
            for content in self.snapshot().values():
                self.assertNotIn(value.encode(), content)

    def test_wrong_team_preserves_original_instance_and_input(self):
        before = self.snapshot()
        self.worker_auth = identity_response("TWRONGTEAM")
        with self.assertRaisesRegex(attach.AttachFailure, "slack_workspace_mismatch"):
            self.run_attach()
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.input.exists())
        self.assertFalse(list(self.instances.glob(".slack-attach-*")))

    def test_other_provider_uses_only_its_own_native_credential(self):
        with sqlite3.connect(self.data / "dot.db") as db:
            db.execute("UPDATE kv SET v=? WHERE k='noosphere_lab'", (json.dumps(
                {"version": 1, "provider": "sea_lion", "slack_ready": False}),))
        write_json(self.instance / "receipt.json", {"agents": 1, "provider": "sea_lion"})
        cipher = Fernet((self.data / "vault.key").read_bytes())
        (self.data / "vault.enc").write_bytes(cipher.encrypt(json.dumps(
            {"LLM_SEA_LION": "SYNTHETIC_OWN_PROVIDER_SECRET"}).encode()))
        result = self.run_attach()
        self.assertTrue(result["llm_preserved"])
        self.assertEqual(set(self.vault()), {"LLM_SEA_LION", "SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"})

    def test_failure_after_native_vault_write_keeps_entire_original_instance(self):
        before = self.snapshot()
        self.fail_native_config = True
        with self.assertRaises(attach.AttachFailure):
            self.run_attach()
        self.assertEqual(self.staged_failure_labels, {"LLM_OPENROUTER", "SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"})
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.input.exists())

    def test_exchange_failure_keeps_original_configuration(self):
        before = self.snapshot()
        with mock.patch.object(attach, "_exchange", side_effect=attach.AttachFailure("synthetic_exchange_failure")):
            with self.assertRaises(attach.AttachFailure):
                self.run_attach()
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.input.exists())

    def test_unsafe_input_paths_permissions_and_instance_links_are_rejected(self):
        self.input.chmod(0o644)
        with self.assertRaises(Exception):
            self.run_attach()
        self.input.chmod(0o600)
        self.inbox.chmod(0o755)
        with self.assertRaises(Exception):
            self.run_attach()
        self.inbox.chmod(0o700)
        actual = self.input.with_name("actual.json")
        self.input.rename(actual)
        self.input.symlink_to(actual)
        with self.assertRaises(Exception):
            self.run_attach()
        self.input.unlink()
        actual.rename(self.input)
        (self.data / "unexpected-link").symlink_to(self.input)
        with self.assertRaises(Exception):
            self.run_attach()

    def test_existing_attachment_is_not_overwritten(self):
        self.run_attach()
        before = self.snapshot()
        write_json(self.input, TOKENS)
        with self.assertRaisesRegex(attach.AttachFailure, "slack_already_attached"):
            self.run_attach()
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.input.exists())

    def test_replaced_owner_input_is_never_deleted_after_success(self):
        self.replace_input_after_worker = True
        result = self.run_attach()
        self.assertTrue(result["native_configured"])
        self.assertFalse(result["input_deleted"])
        self.assertEqual(result["input_delete_status"], "retained_changed_input")
        self.assertEqual(json.loads(self.input.read_text()), {"synthetic": "new owner input"})

    def test_runtime_uid_and_root_owned_readable_config_are_preserved(self):
        try:
            os.chown(self.data, 65534, 65534)
        except OSError:
            self.skipTest("This mapped user namespace cannot represent runtime uid65534; run on operator host")
        for path in self.data.rglob("*"):
            os.chown(path, 65534, 65534)
        os.chown(self.config, 0, 65534)
        self.config.chmod(0o750)
        os.chown(self.config / "llm-policy.json", 0, 65534)
        (self.config / "llm-policy.json").chmod(0o640)
        self.run_attach()
        for path in [self.data, *self.data.rglob("*")]:
            self.assertEqual((path.stat().st_uid, path.stat().st_gid), (65534, 65534))
        policy_info = (self.config / "slack-policy.json").stat()
        self.assertEqual((policy_info.st_uid, policy_info.st_gid, policy_info.st_mode & 0o777),
                         (0, 65534, 0o640))


if __name__ == "__main__":
    unittest.main()
