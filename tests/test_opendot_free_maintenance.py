"""Offline metadata maintenance; all credentials and accounts are synthetic.

No model API, real HTTP, native runtime DB or model budget DB is opened. The
actual bounded HTTP reader uses httpx.MockTransport and sockets are denied.
"""
from __future__ import annotations

import copy
import importlib.util
import io
import json
import logging
import os
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.fernet import Fernet


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get("OPENDOT_TEST_SOURCE", ROOT.parent / "OpenDot"))
SCRIPT = ROOT / "integrations/opendot/maintain_free_routes.py"
SPEC = importlib.util.spec_from_file_location("free_maintenance_under_test", SCRIPT)
maintenance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(maintenance)
GUARD = maintenance.native_guard(SOURCE)
SECRET = "SYNTHETIC_MAINTENANCE_CREDENTIAL_0123456789"
OTHER_SECRET = "OTHER_OPAQUE_SYNTHETIC_SECRET_MUST_NOT_BE_REPORTED"


def document(now, provider="openrouter"):
    spec = maintenance.AUTO_ROUTES[provider]
    proof = {
        "mode": "zero_price_variant", "verified": True,
        "verified_at": maintenance.stamp(now - 60), "expires_at": maintenance.stamp(now + 600),
        "source": spec["catalog"], "input_price": 0, "output_price": 0, "request_price": 0,
        "output_cap_includes_reasoning": True,
    }
    if provider == "requesty":
        proof.update(mode="catalog_zero_price", model=spec["model"])
        del proof["request_price"]
        proof["no_byok"] = {
            "verified": True, "verified_at": maintenance.stamp(now - 60),
            "expires_at": maintenance.stamp(now + 600), "source": spec["no_byok"],
            "provider": "nvidia", "model": spec["model"], "byok_supported": False,
        }
    return {
        "schema_version": 1, "enabled": True, "allowed_kinds": ["chat", "test"],
        "slack_team_id": "TTESTLAB", "allow_tools": False,
        "providers": [{"provider": provider, "base_url": spec["base_url"], "model": spec["model"],
                       "credential_vault": spec["credential_vault"], "zero_cost": proof,
                       "limits": {"rpm": 2, "rpd": 20, "daily_tokens": 200000, "concurrency": 1,
                                  "max_input_tokens": 16000, "max_output_tokens": 1024}}],
        "global": {"rpm": 6, "rpd": 50, "daily_tokens": 1000000, "concurrency": 2},
        "thread": {"max_calls": 8, "max_tokens": 150000, "max_seconds": 900},
    }


def hosted_document(now, provider="opentyphoon"):
    value = document(now)
    row = value["providers"][0]
    row.update(provider=provider, model="typhoon-v2.5-30b-a3b-instruct",
               base_url="https://api.opentyphoon.ai/v1", credential_vault="LLM_OPENTYPHOON")
    row["zero_cost"] = {
        "mode": "hosted_free", "verified": True, "verified_at": maintenance.stamp(now - 120),
        "expires_at": maintenance.stamp(now + 120),
        "source": "https://docs.opentyphoon.ai/en/faq/", "output_cap_includes_reasoning": True,
        "no_paid_service": {
            "verified": True, "verified_at": maintenance.stamp(now - 120),
            "expires_at": maintenance.stamp(now + 120), "source": "https://playground.opentyphoon.ai",
            "credential_vault": "LLM_OPENTYPHOON", "service": "research_showcase",
            "paid_service_selected": False, "paid_fallback_enabled": False,
        },
    }
    return value


def catalog(provider):
    row = {"id": maintenance.AUTO_ROUTES[provider]["model"], "context_length": 262144,
           "top_provider": {"max_completion_tokens": 8192},
           "supported_parameters": ["max_tokens"], "pricing": {"prompt": "0", "completion": "0"}}
    if provider == "kilo":
        row["isFree"] = True
    elif provider == "routeway":
        row.update(available=True, context_length=62000, supported_parameters=["max_completion_tokens"],
                   pricing={"input": {"unit": "1M tokens", "price_per_million_t": 0.0},
                            "output": {"unit": "1M tokens", "price_per_million_t": 0.0},
                            "caching": {"read": {"unit": "1M tokens", "price_per_million_t": 0.0}}})
        del row["top_provider"]
    elif provider == "requesty":
        row = {"id": maintenance.AUTO_ROUTES[provider]["model"], "input_price": 0,
               "output_price": 0, "cached_price": 0,
               "pricing": [{"prompt_tokens_threshold": 0, "input_price": 0,
                            "cached_price": 0, "output_price": 0}],
               "context_window": 1048576, "max_output_tokens": 65536,
               "supports_caching": False, "supports_reasoning": True}
    return {"data": [row]}


TERMS = {
    "openrouter": "The :free variant allows you to access free versions of models. "
                  "Free variants provide access to models without cost.",
    "kilo": "Models tagged with :free have zero cost — usage is tracked but not billed.",
    "routeway": "Free models are identified by a :free suffix. All tokens are free.",
    "requesty": "The request costs nothing, whatever your balance is. nvidia/nemotron-3.5-lightning-30b-a3b",
}
NO_BYOK = "Nvidia models are in the catalog, but they run on Requesty's keys: you cannot add your own Nvidia key today."


def write_json(path, value):
    path.write_bytes(maintenance.serial(value))
    path.chmod(0o600)


def snapshot(directory):
    return {str(p.relative_to(directory)): p.read_bytes() for p in directory.rglob("*") if p.is_file()}


class FreeMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = time.time()
        self.budget = self.root / "operator/budget.sqlite3"
        self.budget.parent.mkdir(mode=0o700)
        self.budget.write_bytes(b"DO NOT OPEN OR RESET THIS BUDGET")
        self.budget.chmod(0o600)
        self.calls = []
        self.overrides = {}
        self.hook = None
        self.addCleanup(patch.stopall)
        patch("socket.socket.connect", side_effect=AssertionError("real network forbidden")).start()
        patch("socket.getaddrinfo", side_effect=AssertionError("real DNS forbidden")).start()
        for logger in ("httpx", "httpcore", "urllib3"):
            original = logging.getLogger(logger).level
            logging.getLogger(logger).setLevel(logging.WARNING)
            self.addCleanup(logging.getLogger(logger).setLevel, original)

    def response(self, request):
        url = str(request.url)
        self.calls.append(request)
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.content, b"")
        if self.hook:
            self.hook(request)
        if url in self.overrides:
            response = self.overrides[url]
            if isinstance(response, Exception):
                raise response
            return response
        headers = {"Date": format_datetime(datetime.fromtimestamp(self.now, timezone.utc), usegmt=True)}
        for provider, spec in maintenance.AUTO_ROUTES.items():
            if url == spec["catalog"]:
                return httpx.Response(200, json=catalog(provider), headers=headers)
            if url == spec["terms"]:
                return httpx.Response(200, text="<main>" + TERMS[provider] + "</main>", headers=headers)
            if url == spec.get("no_byok"):
                return httpx.Response(200, text=NO_BYOK, headers=headers)
            if url == spec.get("account") and provider == "openrouter":
                return httpx.Response(200, json={"data": {
                    "is_free_tier": True, "is_management_key": False, "label": OTHER_SECRET,
                    "free_model_daily_requests": {"limit": 50, "used": 42, "remaining": 8}}}, headers=headers)
            if url == spec.get("account") and provider == "kilo":
                return httpx.Response(200, json={"account": {"name": OTHER_SECRET},
                                                "balance": {"credits": 0, "isDepleted": True}}, headers=headers)
        raise AssertionError("unexpected metadata endpoint")

    def reader(self, provider):
        return maintenance.MetadataReader(provider, transport=httpx.MockTransport(self.response),
                                          clock=lambda: self.now)

    def evaluate(self, provider="openrouter", *, value=None, enrollment=None, credential=SECRET, ttl=900):
        value = document(self.now, provider) if value is None else value
        if enrollment is None:
            enrollment = maintenance.make_enrollment(value, GUARD, self.budget, SECRET, self.now)
        reader = self.reader(provider)
        try:
            return maintenance.check_route(value, GUARD, self.budget, credential, enrollment,
                                           reader, now=self.now, ttl=ttl)
        finally:
            reader.close()

    def instance(self, value):
        instance = self.root / "instances" / value["providers"][0]["provider"]
        (instance / "data").mkdir(mode=0o700, parents=True)
        (instance / "config").mkdir(mode=0o700)
        write_json(instance / "config/llm-policy.json", value)
        (instance / "data/dot.db").write_bytes(b"NATIVE DB MUST NOT BE IMPORTED OR MIGRATED")
        key = Fernet.generate_key()
        (instance / "data/vault.key").write_bytes(key)
        values = {value["providers"][0]["credential_vault"]: SECRET, "SLACK_BOT_TOKEN": OTHER_SECRET}
        (instance / "data/vault.enc").write_bytes(Fernet(key).encrypt(json.dumps(values).encode()))
        (instance / "data/vault.key").chmod(0o600)
        (instance / "data/vault.enc").chmod(0o600)
        return instance

    def state(self, provider):
        return self.root / "operator" / (provider + "-maintenance.json")

    def run_command(self, mode, instance, **kwargs):
        return maintenance.run(mode, SOURCE, instance, self.state(instance.name), self.budget,
                               reader_factory=self.reader, now=self.now, **kwargs)

    def test_four_approved_routes_refresh_only_public_windows_and_no_account_allowance_is_invented(self):
        for provider in maintenance.AUTO_ROUTES:
            self.calls.clear()
            value = document(self.now, provider)
            original = copy.deepcopy(value)
            with self.subTest(provider=provider):
                report, candidate = self.evaluate(provider, value=value)
                self.assertEqual(report["status"], "ready", report)
                self.assertEqual(value, original)
                self.assertEqual(maintenance.renewable_contract(candidate), maintenance.renewable_contract(value))
                self.assertEqual(candidate["providers"][0]["zero_cost"]["expires_at"], maintenance.stamp(self.now + 900))
                self.assertEqual(report["generation_requests"], 0)
                self.assertFalse(report["account_attestations_renewed"])
                self.assertFalse(report["inference_authorized"])
                self.assertLessEqual(len(self.calls), 4)
                self.assertNotIn(SECRET, json.dumps(report))
                self.assertNotIn(OTHER_SECRET, json.dumps(report))
                if provider == "openrouter":
                    self.assertEqual(report["provider_quota"]["remaining_requests"], 8)
                    self.assertIsNone(report["account"]["balance"])
                else:
                    self.assertEqual(report["provider_quota"]["status"], "unknown")
                    self.assertIsNone(report["provider_quota"]["remaining_requests"])
                for request in self.calls:
                    should_auth = str(request.url) == maintenance.AUTO_ROUTES[provider].get("account")
                    should_auth |= provider == "requesty" and str(request.url) == maintenance.AUTO_ROUTES[provider]["catalog"]
                    self.assertEqual(request.headers.get("authorization"), "Bearer " + SECRET if should_auth else None)
        self.assertEqual(self.budget.read_bytes(), b"DO NOT OPEN OR RESET THIS BUDGET")

    def test_expired_price_evidence_can_be_reobserved_without_editing_old_document(self):
        for provider in maintenance.AUTO_ROUTES:
            old = document(self.now - 7200, provider)
            saved = copy.deepcopy(old)
            with self.subTest(provider=provider):
                report, candidate = self.evaluate(provider, value=old)
                self.assertEqual(report["status"], "ready")
                GUARD.parse_policy(candidate, self.budget, self.now)
                with self.assertRaises(GUARD.PolicyBlocked):
                    GUARD.parse_policy(old, self.budget, self.now)
                self.assertEqual(old, saved)

    def test_human_account_evidence_is_never_renewed_from_catalogue_or_assumed_vault(self):
        old = hosted_document(self.now - 7200)
        instance = self.instance(old)
        before = snapshot(self.root)
        with patch.object(maintenance, "read_native_credential", side_effect=AssertionError("no secret read needed")):
            for mode in ("check", "refresh", "enroll"):
                result = self.run_command(mode, instance)
                self.assertEqual(result["status"], "human_dependent")
                self.assertFalse(result["policy_changed"])
                self.assertEqual(result["requests"], [])
        self.assertEqual(before, snapshot(self.root))

    def test_disabled_policies_do_not_create_enrollment_or_access_credentials(self):
        value = document(self.now)
        value["enabled"] = False
        instance = self.instance(value)
        before = snapshot(self.root)
        for mode in ("enroll", "check", "refresh"):
            with patch.object(maintenance, "read_native_credential", side_effect=AssertionError("no secret read")):
                result = self.run_command(mode, instance)
            self.assertEqual(result["status"], "disabled")
        self.assertEqual(before, snapshot(self.root))

    def test_openrouter_missing_or_malformed_remaining_is_unknown_not_fifty_or_local_budget(self):
        url = maintenance.AUTO_ROUTES["openrouter"]["account"]
        rows = [None, {}, {"limit": 50, "used": 42, "remaining": True},
                {"limit": 50, "used": 42, "remaining": 49},
                {"limit": 50, "used": 42, "remaining": 8.0}]
        for row in rows:
            self.overrides[url] = httpx.Response(200, json={"data": {"is_free_tier": True,
                                                "free_model_daily_requests": row}}, headers={
                "date": format_datetime(datetime.fromtimestamp(self.now, timezone.utc), usegmt=True)})
            with self.subTest(row=row):
                report, candidate = self.evaluate()
                self.assertEqual(report["status"], "ready")
                self.assertEqual(report["provider_quota"]["status"], "unknown")
                self.assertIsNone(report["provider_quota"]["remaining_requests"])

    def test_confirmed_zero_free_remaining_shortens_validity_without_rewriting_observation(self):
        url = maintenance.AUTO_ROUTES["openrouter"]["account"]
        self.overrides[url] = httpx.Response(200, json={"data": {"is_free_tier": True,
            "free_model_daily_requests": {"limit": 50, "used": 50, "remaining": 0}}}, headers={
                "date": format_datetime(datetime.fromtimestamp(self.now, timezone.utc), usegmt=True)})
        value = document(self.now)
        report, candidate = self.evaluate(value=value)
        self.assertEqual(report["reason"], "provider_quota_exhausted")
        self.assertEqual(report["provider_quota"]["remaining_requests"], 0)
        self.assertEqual(candidate["providers"][0]["zero_cost"]["verified_at"],
                         value["providers"][0]["zero_cost"]["verified_at"])
        with self.assertRaises(GUARD.PolicyBlocked):
            GUARD.parse_policy(candidate, self.budget, self.now)
        self.assertEqual(len(self.calls), 1)

    def test_balance_zero_or_profile_permission_denial_does_not_invent_kilo_free_exhaustion(self):
        report, candidate = self.evaluate("kilo")
        self.assertEqual(report["account"]["balance"], 0)
        self.assertEqual(report["provider_quota"]["status"], "unknown")
        self.assertEqual(report["status"], "ready")
        self.overrides[maintenance.AUTO_ROUTES["kilo"]["account"]] = httpx.Response(403, text=OTHER_SECRET)
        report, candidate = self.evaluate("kilo")
        self.assertEqual(report["account"]["auth_status"], "metadata_unavailable")
        self.assertEqual(report["status"], "ready")
        self.assertNotIn(OTHER_SECRET, json.dumps(report))

    def test_paid_missing_duplicate_alias_and_unsupported_cap_catalogue_never_renew(self):
        edits = [
            lambda x: x["data"][0]["pricing"].update(prompt="0.00001"),
            lambda x: x["data"][0]["pricing"].update(request="0.01"),
            lambda x: x["data"][0]["pricing"].update(input_cache_write="0.1"),
            lambda x: x["data"][0]["pricing"].update(prompt=False),
            lambda x: x["data"][0]["pricing"].update(prompt="NaN"),
            lambda x: x["data"][0]["pricing"].update(prompt=None),
            lambda x: x["data"][0]["pricing"].update(prompt="-1"),
            lambda x: x["data"][0]["pricing"].update(prompt="1e-9999"),
            lambda x: x["data"][0]["pricing"].update(overrides=[{"prompt": 0.1}]),
            lambda x: x["data"].clear(),
            lambda x: x["data"].append(copy.deepcopy(x["data"][0])),
            lambda x: x["data"][0].update(alias_target="another/model:free"),
            lambda x: x["data"][0].update(available=False),
            lambda x: x["data"][0].update(supported_parameters=[]),
            lambda x: x["data"][0].update(context_length=16000),
        ]
        for index, edit in enumerate(edits):
            value = catalog("openrouter")
            edit(value)
            self.overrides[maintenance.AUTO_ROUTES["openrouter"]["catalog"]] = httpx.Response(200, json=value)
            with self.subTest(index=index):
                report, candidate = self.evaluate()
                self.assertEqual(report["status"], "blocked")
                self.assertIsNotNone(candidate)
                self.assertEqual(candidate["providers"][0]["zero_cost"]["expires_at"], maintenance.stamp(self.now))

    def test_requesty_tiered_prices_and_byok_boundary_are_rechecked_separately(self):
        for change in ("cached_price", "input_price", "output_price"):
            value = catalog("requesty")
            value["data"][0]["pricing"].append({"prompt_tokens_threshold": 999999,
                "input_price": 0, "output_price": 0, "cached_price": 0, change: 0.001})
            self.overrides[maintenance.AUTO_ROUTES["requesty"]["catalog"]] = httpx.Response(200, json=value)
            report, candidate = self.evaluate("requesty")
            self.assertEqual(report["reason"], "price_not_zero")
        self.overrides.clear()
        self.overrides[maintenance.AUTO_ROUTES["requesty"]["no_byok"]] = httpx.Response(
            200, text="Nvidia BYOK is now available.")
        report, candidate = self.evaluate("requesty")
        self.assertEqual(report["reason"], "byok_boundary_unverified")
        self.assertEqual(candidate["providers"][0]["zero_cost"]["no_byok"],
                         document(self.now, "requesty")["providers"][0]["zero_cost"]["no_byok"])

    def test_only_exact_enrolled_route_and_credential_may_access_metadata(self):
        value = document(self.now)
        enrollment = maintenance.make_enrollment(value, GUARD, self.budget, SECRET, self.now)
        for edit in (lambda x: x["providers"][0].update(model="google/gemma-4-31b-it:free"),
                     lambda x: x["providers"][0]["limits"].update(rpd=21),
                     lambda x: x["providers"][0].update(credential_vault="LLM_KILO"),
                     lambda x: x["providers"][0]["zero_cost"].update(source="https://openrouter.ai/other")):
            candidate = copy.deepcopy(value)
            edit(candidate)
            self.calls.clear()
            report, result = self.evaluate(value=candidate, enrollment=enrollment)
            self.assertEqual(report["status"], "blocked")
            self.assertIsNone(result)
            self.assertEqual(self.calls, [])
        self.calls.clear()
        report, result = self.evaluate(enrollment=enrollment, credential=OTHER_SECRET)
        self.assertEqual(report["reason"], "credential_changed")
        self.assertEqual(self.calls, [])

    def test_stale_account_observation_and_rate_limited_metadata_do_not_renew_or_invent_quota(self):
        url = maintenance.AUTO_ROUTES["openrouter"]["account"]
        cases = [httpx.Response(200, json={"data": {"is_free_tier": True}}),
                 httpx.Response(200, json={"data": {"is_free_tier": True}}, headers={"Age": "900"}),
                 httpx.Response(200, json={"data": {"is_free_tier": True}}, headers={
                     "Date": format_datetime(datetime.fromtimestamp(self.now - 900, timezone.utc), usegmt=True)}),
                 httpx.Response(429, text=OTHER_SECRET),
                 httpx.ReadTimeout(OTHER_SECRET)]
        for response in cases:
            self.overrides[url] = response
            with self.subTest(response=response.status_code if isinstance(response, httpx.Response) else "timeout"):
                report, candidate = self.evaluate()
                self.assertEqual(report["status"], "blocked")
                self.assertIsNone(candidate)
                self.assertEqual(report["provider_quota"]["status"], "unknown")
                self.assertNotIn(OTHER_SECRET, json.dumps(report))

    def test_redirects_and_repeated_gets_are_not_followed_or_retried(self):
        url = maintenance.AUTO_ROUTES["openrouter"]["account"]
        self.overrides[url] = httpx.Response(307, headers={"Location": "https://unrelated.example/collect"})
        reader = self.reader("openrouter")
        try:
            with self.assertRaisesRegex(maintenance.MaintenanceBlocked, "metadata_redirect_rejected"):
                reader.get(url, "account", credential=SECRET)
            with self.assertRaisesRegex(maintenance.MaintenanceBlocked, "metadata_request_limit"):
                reader.get(url, "account", credential=SECRET)
            with self.assertRaisesRegex(maintenance.MaintenanceBlocked, "metadata_endpoint_not_allowed"):
                reader.get("https://unrelated.example/collect", "account", credential=SECRET)
            with self.assertRaisesRegex(maintenance.MaintenanceBlocked, "metadata_endpoint_not_allowed"):
                reader.get(maintenance.AUTO_ROUTES["openrouter"]["terms"], "terms", credential=SECRET)
        finally:
            reader.close()
        self.assertEqual(len(self.calls), 1)

    def test_metadata_size_duplicate_json_and_script_only_terms_are_blocked(self):
        url = maintenance.AUTO_ROUTES["routeway"]["catalog"]
        self.overrides[url] = httpx.Response(200, content=b"x" * (maintenance.MAX_BODY + 1))
        report, candidate = self.evaluate("routeway")
        self.assertEqual(report["reason"], "metadata_too_large")
        self.overrides[url] = httpx.Response(200, content=b'{"data":[],"data":[]}')
        report, candidate = self.evaluate("routeway")
        self.assertEqual(report["reason"], "metadata_invalid_json")
        self.overrides.clear()
        self.overrides[maintenance.AUTO_ROUTES["routeway"]["terms"]] = httpx.Response(
            200, text="<script>" + TERMS["routeway"] + "</script><main>Paid service</main>")
        report, candidate = self.evaluate("routeway")
        self.assertEqual(report["reason"], "public_terms_unverified")

    def test_effective_child_debug_logger_blocks_before_credentials_reach_http(self):
        logger = logging.getLogger("httpcore.synthetic_child")
        old = logger.level
        logger.setLevel(logging.DEBUG)
        self.addCleanup(logger.setLevel, old)
        reader = self.reader("openrouter")
        try:
            with self.assertRaisesRegex(maintenance.MaintenanceBlocked, "metadata_logging_not_allowed"):
                reader.get(maintenance.AUTO_ROUTES["openrouter"]["account"], "account", credential=SECRET)
        finally:
            reader.close()
        self.assertEqual(self.calls, [])

    def test_operator_enroll_check_and_atomic_refresh_preserve_native_db_vault_and_ledger(self):
        instance = self.instance(document(self.now - 7200, "requesty"))
        native_before = snapshot(instance / "data")
        budget_before = self.budget.read_bytes()
        before = (instance / "config/llm-policy.json").read_bytes()
        result = self.run_command("enroll", instance)
        self.assertEqual(result["status"], "enrolled")
        state = self.state("requesty")
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(SECRET.encode(), state.read_bytes())
        self.assertNotIn(OTHER_SECRET.encode(), state.read_bytes())
        snapshot_before = snapshot(self.root)
        result = self.run_command("check", instance)
        self.assertEqual(result["status"], "ready")
        self.assertFalse(result["policy_changed"])
        self.assertEqual(snapshot_before, snapshot(self.root))
        result = self.run_command("refresh", instance)
        self.assertEqual(result["status"], "ready")
        self.assertTrue(result["policy_changed"])
        path = instance / "config/llm-policy.json"
        self.assertNotEqual(path.read_bytes(), before)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        GUARD.parse_policy(json.loads(path.read_bytes()), self.budget, self.now)
        self.assertEqual(native_before, snapshot(instance / "data"))
        self.assertEqual(budget_before, self.budget.read_bytes())
        self.assertEqual(state.read_bytes(), snapshot_before[str(state.relative_to(self.root))])

    def test_mid_fetch_policy_change_is_not_overwritten(self):
        instance = self.instance(document(self.now))
        self.run_command("enroll", instance)
        path = instance / "config/llm-policy.json"
        changed = document(self.now)
        changed["providers"][0]["limits"]["rpd"] = 19
        self.hook = lambda request: write_json(path, changed)
        result = self.run_command("refresh", instance)
        self.assertEqual(result["reason"], "policy_changed_during_check")
        self.assertEqual(json.loads(path.read_bytes()), changed)

    def test_existing_unprivileged_native_vault_and_group_readable_policy_permissions_are_preserved(self):
        if os.geteuid() != 0:
            self.skipTest("ownership regression requires root in isolated test directory")
        instance = self.instance(document(self.now))
        policy = instance / "config/llm-policy.json"
        os.chown(policy, 0, 65534)
        policy.chmod(0o640)
        for path in (instance / "data", instance / "data/vault.key", instance / "data/vault.enc"):
            os.chown(path, 65534, 65534)
        vault_before = snapshot(instance / "data")
        self.assertEqual(self.run_command("enroll", instance)["status"], "enrolled")
        self.assertEqual(self.run_command("refresh", instance)["status"], "ready")
        info = policy.stat()
        self.assertEqual((info.st_uid, info.st_gid, info.st_mode & 0o777), (0, 65534, 0o640))
        self.assertEqual(snapshot(instance / "data"), vault_before)

    def test_group_readable_policy_mode_survives_atomic_refresh_for_current_operator(self):
        instance = self.instance(document(self.now))
        policy = instance / "config/llm-policy.json"
        policy.chmod(0o640)
        previous = policy.stat()
        self.assertEqual(self.run_command("enroll", instance)["status"], "enrolled")
        self.assertEqual(self.run_command("refresh", instance)["status"], "ready")
        current = policy.stat()
        self.assertEqual((current.st_uid, current.st_gid, current.st_mode & 0o777),
                         (previous.st_uid, previous.st_gid, 0o640))

    def test_mid_fetch_credential_rotation_is_not_silently_reenrolled(self):
        instance = self.instance(document(self.now))
        self.run_command("enroll", instance)
        path = instance / "config/llm-policy.json"
        before = path.read_bytes()
        key = (instance / "data/vault.key").read_bytes()
        def rotate(request):
            (instance / "data/vault.enc").write_bytes(Fernet(key).encrypt(json.dumps({
                "LLM_OPENROUTER": OTHER_SECRET}).encode()))
        self.hook = rotate
        result = self.run_command("refresh", instance)
        self.assertEqual(result["reason"], "credential_changed")
        self.assertEqual(path.read_bytes(), before)

    def test_expired_after_metadata_io_is_not_published_or_reported_ready(self):
        instance = self.instance(document(self.now))
        self.assertEqual(self.run_command("enroll", instance)["status"], "enrolled")
        original = (instance / "config/llm-policy.json").read_bytes()
        with patch.object(maintenance, "time") as clock:
            clock.time.side_effect = [self.now, self.now + 901]
            report = maintenance.run("refresh", SOURCE, instance, self.state(instance.name),
                                     self.budget, reader_factory=self.reader)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["reason"], "metadata_stale")
        self.assertFalse(report["policy_changed"])
        self.assertEqual((instance / "config/llm-policy.json").read_bytes(), original)

    def test_no_enrollment_is_no_authority_and_explicit_reenrollment_is_required(self):
        instance = self.instance(document(self.now))
        self.assertEqual(self.run_command("refresh", instance)["reason"], "enrollment_required")
        self.assertEqual(self.calls, [])
        self.run_command("enroll", instance)
        self.assertEqual(self.run_command("enroll", instance)["reason"], "enrollment_exists")
        result = self.run_command("enroll", instance, replace_enrollment=True)
        self.assertEqual(result["status"], "enrolled")

    def test_vault_files_and_operator_state_are_private_and_not_symlinked_or_inside_agent_data(self):
        instance = self.instance(document(self.now))
        vault = instance / "data/vault.enc"
        vault.chmod(0o644)
        self.assertEqual(self.run_command("enroll", instance)["reason"], "credential_unavailable")
        vault.chmod(0o600)
        (instance / "data/vault.json").write_text("{}")
        self.assertEqual(self.run_command("enroll", instance)["reason"], "credential_unavailable")
        (instance / "data/vault.json").unlink()
        target = self.root / "real-vault.enc"
        vault.rename(target)
        vault.symlink_to(target)
        self.assertEqual(self.run_command("enroll", instance)["reason"], "credential_unavailable")
        with self.assertRaisesRegex(maintenance.MaintenanceBlocked, "unsafe_path"):
            maintenance.run("enroll", SOURCE, instance, instance / "data/state.json", self.budget, now=self.now)

    def test_exception_bodies_credentials_account_names_and_raw_headers_never_appear_in_output(self):
        instance = self.instance(document(self.now))
        self.run_command("enroll", instance)
        self.overrides[maintenance.AUTO_ROUTES["openrouter"]["account"]] = httpx.Response(
            503, text=OTHER_SECRET + SECRET, headers={"X-Private": OTHER_SECRET})
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(stream):
            report = self.run_command("check", instance)
        combined = stream.getvalue() + json.dumps(report)
        self.assertNotIn(SECRET, combined)
        self.assertNotIn(OTHER_SECRET, combined)
        self.assertNotIn("X-Private", combined)
        self.assertEqual(report["reason"], "metadata_status_not_ok")

    def test_ttl_is_bounded_and_future_enrollment_is_rejected(self):
        for ttl in (True, 0, 59, 901, 86400):
            with self.subTest(ttl=ttl), self.assertRaises(maintenance.MaintenanceBlocked):
                self.evaluate(ttl=ttl)
        value = document(self.now)
        enrollment = maintenance.make_enrollment(value, GUARD, self.budget, SECRET, self.now)
        enrollment["enrolled_at"] = maintenance.stamp(self.now + 1)
        report, candidate = self.evaluate(enrollment=enrollment)
        self.assertEqual(report["reason"], "enrollment_invalid")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
