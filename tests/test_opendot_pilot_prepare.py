"""Synthetic, offline checks for preparing one native OpenDot pilot instance.

Native tests run the real preparer in a fresh Python process, use a real Fernet
vault containing fake keys only, and forbid network and service startup through
Python's audit hook. They do not call a model or start OpenDot's server.
"""
from __future__ import annotations

import datetime as dt
import hashlib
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

from cryptography.fernet import Fernet

SCRIPT = Path(__file__).resolve().parents[1] / "integrations/opendot/prepare_pilot.py"
SPEC = importlib.util.spec_from_file_location("opendot_pilot_prepare", SCRIPT)
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)
SOURCE = Path(os.environ.get("OPENDOT_TEST_SOURCE", SCRIPT.parents[3] / "OpenDot"))
TEST_TEAM_ID = "TTEST123"
ALTERNATE_MODEL = "liquid/lfm-3-1.7b:free"


def evidence(now=None, model=prepare.MODEL):
    now = dt.datetime.now(dt.UTC) if now is None else now
    return {"checked_at": now.isoformat(), "providers": [{
        "provider": "openrouter", "checks": [
            {"kind": "key", "http_status": 200, "auth_proven": True,
             "account_policy_metadata": {"is_free_tier": True,
                                         "free_model_daily_requests": {"remaining": 12}}},
            {"kind": "models", "http_status": 200, "status": "catalogue_ok",
             "free_candidates": [{"id": model,
                                  "pricing": {"prompt": "0", "completion": "0"}}]},
        ],
    }]}


def snapshot(path):
    return {str(p.relative_to(path)): (p.stat().st_mode & 0o777, p.read_bytes())
            for p in path.rglob("*") if p.is_file()}


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "catalogue.json"
        self.now = dt.datetime(2026, 12, 18, 12, 0, tzinfo=dt.UTC)

    def read(self, report, model=prepare.MODEL):
        self.path.write_text(json.dumps(report))
        return prepare.read_evidence(self.path, self.now, model)

    def test_fresh_authenticated_free_evidence_is_accepted(self):
        row, checked = self.read(evidence(self.now - dt.timedelta(minutes=1)))
        self.assertEqual(row["id"], prepare.MODEL)
        self.assertEqual(checked, self.now - dt.timedelta(minutes=1))

    def test_stale_future_or_naive_timestamps_are_rejected(self):
        for checked in (self.now - dt.timedelta(hours=7), self.now + dt.timedelta(seconds=1),
                        self.now.replace(tzinfo=None)):
            with self.subTest(checked=checked), self.assertRaises((ValueError, TypeError)):
                self.read(evidence(checked))

    def test_free_quota_requires_positive_finite_number_not_boolean(self):
        for value in (0, -1, True, False, None, "12", float("nan"), float("inf")):
            with self.subTest(value=value):
                report = evidence(self.now)
                meta = report["providers"][0]["checks"][0]["account_policy_metadata"]
                meta["free_model_daily_requests"]["remaining"] = value
                with self.assertRaises(ValueError):
                    self.read(report)

    def test_unauthenticated_paid_account_and_failed_catalogue_are_rejected(self):
        cases = [("key", "auth_proven", False), ("key", "http_status", 401),
                 ("key", "is_free_tier", False), ("models", "http_status", 503),
                 ("models", "status", "http_error")]
        for target, field, value in cases:
            with self.subTest(target=target, field=field):
                report = evidence(self.now)
                row = next(c for c in report["providers"][0]["checks"] if c["kind"] == target)
                if field == "is_free_tier":
                    row["account_policy_metadata"][field] = value
                else:
                    row[field] = value
                with self.assertRaises(ValueError):
                    self.read(report)

    def test_nonzero_or_unknown_price_components_are_rejected(self):
        for field in ("prompt", "completion", "request"):
            for price in ("0.01", None):
                with self.subTest(field=field, price=price):
                    report = evidence(self.now)
                    row = report["providers"][0]["checks"][1]["free_candidates"][0]
                    row["pricing"][field] = price
                    with self.assertRaises(ValueError):
                        self.read(report)

    def test_missing_selected_free_variant_is_rejected(self):
        report = evidence(self.now)
        report["providers"][0]["checks"][1]["free_candidates"][0]["id"] = "paid/model"
        with self.assertRaises(ValueError):
            self.read(report)

    def test_explicit_available_alternate_model_uses_its_own_catalogue_row(self):
        report = evidence(self.now)
        alternative = evidence(self.now, ALTERNATE_MODEL)["providers"][0]["checks"][1]
        report["providers"][0]["checks"][1]["free_candidates"] += alternative["free_candidates"]
        row, _ = self.read(report, ALTERNATE_MODEL)
        self.assertEqual(row["id"], ALTERNATE_MODEL)

    def test_missing_requested_model_never_falls_back_to_available_default(self):
        with self.assertRaisesRegex(ValueError, "selected_free_model_missing"):
            self.read(evidence(self.now), ALTERNATE_MODEL)

    def test_alternate_model_does_not_inherit_zero_prices_from_default(self):
        for field in ("prompt", "completion", "request"):
            with self.subTest(field=field):
                report = evidence(self.now)
                alternative = {"id": ALTERNATE_MODEL,
                               "pricing": {"prompt": "0", "completion": "0", field: "0.01"}}
                report["providers"][0]["checks"][1]["free_candidates"].append(alternative)
                with self.assertRaises(ValueError):
                    self.read(report, ALTERNATE_MODEL)

    def test_omitted_request_fee_follows_explicit_openrouter_rule(self):
        # OpenRouter's MaxPrice contract treats an omitted per-request fee as zero.
        # Explicit nonzero/None request fees are covered by the rejection test.
        report = evidence(self.now)
        self.read(report)
        report["providers"][0]["checks"][1]["free_candidates"][0]["pricing"]["request"] = "0"
        self.read(report)


class TeamConfigurationTests(unittest.TestCase):
    def test_explicit_team_is_used_in_policy(self):
        policy = prepare.build_llm_policy(dt.datetime.now(dt.UTC), TEST_TEAM_ID)
        self.assertEqual(policy["slack_team_id"], TEST_TEAM_ID)

    def test_invalid_team_is_rejected_before_file_operations(self):
        with tempfile.TemporaryDirectory() as temporary:
            unused = Path(temporary) / "must-not-be-created"
            for value in (None, True, "", "T", "T1", "Tlowercase", "OTHER123", "T" + "A" * 33):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError,
                                                                       "invalid_slack_team_id"):
                    prepare.prepare(unused, unused, unused, unused, unused, value)
            self.assertFalse(unused.exists())

    def test_cli_requires_explicit_team(self):
        args = [sys.executable, str(SCRIPT)]
        for flag in ("--opendot-source", "--vault-dir", "--instance-dir",
                     "--catalogue-report", "--budget-dir"):
            args.extend((flag, "unused-fixture-path"))
        result = subprocess.run(args, capture_output=True, text=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--slack-team-id", result.stderr)


class ModelConfigurationTests(unittest.TestCase):
    def test_nonfree_and_malformed_models_are_rejected_before_io(self):
        with tempfile.TemporaryDirectory() as temporary:
            unused = Path(temporary) / "must-not-be-created"
            for model in (None, True, "", "paid/model", "vendor/model:free:extra",
                          "vendor/../model:free", "vendor//model:free", "vendor/model:free "):
                with self.subTest(model=model), self.assertRaisesRegex(ValueError,
                                                                       "invalid_free_model"):
                    prepare.prepare(unused, unused, unused, unused, unused, TEST_TEAM_ID, model)
            self.assertFalse(unused.exists())

    def test_policy_has_only_the_explicitly_selected_route(self):
        policy = prepare.build_llm_policy(dt.datetime.now(dt.UTC), TEST_TEAM_ID, ALTERNATE_MODEL)
        self.assertEqual(len(policy["providers"]), 1)
        self.assertEqual(policy["providers"][0]["model"], ALTERNATE_MODEL)
        self.assertEqual(policy["providers"][0]["base_url"], prepare.BASE_URL)


NATIVE_RUNNER = r'''
import contextlib, io, json, os, runpy, socket, sys

# urllib3 otherwise probes IPv6 with a loopback bind during import. Simulate an
# IPv4-only test host, so the audit hook can reject every actual bind/connect.
socket.has_ipv6 = False

events = []
source = sys.argv[2]

def audit(event, args):
    if event in {"socket.connect", "socket.connect_ex", "socket.getaddrinfo", "socket.bind",
                 "socket.gethostbyname", "socket.gethostbyaddr", "os.system"}:
        events.append(event)
        raise RuntimeError("network_or_service_start_forbidden_in_test")
    if event == "subprocess.Popen":
        if args[1] != ["git", "-C", source, "rev-parse", "HEAD"]:
            events.append("unexpected_subprocess")
            raise RuntimeError("subprocess_forbidden_in_test")

sys.addaudithook(audit)
script = sys.argv[1]
selected_model = sys.argv[8] if len(sys.argv) > 8 else None
sys.argv = [script, "--opendot-source", source,
            "--vault-dir", sys.argv[3], "--instance-dir", sys.argv[4],
            "--catalogue-report", sys.argv[5], "--budget-dir", sys.argv[6],
            "--slack-team-id", sys.argv[7]]
if selected_model is not None:
    sys.argv.extend(("--model", selected_model))
output = io.StringIO()
status = 0
with contextlib.redirect_stdout(output):
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as error:
        status = error.code or 0
receipt = json.loads(output.getvalue())
native = {}
if receipt.get("prepared"):
    from opendot import runtime
    from opendot.connectors import mcp_hub
    from opendot.db import db
    from opendot.llm_policy import load_policy
    from opendot.config import settings
    from opendot.tools import TOOLS
    from opendot.gatekeeper import DEFAULT_POLICY
    from opendot.ext.profiles import _cache
    agents = db.q("SELECT id FROM agents")
    assert len(agents) == 1
    aid = agents[0]["id"]
    assert db.kv_get("heartbeat:" + aid) is False
    policy = db.kv_get("policy:" + aid)
    assert set(policy) >= set(DEFAULT_POLICY) | set(TOOLS)
    assert set(policy.values()) == {"deny"}
    assert runtime._tasks == set() and runtime._loops == {} and _cache == {}
    assert mcp_hub.servers == {}
    assert "opendot.server" not in sys.modules
    assert settings.LLM_API_KEY == ""
    assert settings.LLM_BASE_URL == "https://openrouter.ai/api/v1"
    assert settings.LLM_MODEL == receipt["model"]
    assert settings.LLM_MAX_TOKENS == 256 and settings.MAX_STEPS == 3
    # Stock startup's idempotent default-agent initializer must not add another Dot.
    runtime.ensure_default_agents()
    runtime.ensure_default_agents()
    assert len(db.q("SELECT id FROM agents")) == 1
    llm_policy = load_policy()
    assert llm_policy is not None
    budget = sys.argv[sys.argv.index("--budget-dir") + 1]
    assert llm_policy.budget_db == __import__("pathlib").Path(budget) / "budget.sqlite3"
    assert llm_policy.slack_team_id == "TTEST123"
    assert len(llm_policy.routes) == 1 and llm_policy.routes[0].model == receipt["model"]
    assert db.kv_get("llm_profiles")[0]["model"] == receipt["model"]
    native = {"agents": 1, "heartbeat": False, "runtime_started": False,
              "default_initializer_added_agents": 0, "tools_all_denied": True,
              "profile_clients_created": 0, "guard_loaded": True}
if "opendot.db" in sys.modules:
    sys.modules["opendot.db"].db.conn.close()
print(json.dumps({"receipt": receipt, "native": native, "blocked_network_or_startup": events}))
raise SystemExit(status)
'''


@unittest.skipUnless((SOURCE / "opendot/runtime.py").is_file(),
                     "actual OpenDot source is required; set OPENDOT_TEST_SOURCE")
class NativePilotPrepareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="opendot-pilot-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.vault = self.root / "operator-vault"
        self.instance = self.root / "pilot"
        self.budget = self.root / "shared-budget"
        self.catalogue = self.root / "catalogue.json"
        self.vault.mkdir(mode=0o700)
        self.budget.mkdir(mode=0o700)
        self.fake_keys = {"LLM_OPENROUTER": "SYNTHETIC_OPENROUTER_ONLY_123456",
                          "LLM_GEMINI": "SYNTHETIC_GEMINI_NEVER_COPY_654321",
                          "OPERATOR_ONLY": "SYNTHETIC_ADMIN_NEVER_COPY_246813"}
        key = Fernet.generate_key()
        (self.vault / "vault.key").write_bytes(key)
        (self.vault / "vault.enc").write_bytes(Fernet(key).encrypt(json.dumps(self.fake_keys).encode()))
        for path in self.vault.iterdir():
            path.chmod(0o600)
        # A pre-existing durable budget file must never be recreated/reset by preparation.
        with sqlite3.connect(self.budget / "budget.sqlite3") as connection:
            connection.execute("CREATE TABLE fixture_counter (spent INTEGER)")
            connection.execute("INSERT INTO fixture_counter VALUES (123)")
        (self.budget / "budget.sqlite3").chmod(0o600)
        self.catalogue.write_text(json.dumps(evidence()))

    def run_prepare(self, model=None):
        env = {key: value for key, value in os.environ.items()
               if key.lower() not in {"all_proxy", "http_proxy", "https_proxy", "no_proxy"}
               and not key.startswith(("LLM_", "DOT_", "OPENAI_", "OPENROUTER_", "LITELLM_"))}
        env.update(PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring",
                   LLM_API_KEY="SYNTHETIC_INHERITED_MUST_BE_CLEARED",
                   LLM_BASE_URL="https://inherited.invalid/v1",
                   LITELLM_LOG="DEBUG")
        args = [sys.executable, "-c", NATIVE_RUNNER, str(SCRIPT), str(SOURCE),
                str(self.vault), str(self.instance), str(self.catalogue),
                str(self.budget), TEST_TEAM_ID]
        if model is not None:
            args.append(model)
        result = subprocess.run(args, env=env, capture_output=True, text=True,
                                check=False, timeout=45)
        for value in [*self.fake_keys.values(), env["LLM_API_KEY"]]:
            self.assertNotIn(value, result.stdout + result.stderr)
        return result, json.loads(result.stdout)

    def test_fresh_native_instance_copies_one_key_and_remains_stopped(self):
        vault_before, budget_before = snapshot(self.vault), snapshot(self.budget)
        result, payload = self.run_prepare()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue(payload["receipt"]["prepared"])
        self.assertEqual(payload["blocked_network_or_startup"], [])
        self.assertEqual(payload["native"], {"agents": 1, "heartbeat": False,
                                          "runtime_started": False,
                                          "default_initializer_added_agents": 0,
                                          "tools_all_denied": True,
                                          "profile_clients_created": 0, "guard_loaded": True})
        data = self.instance / "data"
        copied = json.loads(Fernet((data / "vault.key").read_bytes()).decrypt(
            (data / "vault.enc").read_bytes()))
        self.assertEqual(copied, {"LLM_OPENROUTER": self.fake_keys["LLM_OPENROUTER"]})
        self.assertEqual(snapshot(self.vault), vault_before)
        self.assertEqual(snapshot(self.budget), budget_before)
        with closing(sqlite3.connect(f"file:{data / 'dot.db'}?mode=ro&immutable=1",
                                     uri=True)) as connection:
            rows = connection.execute("SELECT id,name,context,origin FROM agents").fetchall()
            self.assertEqual(len(rows), 1)
            aid, name, context, origin = rows[0]
            self.assertEqual((name, context, origin),
                             ("Aster · OpenRouter", prepare.SYNTHETIC_CONTENT, "default"))
            self.assertEqual(connection.execute("SELECT count(*) FROM threads").fetchone()[0], 1)
            for table in ("steps", "usage", "messages", "jobs", "approvals", "automations"):
                self.assertEqual(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            kv = {key: json.loads(value) for key, value in connection.execute("SELECT k,v FROM kv")}
        self.assertFalse(kv[f"heartbeat:{aid}"])
        self.assertEqual(kv[f"profile:{aid}"], "openrouter-free-lab")
        self.assertEqual(kv["llm_profiles"][0]["api_key"], "{{vault:LLM_OPENROUTER}}")
        self.assertFalse(kv["noosphere_lab"]["slack_ready"])
        self.assertEqual((data / "agents" / aid / "MEMORY.md").read_text(),
                         "# Synthetic shared reference\n\n" + prepare.SYNTHETIC_CONTENT)
        self.assertEqual(hashlib.sha256(prepare.SYNTHETIC_CONTENT.encode()).hexdigest(),
                         "1a399b5bf05210e5ef8ef96b472d2ce841ff202fbc37ce5f1f999933a9d69905")
        for mode, content in snapshot(self.instance).values():
            self.assertEqual(mode & 0o077, 0)
            for value in self.fake_keys.values():
                self.assertNotIn(value.encode(), content)
        self.assertFalse((data / "connectors.json").exists())
        self.assertEqual(payload["receipt"]["generation_requests"], 0)

    def test_explicit_alternate_model_reaches_native_profile_policy_and_receipt(self):
        self.catalogue.write_text(json.dumps(evidence(model=ALTERNATE_MODEL)))
        result, payload = self.run_prepare(ALTERNATE_MODEL)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(payload["receipt"]["model"], ALTERNATE_MODEL)
        self.assertEqual(payload["receipt"]["generation_requests"], 0)
        self.assertEqual(payload["blocked_network_or_startup"], [])
        policy = json.loads((self.instance / "config" / "llm-policy.json").read_text())
        self.assertEqual([route["model"] for route in policy["providers"]], [ALTERNATE_MODEL])

    def test_rerun_refuses_existing_instance_without_touching_data_or_budget(self):
        result, _ = self.run_prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        marker = self.instance / "data" / "existing-owner-memory.txt"
        marker.write_text("Preserve this synthetic owner memory.")
        before = snapshot(self.instance)
        vault_before, budget_before = snapshot(self.vault), snapshot(self.budget)
        result, payload = self.run_prepare(ALTERNATE_MODEL)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(payload["receipt"]["prepared"])
        self.assertEqual(payload["blocked_network_or_startup"], [])
        self.assertEqual(snapshot(self.instance), before)
        self.assertEqual(snapshot(self.vault), vault_before)
        self.assertEqual(snapshot(self.budget), budget_before)

    def test_stale_evidence_is_rejected_before_creating_instance(self):
        stale = evidence(dt.datetime.now(dt.UTC) - dt.timedelta(hours=7))
        self.catalogue.write_text(json.dumps(stale))
        before = snapshot(self.vault), snapshot(self.budget)
        result, payload = self.run_prepare()
        self.assertEqual(result.returncode, 1)
        self.assertFalse(payload["receipt"]["prepared"])
        self.assertFalse(self.instance.exists())
        self.assertEqual((snapshot(self.vault), snapshot(self.budget)), before)
        self.assertEqual(payload["blocked_network_or_startup"], [])


if __name__ == "__main__":
    unittest.main()
