"""Offline activation transactions using real OpenDot profiles, DB and vault.

Every key, policy and memory is synthetic. The native worker is audited against
network, subprocess and shared-ledger access; no service or model is started.
Only the operator UID check and systemd observation are mocked in the parent so
the same native tests can run in an unprivileged development checkout.
"""
from __future__ import annotations

import copy
import fcntl
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet

SCRIPT = Path(os.environ.get("OPENDOT_ACTIVATION_SCRIPT", Path(__file__).resolve().parents[1]
                             / "integrations/opendot/activate_instance.py"))
PREPARER = Path(os.environ.get("OPENDOT_INSTANCES_SCRIPT", SCRIPT.with_name("prepare_instances.py")))
SOURCE = Path(os.environ.get("OPENDOT_TEST_SOURCE", SCRIPT.parents[3] / "OpenDot"))
SPEC = importlib.util.spec_from_file_location("opendot_activation_test_target", SCRIPT)
activation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(activation)
PROVIDER = "kilo"
SECRET = "SYNTHETIC_KILO_ACTIVATION_SECRET_123456789"
ENDPOINTS = {"kilo": "https://ai-gateway.kilo.ai/api/v1",
             "openrouter": "https://openrouter.ai/api/v1"}


def document(provider=PROVIDER):
    now = time.time()
    stamp = lambda value: datetime.fromtimestamp(value, UTC).isoformat()
    return {
        "schema_version": 1, "enabled": True, "allow_tools": False,
        "allowed_kinds": ["test", "chat"], "slack_team_id": "TTESTLAB",
        "providers": [{
            "provider": provider, "base_url": ENDPOINTS[provider],
            "model": "synthetic-vendor/synthetic-model:free",
            "credential_vault": "LLM_" + provider.upper(),
            "zero_cost": {
                "mode": "zero_price_variant", "verified": True,
                "verified_at": stamp(now - 1), "expires_at": stamp(now + 3600),
                "source": ENDPOINTS[provider] + "/models",
                "input_price": 0, "output_price": 0, "request_price": 0,
                "output_cap_includes_reasoning": True,
            },
            "limits": {"rpm": 1, "rpd": 2, "daily_tokens": 8192, "concurrency": 1,
                       "max_input_tokens": 1024, "max_output_tokens": 64},
        }],
        "global": {"rpm": 2, "rpd": 4, "daily_tokens": 16384, "concurrency": 2},
        "thread": {"max_calls": 3, "max_tokens": 4096, "max_seconds": 300},
    }


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    path.chmod(0o600)


def snapshot(path):
    return {str(p.relative_to(path)): (p.stat().st_mode & 0o777, p.stat().st_ino, p.read_bytes())
            for p in path.rglob("*") if p.is_file()}


def native_state(data):
    with closing(sqlite3.connect(f"file:{data / 'dot.db'}?mode=ro&immutable=1", uri=True)) as conn:
        return {
            "agents": conn.execute("SELECT * FROM agents ORDER BY id").fetchall(),
            "threads": conn.execute("SELECT * FROM threads ORDER BY id").fetchall(),
            "kv": {k: json.loads(v) for k, v in conn.execute("SELECT k,v FROM kv")},
            "messages": conn.execute("SELECT count(*) FROM messages").fetchone()[0],
            "usage": conn.execute("SELECT count(*) FROM usage").fetchone()[0],
            "automations": conn.execute("SELECT count(*) FROM automations").fetchone()[0],
        }


OFFLINE_WORKER = r'''
import os, platform, runpy, socket, struct, sys
socket.has_ipv6 = False
# croniter otherwise probes the local interpreter with an import-only `file`
# subprocess. Supply the actual pointer width without starting a subprocess;
# every networking and subprocess event remains denied below.
platform.architecture = lambda *args, **kwargs: (str(struct.calcsize("P") * 8) + "bit", "")
script, *arguments = sys.argv[1:]
budget = os.path.abspath(arguments[-1])
blocked = []
def audit(event, args):
    if event.startswith("socket.") and event != "socket.__new__" or event in {
        "subprocess.Popen", "os.posix_spawn", "os.system"}:
        blocked.append(event)
        raise RuntimeError("network_or_service_start_forbidden_in_test")
    if event in {"open", "sqlite3.connect"} and args and isinstance(args[0], (str, bytes)):
        candidate = os.fsdecode(args[0]).split("?", 1)[0].removeprefix("file:")
        if os.path.abspath(candidate) == budget:
            blocked.append("shared_ledger_open")
            raise RuntimeError("shared_ledger_access_forbidden_in_activation_test")
sys.addaudithook(audit)
sys.argv = [script, *arguments]
try:
    runpy.run_path(script, run_name="__main__")
except SystemExit as error:
    status = error.code or 0
else:
    status = 0
assert not blocked, ("activation_attempted_network_service_or_ledger_access", blocked)
assert "opendot.server" not in sys.modules
profiles = sys.modules.get("opendot.ext.profiles")
assert profiles is None or profiles._cache == {}
runtime = sys.modules.get("opendot.runtime")
assert runtime is None or (runtime._tasks == set() and runtime._loops == {})
raise SystemExit(status)
'''


@unittest.skipUnless(sys.platform.startswith("linux") and (SOURCE / "opendot/gatekeeper.py").is_file(),
                     "Native activation tests require Linux and the real OpenDot checkout")
class NativeActivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_temp = tempfile.TemporaryDirectory(prefix="opendot-activation-fixture-")
        cls.addClassCleanup(cls.fixture_temp.cleanup)
        template = cls.template = Path(cls.fixture_temp.name)
        for path in (template / "upstream", template / "instances", template / "budget",
                     template / "operator-vault", template / "instances" / PROVIDER):
            path.mkdir(mode=0o700)
        shutil.copytree(SOURCE / "opendot", template / "upstream/opendot",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        vault = template / "operator-vault"
        key = Fernet.generate_key()
        (vault / "vault.key").write_bytes(key)
        (vault / "vault.enc").write_bytes(Fernet(key).encrypt(
            json.dumps({"LLM_KILO": SECRET}).encode()))
        for path in vault.iterdir():
            path.chmod(0o600)
        with sqlite3.connect(template / "budget/budget.sqlite3") as connection:
            connection.execute("CREATE TABLE fixture_counter (spent INTEGER, reserved INTEGER)")
            connection.execute("INSERT INTO fixture_counter VALUES (123,456)")
        (template / "budget/budget.sqlite3").chmod(0o600)
        catalog_text = PREPARER.with_name("provider_catalog.json").read_text()
        row = next(p for p in json.loads(catalog_text)["providers"] if p["slug"] == PROVIDER)
        payload = {
            "source": str(template / "upstream"), "vault": str(vault),
            "stage": str(template / "instances" / PROVIDER),
            "final": str(template / "instances" / PROVIDER), "budget_dir": str(template / "budget"),
            "provider": row, "catalog_sha256": "0" * 64,
        }
        result = subprocess.run(
            [sys.executable, "-I", "-c",
             "import runpy,sys; runpy.run_path(sys.argv[1])['_worker_main']()", str(PREPARER)],
            input=json.dumps(payload), text=True, capture_output=True, timeout=60, check=False,
            env={"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"})
        if result.returncode != 0 or json.loads(result.stdout).get("ok") is not True:
            raise AssertionError("synthetic_native_fixture_preparation_failed")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="opendot-activation-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ("upstream", "instances", "budget"):
            shutil.copytree(self.template / name, self.root / name)
        self.instance = self.root / "instances" / PROVIDER
        self.data = self.instance / "data"
        self.config = self.instance / "config"
        self.budget = self.root / "budget/budget.sqlite3"
        self.policy_file = self.root / "reviewed-policy.json"
        self.policy = document()
        write_json(self.policy_file, self.policy)
        self.write_runtime_env(self.budget)
        other = self.root / "instances/openrouter"
        other.mkdir(mode=0o700)
        (other / "owner-data").write_bytes(b"synthetic existing OpenRouter must remain intact")
        (other / "owner-data").chmod(0o600)
        self.other_before = snapshot(other)
        self.budget_before = snapshot(self.root / "budget")
        self.environments = []
        self.worker_results = []

    def write_runtime_env(self, budget):
        env = {"DOT_DATA_DIR": str(self.data),
               "DOT_LLM_POLICY_FILE": str(self.config / "llm-policy.json"),
               "DOT_LLM_BUDGET_DB": str(budget)}
        path = self.config / "runtime.env"
        path.write_text("".join(f"{key}={json.dumps(value)}\n" for key, value in env.items()))
        path.chmod(0o600)

    def run_activation(self):
        real_run = subprocess.run

        def offline_worker(command, **kwargs):
            self.assertEqual(command[:4], [sys.executable, "-I", str(SCRIPT.absolute()), "--worker"])
            self.assertEqual(command[4], str(self.root / "upstream"))
            self.assertEqual(command[-2:], [PROVIDER, str(self.budget)])
            stage = Path(command[5])
            self.assertEqual(stage.parent, self.instance.parent)
            self.assertTrue(stage.name.startswith(".activation-"))
            self.assertEqual(kwargs["env"]["DOT_DATA_DIR"], str(stage / "data"))
            self.assertEqual(kwargs["cwd"], stage)
            self.assertFalse(any(key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}
                                 or key.endswith("_API_KEY") or key.startswith("SLACK_")
                                 for key in kwargs["env"]))
            self.environments.append(kwargs["env"])
            result = real_run([sys.executable, "-I", "-c", OFFLINE_WORKER, *command[2:]], **kwargs)
            self.worker_results.append(result)
            return result

        with mock.patch.object(activation.os, "geteuid", return_value=0), \
                mock.patch.object(activation.HELPERS, "_assert_stopped"), \
                mock.patch.object(activation.subprocess, "run", side_effect=offline_worker), \
                mock.patch.dict(os.environ, {"HTTPS_PROXY": "https://inherited.invalid:9999",
                                            "LLM_API_KEY": "SYNTHETIC_INHERITED_NEVER_USE",
                                            "SLACK_BOT_TOKEN": "SYNTHETIC_INHERITED_SLACK"}):
            return activation.activate(self.root, PROVIDER, self.policy_file)

    def assert_shared_state_untouched(self):
        self.assertEqual(snapshot(self.root / "budget"), self.budget_before)
        self.assertEqual(snapshot(self.root / "instances/openrouter"), self.other_before)
        self.assertFalse(list(self.instance.parent.glob(".activation-*")))

    def test_native_profile_updates_without_replacing_identity_memory_vault_or_ledger(self):
        before = native_state(self.data)
        receipt_before = json.loads((self.instance / "receipt.json").read_text())
        memory_before = {str(p.relative_to(self.data)): p.read_bytes()
                         for p in (self.data / "agents").rglob("*") if p.is_file()}
        vault_before = {name: (self.data / name).read_bytes() for name in ("vault.enc", "vault.key")}
        result = self.run_activation()
        self.assertEqual(result, {"ok": True, "provider": PROVIDER, "profile_name": "kilo-free-lab",
            "model": self.policy["providers"][0]["model"], "base_url": ENDPOINTS[PROVIDER],
            "inference_allowed": True, "generation_requests": 0, "committed": True,
            "durability_confirmed": True, "old_instance_removed": True})
        after = native_state(self.data)
        self.assertEqual(after["agents"], before["agents"])
        self.assertEqual(after["threads"], before["threads"])
        self.assertEqual((after["messages"], after["usage"], after["automations"]), (0, 0, 0))
        self.assertEqual({name: (self.data / name).read_bytes() for name in vault_before}, vault_before)
        self.assertEqual(json.loads(Fernet(vault_before["vault.key"]).decrypt(vault_before["vault.enc"])),
                         {"LLM_KILO": SECRET})
        for name, value in memory_before.items():
            self.assertEqual((self.data / name).read_bytes(), value)
        aid = receipt_before["agent_id"]
        self.assertEqual(after["kv"]["profile:" + aid], "kilo-free-lab")
        active = next(p for p in after["kv"]["llm_profiles"] if p["name"] == "kilo-free-lab")
        self.assertEqual(active["api_key"], "{{vault:LLM_KILO}}")
        self.assertEqual((active["base_url"], active["model"]),
                         (ENDPOINTS[PROVIDER], self.policy["providers"][0]["model"]))
        self.assertFalse(after["kv"]["heartbeat:" + aid])
        self.assertEqual(set(after["kv"]["policy:" + aid].values()), {"deny"})
        self.assertTrue(after["kv"]["noosphere_lab"]["inference_allowed"])
        receipt = json.loads((self.instance / "receipt.json").read_text())
        self.assertEqual(receipt["agent_id"], aid)
        self.assertEqual(receipt["thread_id"], receipt_before["thread_id"])
        self.assertFalse(receipt["slack_ready"])
        self.assertEqual(json.loads((self.config / "llm-policy.json").read_text()), self.policy)
        env = dict(line.split("=", 1) for line in (self.config / "runtime.env").read_text().splitlines())
        self.assertEqual(json.loads(env["DOT_LLM_BUDGET_DB"]), str(self.budget))
        self.assertEqual(len(self.environments), 1)
        for completed in self.worker_results:
            self.assertNotIn(SECRET.encode(), completed.stdout + completed.stderr)
        self.assert_shared_state_untouched()

    def test_mismatched_provider_multiple_routes_and_paid_evidence_preserve_original(self):
        wrong_provider = document("openrouter")
        multiple = document()
        multiple["providers"].extend(copy.deepcopy(wrong_provider["providers"]))
        paid = document()
        paid["providers"][0]["zero_cost"]["input_price"] = 0.1
        before = snapshot(self.instance)
        for policy in (wrong_provider, multiple, paid):
            with self.subTest(case=(policy["providers"][0]["provider"], len(policy["providers"]),
                                    policy["providers"][0]["zero_cost"]["input_price"])):
                write_json(self.policy_file, policy)
                with self.assertRaisesRegex(ValueError, "native_activation_failed"):
                    self.run_activation()
                self.assertEqual(snapshot(self.instance), before)
                self.assert_shared_state_untouched()

    def test_failed_exchange_keeps_entire_original_after_successful_native_staging(self):
        before = snapshot(self.instance)
        staged_receipts = []

        def failed_exchange(original, stage):
            self.assertEqual(original, self.instance)
            staged_receipts.append(json.loads((stage / "receipt.json").read_text()))
            raise OSError("synthetic_exchange_failure")

        with mock.patch.object(activation.HELPERS, "_exchange", side_effect=failed_exchange), \
                self.assertRaisesRegex(OSError, "synthetic_exchange_failure"):
            self.run_activation()
        self.assertEqual(len(staged_receipts), 1)
        self.assertTrue(staged_receipts[0]["inference_allowed"])
        self.assertEqual(snapshot(self.instance), before)
        self.assert_shared_state_untouched()

    def test_postcommit_cleanup_failure_reports_committed_instead_of_false_rollback(self):
        real_exchange = activation.HELPERS._exchange
        real_fsync, real_rmtree = os.fsync, shutil.rmtree
        committed = False

        def exchange(original, stage):
            nonlocal committed
            real_exchange(original, stage)
            committed = True

        def fsync(fd):
            if committed:
                raise OSError("synthetic_postcommit_fsync_failure")
            return real_fsync(fd)

        def rmtree(path, *args, **kwargs):
            if committed and Path(path).name.startswith(".activation-"):
                raise OSError("synthetic_postcommit_cleanup_failure")
            return real_rmtree(path, *args, **kwargs)

        with mock.patch.object(activation.HELPERS, "_exchange", side_effect=exchange), \
                mock.patch.object(activation.os, "fsync", side_effect=fsync), \
                mock.patch.object(activation.shutil, "rmtree", side_effect=rmtree):
            result = self.run_activation()
        self.assertTrue(result["ok"] and result["committed"])
        self.assertFalse(result["durability_confirmed"] or result["old_instance_removed"])
        self.assertTrue(json.loads((self.instance / "receipt.json").read_text())["inference_allowed"])
        remaining = list(self.instance.parent.glob(".activation-*"))
        self.assertEqual(len(remaining), 1)
        self.assertFalse(json.loads((remaining[0] / "receipt.json").read_text())["inference_allowed"])
        self.assertEqual(snapshot(self.root / "budget"), self.budget_before)
        self.assertEqual(snapshot(self.root / "instances/openrouter"), self.other_before)

    def test_foreign_provider_credential_is_rejected_without_changing_original(self):
        key = (self.data / "vault.key").read_bytes()
        (self.data / "vault.enc").write_bytes(Fernet(key).encrypt(json.dumps(
            {"LLM_KILO": SECRET, "LLM_OPENROUTER": "SYNTHETIC_FOREIGN_MUST_BLOCK"}).encode()))
        before = snapshot(self.instance)
        with self.assertRaisesRegex(ValueError, "native_activation_failed"):
            self.run_activation()
        self.assertEqual(snapshot(self.instance), before)
        self.assert_shared_state_untouched()

    def test_existing_budget_binding_cannot_be_silently_replaced(self):
        other_budget = self.root / "separate-existing-budget.sqlite3"
        other_budget.write_bytes(b"synthetic previously charged ledger")
        other_budget.chmod(0o600)
        self.write_runtime_env(other_budget)
        before = snapshot(self.instance)
        with self.assertRaises(ValueError):
            self.run_activation()
        self.assertEqual(snapshot(self.instance), before)
        self.assertEqual(other_budget.read_bytes(), b"synthetic previously charged ledger")
        self.assertEqual(self.environments, [])
        self.assert_shared_state_untouched()

    def test_parent_flock_blocks_concurrent_activation_before_native_worker(self):
        before = snapshot(self.instance)
        fd = os.open(self.instance.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.run_activation()
        finally:
            os.close(fd)
        self.assertEqual(self.environments, [])
        self.assertEqual(snapshot(self.instance), before)
        self.assert_shared_state_untouched()

    def test_shared_dotenv_is_rejected_without_importing_native_code(self):
        (self.root / "upstream/.env").write_text("LLM_API_KEY=SYNTHETIC_SHARED_MUST_BLOCK\n")
        before = snapshot(self.instance)
        with self.assertRaisesRegex(ValueError, "shared_dotenv_rejected"):
            self.run_activation()
        self.assertEqual(self.environments, [])
        self.assertEqual(snapshot(self.instance), before)
        self.assert_shared_state_untouched()


if __name__ == "__main__":
    unittest.main()
