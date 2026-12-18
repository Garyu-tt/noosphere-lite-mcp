"""Offline native preparation with synthetic credentials and no live services.

The bulk test builds 16 fresh native databases/vaults while preserving an opaque
existing OpenRouter instance. Workers use the actual OpenDot APIs and a network
and subprocess audit denylist. No test calls inference, Slack or the owner host.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet

SCRIPT = Path(os.environ.get("OPENDOT_INSTANCES_SCRIPT", Path(__file__).resolve().parents[1]
                             / "integrations/opendot/prepare_instances.py"))
SPEC = importlib.util.spec_from_file_location("opendot_instances_prepare", SCRIPT)
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)
SOURCE = Path(os.environ.get("OPENDOT_TEST_SOURCE", SCRIPT.parents[3] / "OpenDot"))
CATALOG = SCRIPT.with_name("provider_catalog.json")


def snapshot(path):
    return {str(p.relative_to(path)): (p.stat().st_mode & 0o777, p.stat().st_ino, p.read_bytes())
            for p in path.rglob("*") if p.is_file()}


def make_fixture(path, keys=None):
    vault, root, budget = path / "operator-vault", path / "instances", path / "shared-budget"
    vault.mkdir(mode=0o700)
    root.mkdir(mode=0o700)
    budget.mkdir(mode=0o700)
    if keys is None:
        keys = {"LLM_" + slug.upper(): "SYNTHETIC_" + slug.upper() + "_ONLY_123456789"
                for slug in prepare.PROVIDERS}
        keys.update(SLACK_BOT_TOKEN="SYNTHETIC_SLACK_NEVER_COPY_654321",
                    SLACK_APP_TOKEN="SYNTHETIC_APP_NEVER_COPY_654321",
                    OPERATOR_ONLY="SYNTHETIC_ADMIN_NEVER_COPY_654321")
    key = Fernet.generate_key()
    (vault / "vault.key").write_bytes(key)
    (vault / "vault.enc").write_bytes(Fernet(key).encrypt(json.dumps(keys).encode()))
    for entry in vault.iterdir():
        entry.chmod(0o600)
    with sqlite3.connect(budget / "budget.sqlite3") as connection:
        connection.execute("CREATE TABLE fixture_counter (spent INTEGER)")
        connection.execute("INSERT INTO fixture_counter VALUES (123)")
    (budget / "budget.sqlite3").chmod(0o600)
    return vault, root, budget, keys


NATIVE_RUNNER = r'''
import contextlib, io, json, os, runpy, socket, sys

socket.has_ipv6 = False
script, source = sys.argv[1:3]
worker_code = "import runpy,sys; runpy.run_path(sys.argv[1])['_worker_main']()"
events = []
def audit(event, args):
    if event in {"socket.connect", "socket.connect_ex", "socket.getaddrinfo", "socket.bind",
                 "socket.sendto", "socket.gethostbyname", "socket.gethostbyaddr", "os.system"}:
        events.append(event)
        raise RuntimeError("network_or_service_start_forbidden_in_test")
    if event in {"subprocess.Popen", "os.posix_spawn"}:
        allowed = (["git", "-C", source, "rev-parse", "HEAD"],
                   [sys.executable, "-c", worker_code, script])
        if args[1] not in allowed:
            events.append("unexpected_subprocess")
            raise RuntimeError("subprocess_forbidden_in_test")
        if args[1] == allowed[1]:
            assert os.fsdecode(args[0]) == sys.executable
            env = args[3] if event == "subprocess.Popen" else args[2]
            assert not any(k.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}
                           or k.endswith("_API_KEY") or k.startswith(("SLACK_", "DOT_"))
                           for k in env)
sys.addaudithook(audit)
sys.argv = [script, "--opendot-source", source,
            "--vault-dir", sys.argv[3], "--instances-dir", sys.argv[4],
            "--budget-dir", sys.argv[5], *sys.argv[6:]]
output = io.StringIO()
status = 0
with contextlib.redirect_stdout(output):
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as error:
        status = error.code or 0
assert not any(k.startswith("opendot.") for k in sys.modules)
print(json.dumps({"report": json.loads(output.getvalue()), "blocked_events": events}))
raise SystemExit(status)
'''


NATIVE_INSPECTOR = r'''
import json, os, socket, sys
from pathlib import Path
source, instance = Path(sys.argv[1]), Path(sys.argv[2])
for name in list(os.environ):
    if name.startswith(("LLM_", "DOT_", "OPENAI_", "OPENROUTER_", "LITELLM_", "SLACK_")):
        os.environ.pop(name)
for line in (instance / "config/runtime.env").read_text().splitlines():
    key, value = line.split("=", 1)
    os.environ[key] = json.loads(value)
socket.has_ipv6 = False
def audit(event, args):
    if event.startswith("socket.") and event != "socket.__new__" or event in {
        "subprocess.Popen", "os.system", "os.posix_spawn"}:
        raise RuntimeError("network_or_service_start_forbidden_in_test")
sys.addaudithook(audit)
sys.path.insert(0, str(source))
from opendot import runtime
from opendot.config import settings
from opendot.connectors import mcp_hub
from opendot.db import db
from opendot.ext.profiles import _cache
from opendot.gatekeeper import DEFAULT_POLICY
from opendot.llm_policy import PolicyBlocked, load_policy
from opendot.tools import TOOLS
agents = db.q("SELECT id FROM agents")
assert len(agents) == 1
aid = agents[0]["id"]
assert db.kv_get("heartbeat:" + aid) is False
policy = db.kv_get("policy:" + aid)
assert set(policy) >= set(DEFAULT_POLICY) | set(TOOLS)
assert set(policy.values()) == {"deny"}
assert runtime._tasks == set() and runtime._loops == {} and _cache == {}
assert mcp_hub.servers == {} and "opendot.server" not in sys.modules
assert settings.LLM_API_KEY == settings.LLM_BASE_URL == settings.LLM_MODEL == ""
assert settings.LLM_MAX_TOKENS == 256 and settings.MAX_STEPS == 3
runtime.ensure_default_agents()
runtime.ensure_default_agents()
assert len(db.q("SELECT id FROM agents")) == 1
try:
    load_policy()
except PolicyBlocked as error:
    assert error.code == "policy_disabled"
else:
    raise AssertionError("disabled_policy_did_not_block")
db.conn.close()
print(json.dumps({"native_guard_blocked": True, "runtime_started": False,
                  "default_initializer_added_agents": 0, "tools_all_denied": True,
                  "profile_clients_created": 0}))
'''


def run_native(vault, root, budget, selection, timeout=180):
    env = {key: value for key, value in os.environ.items()
           if key.lower() not in {"all_proxy", "http_proxy", "https_proxy", "no_proxy"}
           and not key.endswith("_API_KEY")
           and not key.startswith(("LLM_", "DOT_", "SLACK_", "LITELLM_"))}
    env.update(LLM_API_KEY="SYNTHETIC_INHERITED_NEVER_COPY_111111",
               GEMINI_API_KEY="SYNTHETIC_GEMINI_INHERITED_NEVER_COPY_222222",
               SLACK_BOT_TOKEN="SYNTHETIC_SLACK_INHERITED_NEVER_COPY_333333",
               HTTPS_PROXY="https://inherited-proxy.invalid:1234")
    result = subprocess.run([sys.executable, "-c", NATIVE_RUNNER, str(SCRIPT), str(SOURCE),
                             str(vault), str(root), str(budget), *selection],
                            capture_output=True, text=True, timeout=timeout, env=env, check=False)
    return result, json.loads(result.stdout)


class PreparationContractTests(unittest.TestCase):
    def test_exact_provider_registry_and_unique_native_identities(self):
        catalog, digest = prepare.load_catalog(CATALOG)
        self.assertEqual(len(catalog), 17)
        self.assertEqual(set(catalog), set(prepare.IDENTITIES))
        self.assertEqual(len({identity[0] for identity in prepare.IDENTITIES.values()}), 17)
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        for slug in ("kiwi", "agnes"):
            self.assertTrue(catalog[slug]["identity_confirmed"])
            self.assertTrue(catalog[slug]["base_url"].startswith("https://"))
            self.assertFalse(catalog[slug]["enabled"])
            self.assertFalse(catalog[slug]["free_policy"]["verified"])

    def test_invalid_provider_is_rejected_before_io(self):
        with tempfile.TemporaryDirectory() as temporary:
            unused = Path(temporary) / "must-not-exist"
            for values in ((), ("unknown",), ("gemini", "gemini")):
                with self.subTest(values=values), self.assertRaisesRegex(
                        prepare.PreparationBlocked, "invalid_provider_selection"):
                    prepare.prepare_instances(unused, unused, unused, unused, unused, values)
            self.assertFalse(unused.exists())

    def test_publish_never_replaces_existing_file_directory_or_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            for kind in ("file", "directory", "symlink"):
                with self.subTest(kind=kind):
                    stage, final = parent / (kind + "-stage"), parent / kind
                    stage.mkdir()
                    (stage / "new").write_text("new synthetic state")
                    if kind == "file":
                        final.write_text("existing synthetic state")
                    elif kind == "directory":
                        final.mkdir()
                    else:
                        final.symlink_to(parent / "missing-target")
                    before = final.lstat()
                    with self.assertRaisesRegex(prepare.PreparationBlocked, "instance_already_exists"):
                        prepare._publish_no_replace(stage, final)
                    self.assertEqual(final.lstat().st_ino, before.st_ino)
                    self.assertTrue(stage.is_dir())

    def test_atomic_publish_moves_complete_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            stage, final = Path(temporary) / "stage", Path(temporary) / "final"
            stage.mkdir(mode=0o700)
            (stage / "receipt.json").write_text('{"fixture":true}')
            prepare._publish_no_replace(stage, final)
            self.assertFalse(stage.exists())
            self.assertEqual((final / "receipt.json").read_text(), '{"fixture":true}')

    def test_bad_worker_output_is_sanitized_and_own_stage_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            catalog, digest = prepare.load_catalog(CATALOG)
            failure = subprocess.CompletedProcess([], 2, "SYNTHETIC_SECRET_ERROR", "raw secret")
            with mock.patch.object(prepare.subprocess, "run", return_value=failure):
                report = prepare._prepare_one(SOURCE, root, root, root, catalog["gemini"], digest)
            self.assertEqual(report, {"provider": "gemini", "status": "failed",
                                      "error_code": "instance_preparation_failed"})
            self.assertEqual(list(root.iterdir()), [])

    def test_source_legacy_vault_rejected_without_migration(self):
        with tempfile.TemporaryDirectory() as temporary:
            vault, root, budget, _ = make_fixture(Path(temporary))
            (vault / "vault.json").write_text('{"OPERATOR_ONLY":"SYNTHETIC_LEGACY"}')
            before = snapshot(vault)
            with self.assertRaisesRegex(prepare.PreparationBlocked, "legacy_source_vault_rejected"):
                prepare.prepare_instances(SOURCE, vault, root, budget, CATALOG, ("gemini",))
            self.assertEqual(snapshot(vault), before)
            self.assertEqual(list(root.iterdir()), [])

    def test_shared_budget_alias_and_overlapping_roots_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            vault, root, budget, _ = make_fixture(parent)
            alias = parent / "budget-alias"
            alias.symlink_to(budget, target_is_directory=True)
            for destination, shared, code in ((root, alias, "symlink_path_rejected"),
                                               (vault / "child", budget, "data_roots_must_be_separate")):
                with self.subTest(code=code), self.assertRaisesRegex(prepare.PreparationBlocked, code):
                    prepare.prepare_instances(SOURCE, vault, destination, shared, CATALOG, ("gemini",))
            self.assertEqual(list(root.iterdir()), [])


@unittest.skipUnless((SOURCE / "opendot/runtime.py").is_file(),
                     "actual OpenDot source is required; set OPENDOT_TEST_SOURCE")
class NativeInstancesPrepareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="opendot-instances-native-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.vault, cls.root, cls.budget, cls.keys = make_fixture(Path(cls.temp.name))
        # A non-database sentinel proves the tool does not open or inspect an
        # existing OpenRouter instance while preparing all the missing siblings.
        cls.existing = cls.root / "openrouter"
        (cls.existing / "data").mkdir(mode=0o700, parents=True)
        for name in ("dot.db", "vault.enc", "vault.key", "owner-memory.md"):
            path = cls.existing / "data" / name
            path.write_bytes(b"OPAQUE_EXISTING_OPENROUTER_DO_NOT_OPEN")
            path.chmod(0o600)
        cls.existing.chmod(0o700)
        cls.before = snapshot(cls.vault), snapshot(cls.budget), snapshot(cls.existing)
        cls.result, cls.payload = run_native(cls.vault, cls.root, cls.budget, ["--all-missing"])
        if cls.result.returncode != 0:
            raise AssertionError("native bulk preparation failed: " + cls.result.stdout)

    def test_all_missing_builds_16_separate_native_instances_and_skips_openrouter(self):
        report = self.payload["report"]
        self.assertEqual((report["prepared"], report["skipped_existing"], report["activated"]),
                         (16, 1, 0))
        self.assertEqual(report["network_requests"], 0)
        self.assertEqual(report["generation_requests"], 0)
        self.assertEqual(self.payload["blocked_events"], [])
        self.assertEqual(next(row for row in report["instances"] if row["provider"] == "openrouter"),
                         {"provider": "openrouter", "status": "skipped_existing", "inspected": False})
        self.assertEqual((snapshot(self.vault), snapshot(self.budget), snapshot(self.existing)),
                         self.before)
        agent_ids, thread_ids, encryption_keys = set(), set(), set()
        for slug in prepare.PROVIDERS:
            if slug == "openrouter":
                continue
            with self.subTest(provider=slug):
                instance = self.root / slug
                receipt = json.loads((instance / "receipt.json").read_text())
                self.assertEqual(receipt["provider"], slug)
                self.assertTrue(receipt["prepared"] and receipt["disabled_guard_verified"])
                self.assertFalse(receipt["enabled"] or receipt["inference_allowed"]
                                 or receipt["slack_ready"] or receipt["heartbeat"]
                                 or receipt["tools_enabled"])
                self.assertEqual(receipt["generation_requests"], 0)
                self.assertEqual(receipt["model"], "")
                self.assertEqual(receipt["base_url"], "")
                agent_ids.add(receipt["agent_id"])
                thread_ids.add(receipt["thread_id"])
                key = (instance / "data/vault.key").read_bytes()
                encryption_keys.add(key)
                copied = json.loads(Fernet(key).decrypt((instance / "data/vault.enc").read_bytes()))
                label = "LLM_" + slug.upper()
                self.assertEqual(copied, {label: self.keys[label]})
                self.assertNotEqual(key, (self.vault / "vault.key").read_bytes())
        self.assertEqual((len(agent_ids), len(thread_ids), len(encryption_keys)), (16, 16, 16))

    def test_native_data_personalities_profiles_and_memories_are_independent(self):
        for slug in prepare.PROVIDERS:
            if slug == "openrouter":
                continue
            with self.subTest(provider=slug):
                instance = self.root / slug
                data = instance / "data"
                receipt = json.loads((instance / "receipt.json").read_text())
                with closing(sqlite3.connect(f"file:{data / 'dot.db'}?mode=ro&immutable=1",
                                             uri=True)) as connection:
                    rows = connection.execute("SELECT id,name,avatar,role,context,origin FROM agents").fetchall()
                    self.assertEqual(len(rows), 1)
                    aid, name, avatar, role, context, origin = rows[0]
                    self.assertEqual(aid, receipt["agent_id"])
                    self.assertEqual(name, prepare.IDENTITIES[slug][0])
                    self.assertEqual(avatar, prepare.IDENTITIES[slug][1])
                    self.assertEqual(origin, "default")
                    self.assertTrue(role)
                    self.assertIn("NOOSPHERE_SYNTHETIC_R01", context)
                    self.assertEqual(connection.execute("SELECT count(*) FROM threads").fetchone()[0], 1)
                    for table in ("steps", "usage", "messages", "jobs", "approvals", "automations"):
                        self.assertEqual(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
                    kv = {k: json.loads(v) for k, v in connection.execute("SELECT k,v FROM kv")}
                self.assertFalse(kv[f"heartbeat:{aid}"])
                self.assertEqual(set(kv[f"policy:{aid}"].values()), {"deny"})
                self.assertEqual(kv[f"profile:{aid}"], f"noosphere-{slug}-blocked")
                self.assertEqual(kv["llm_profiles"], [{"name": f"noosphere-{slug}-blocked",
                    "base_url": "", "model": "", "api_key": "{{vault:LLM_" + slug.upper() + "}}",
                    "reasoning_effort": "", "max_tokens": 256}])
                self.assertFalse(kv["noosphere_lab"]["enabled"])
                self.assertEqual((data / "agents" / aid / "MEMORY.md").read_text(),
                                 "# Synthetic shared reference\n\n" + context)
                soul = (data / "agents" / aid / "SOUL.md").read_text()
                self.assertIn(prepare.IDENTITIES[slug][3], soul)
                self.assertFalse((data / "connectors.json").exists())

    def test_budget_paths_do_not_move_or_reset_and_no_candidate_route_is_selected(self):
        for slug in prepare.PROVIDERS:
            if slug == "openrouter":
                continue
            with self.subTest(provider=slug):
                config = self.root / slug / "config"
                env = {key: json.loads(value) for key, value in
                       (line.split("=", 1) for line in (config / "runtime.env").read_text().splitlines())}
                self.assertEqual(Path(env["DOT_DATA_DIR"]), self.root / slug / "data")
                self.assertEqual(Path(env["DOT_LLM_POLICY_FILE"]), config / "llm-policy.json")
                self.assertEqual(Path(env["DOT_LLM_BUDGET_DB"]), self.budget / "budget.sqlite3")
                self.assertNotIn(".prepare-", json.dumps(env))
                self.assertEqual(env["LLM_API_KEY"], "")
                policy = json.loads((config / "llm-policy.json").read_text())
                self.assertIs(policy["enabled"], False)
                self.assertEqual(policy["providers"], [])
                provider = json.loads((config / "provider.json").read_text())
                self.assertFalse(provider["enabled"] or provider["live_evidence_verified"])
                self.assertIsNone(provider["selected_endpoint"])
                self.assertIsNone(provider["selected_model"])
                if slug in ("kiwi", "agnes"):
                    self.assertTrue(provider["catalog_base_url"].startswith("https://"))
                    self.assertTrue(provider["identity_confirmed"])
        self.assertEqual(snapshot(self.budget), self.before[1])

    def test_files_are_private_and_no_plaintext_keys_or_slack_configuration_are_written(self):
        output = self.result.stdout + self.result.stderr
        for value in self.keys.values():
            self.assertNotIn(value, output)
        self.assertNotIn("SYNTHETIC_INHERITED", output)
        for slug in prepare.PROVIDERS:
            if slug == "openrouter":
                continue
            for path in (self.root / slug).rglob("*"):
                with self.subTest(provider=slug, entry=path.name):
                    self.assertEqual(path.stat().st_mode & 0o077, 0)
                    self.assertFalse(path.is_symlink())
                    if path.is_file():
                        raw = path.read_bytes()
                        for value in self.keys.values():
                            self.assertNotIn(value.encode(), raw)
            self.assertFalse((self.root / slug / "config/slack-policy.json").exists())

    def test_rerun_skips_every_existing_instance_without_touching_data(self):
        before = snapshot(self.root), snapshot(self.vault), snapshot(self.budget)
        result, payload = run_native(self.vault, self.root, self.budget, ["--all-missing"])
        self.assertEqual(result.returncode, 0)
        self.assertEqual(payload["report"]["prepared"], 0)
        self.assertEqual(payload["report"]["skipped_existing"], 17)
        self.assertEqual(payload["blocked_events"], [])
        self.assertEqual((snapshot(self.root), snapshot(self.vault), snapshot(self.budget)), before)

    def test_native_initialization_is_stopped_and_guard_rejects_disabled_policy(self):
        # This native initializer is idempotent and adds no second default Dot.
        env = {k: v for k, v in os.environ.items()
               if k in {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR"}}
        result = subprocess.run([sys.executable, "-c", NATIVE_INSPECTOR, str(SOURCE),
                                 str(self.root / "gemini")], env=env, capture_output=True,
                                text=True, timeout=45, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "native_guard_blocked": True, "runtime_started": False,
            "default_initializer_added_agents": 0, "tools_all_denied": True,
            "profile_clients_created": 0})

    def test_missing_credential_can_register_native_instance_but_remains_blocked(self):
        with tempfile.TemporaryDirectory(prefix="opendot-missing-key-") as temporary:
            vault, root, budget, _ = make_fixture(Path(temporary), keys={})
            result, payload = run_native(vault, root, budget, ["--provider", "kiwi"])
            self.assertEqual(result.returncode, 0, result.stdout)
            row = payload["report"]["instances"][0]
            self.assertFalse(row["credential_present"] or row["enabled"])
            self.assertIn("provider_credential_missing", row["blocked_reasons"])
            self.assertIn("free_guard_not_verified", row["blocked_reasons"])
            self.assertIn("model_not_selected", row["blocked_reasons"])
            data = root / "kiwi/data"
            copied = json.loads(Fernet((data / "vault.key").read_bytes()).decrypt(
                (data / "vault.enc").read_bytes()))
            self.assertEqual(copied, {})

    def test_one_invalid_credential_cleans_only_its_stage_and_does_not_stop_next_instance(self):
        with tempfile.TemporaryDirectory(prefix="opendot-partial-failure-") as temporary:
            vault, root, budget, _ = make_fixture(Path(temporary), keys={
                "LLM_GEMINI": {"invalid": "SYNTHETIC_ERROR_MUST_NOT_LEAK"},
                "LLM_KILO": "SYNTHETIC_KILO_ONLY_123456"})
            before = snapshot(vault), snapshot(budget)
            for slug in prepare.PROVIDERS:
                if slug not in ("gemini", "kilo"):
                    (root / slug).mkdir(mode=0o700)
            result, payload = run_native(vault, root, budget, ["--all-missing"])
            self.assertEqual(result.returncode, 2)
            report = payload["report"]
            self.assertFalse(report["ok"])
            self.assertEqual(report["prepared"], 1)
            self.assertFalse((root / "gemini").exists())
            self.assertTrue((root / "kilo/receipt.json").is_file())
            self.assertFalse(list(root.glob(".prepare-*")))
            self.assertEqual((snapshot(vault), snapshot(budget)), before)
            self.assertNotIn("SYNTHETIC_ERROR", result.stdout + result.stderr)
            self.assertEqual(payload["blocked_events"], [])


if __name__ == "__main__":
    unittest.main()
