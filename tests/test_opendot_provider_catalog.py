"""Offline safety invariants for the checked-in OpenDot provider catalogue.

These tests never read credentials, query providers, or enable inference. They
guard the distributable metadata template; local verified deployment profiles
must be stored separately from this secret-free registry.
"""

import ipaddress
import json
import re
import unittest
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

CATALOG = Path(__file__).resolve().parents[1] / "integrations" / "opendot" / "provider_catalog.json"
EXPECTED_PROVIDERS = {
    "gemini", "openrouter", "cloudflare", "nvidia", "kilo", "opentyphoon",
    "requesty", "sea_lion", "aihubmix", "ollama", "pollinations", "routeway",
    "kiwi", "agnes", "cohere", "mistral", "aionlabs",
}
REQUIRED_FIELDS = {
    "slug", "display_name", "identity_confirmed", "protocol", "base_url",
    "catalog_url", "catalog_public", "catalog_status", "credential_env",
    "required_metadata", "enabled", "free_policy", "blocked_reasons",
    "specialization", "sources",
}
PUBLIC_CATALOGS = {
    "openrouter": "https://openrouter.ai/api/v1/models",
    "kilo": "https://ai-gateway.kilo.ai/api/v1/models",
    "requesty": "https://router.requesty.ai/v1/models",
    "aihubmix": "https://aihubmix.com/api/v1/models?type=llm&sort_by=order",
    "pollinations": "https://gen.pollinations.ai/v1/models?free=true&category=text&agent=false&source=official",
    "routeway": "https://api.routeway.ai/v1/models",
    "aionlabs": "https://api.aionlabs.ai/v1/models",
}


def all_values(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key, child
            yield from all_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from all_values(child)


class OpenDotProviderCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = CATALOG.read_text(encoding="utf-8")
        cls.catalog = json.loads(cls.text)
        cls.providers = cls.catalog["providers"]
        cls.by_slug = {provider["slug"]: provider for provider in cls.providers}

    def test_exact_provider_set_and_unique_references(self):
        self.assertEqual(self.catalog["schema_version"], 1)
        self.assertEqual(self.catalog["integration_target"], "OpenDot")
        self.assertEqual(len(self.providers), 17)
        self.assertEqual(set(self.by_slug), EXPECTED_PROVIDERS)
        self.assertEqual(len({p["display_name"] for p in self.providers}), 17)
        self.assertEqual(len({p["credential_env"] for p in self.providers}), 17)

    def test_schema_has_actionable_blockers_and_evidence(self):
        for provider in self.providers:
            with self.subTest(provider=provider["slug"]):
                self.assertTrue(REQUIRED_FIELDS <= provider.keys())
                self.assertRegex(provider["credential_env"], r"^[A-Z][A-Z0-9_]*$")
                self.assertTrue(provider["required_metadata"])
                self.assertTrue(provider["blocked_reasons"])
                self.assertTrue(all(isinstance(x, str) and x for x in provider["blocked_reasons"]))
                self.assertTrue(provider["free_policy"]["mode"])
                self.assertTrue(provider["free_policy"]["required_evidence"])
                self.assertTrue(provider["specialization"])
                self.assertTrue(provider["sources"])
                self.assertTrue(all(urlsplit(url).scheme == "https" for url in provider["sources"]))

    def test_every_profile_fails_closed_before_import_and_verification(self):
        self.assertIs(self.catalog["live_verification_performed"], False)
        defaults = self.catalog["defaults"]
        self.assertIs(defaults["enabled"], False)
        self.assertIs(defaults["free_only"], True)
        self.assertIs(defaults["inference_allowed"], False)
        self.assertIs(defaults["automatic_paid_fallback"], False)
        self.assertIs(defaults["automatic_top_up"], False)
        self.assertIs(defaults["credential_values_allowed"], False)
        for provider in self.providers:
            with self.subTest(provider=provider["slug"]):
                self.assertIs(provider["enabled"], False)
                self.assertIs(provider["free_policy"]["verified"], False)

    def test_no_plaintext_secrets_or_secret_url_parameters(self):
        secret_fields = {"api_key", "api_token", "access_token", "refresh_token", "password", "secret", "authorization", "credential_value", "private_key"}
        for key, value in all_values(self.catalog):
            self.assertNotIn(key.lower(), secret_fields, msg=f"Secret-bearing field {key}")
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                url = urlsplit(value)
                self.assertIsNone(url.username)
                self.assertIsNone(url.password)
                self.assertFalse({k.lower() for k, _ in parse_qsl(url.query)} & (secret_fields | {"key", "token"}))
        for pattern in (
            r"\bsk-[A-Za-z0-9_-]{16,}",
            r"\bAIza[0-9A-Za-z_-]{20,}",
            r"\bxox[baprs]-[A-Za-z0-9-]{10,}",
            r"\bnvapi-[A-Za-z0-9_-]{20,}",
            r"\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}",
            r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        ):
            self.assertIsNone(re.search(pattern, self.text), msg="Potential plaintext credential in catalogue")

    def test_only_confirmed_public_catalogues_can_be_fetched_automatically(self):
        actual = {p["slug"]: p["catalog_url"] for p in self.providers if p["catalog_public"]}
        self.assertEqual(actual, PUBLIC_CATALOGS)
        for provider in self.providers:
            if not provider["catalog_public"]:
                continue
            with self.subTest(provider=provider["slug"]):
                self.assertIs(provider["identity_confirmed"], True)
                self.assertEqual(provider["catalog_status"], "documented_public_not_tested")
                url = urlsplit(provider["catalog_url"])
                self.assertEqual(url.scheme, "https")
                self.assertNotIn("{", provider["catalog_url"])
                self.assertNotIn("}", provider["catalog_url"])
                self.assertNotEqual(url.hostname, "localhost")
                try:
                    address = ipaddress.ip_address(url.hostname)
                except ValueError:
                    pass
                else:
                    self.assertTrue(address.is_global)

    def test_owner_confirmed_identities_do_not_enable_inference_or_free_claims(self):
        endpoints = {"kiwi": "https://api.llm.kiwi/v1", "agnes": "https://apihub.agnes-ai.com/v1"}
        for slug, base_url in endpoints.items():
            provider = self.by_slug[slug]
            with self.subTest(provider=slug):
                self.assertIs(provider["identity_confirmed"], True)
                self.assertEqual(provider["base_url"], base_url)
                self.assertEqual(provider["protocol"], "openai_compatible")
                self.assertEqual(provider["auth_scheme"], "bearer")
                self.assertIs(provider["catalog_public"], False)
                self.assertIs(provider["enabled"], False)
                self.assertIs(provider["inference_allowed"], False)
                self.assertIs(provider["free_policy"]["verified"], False)
                self.assertNotIn("provider_identity_unconfirmed", provider["blocked_reasons"])
                self.assertNotIn("candidate_identity", provider)
                self.assertIn("free_only_guard_not_implemented", provider["blocked_reasons"])
        self.assertEqual(self.by_slug["kiwi"]["catalog_url"], "https://api.llm.kiwi/v1/models")
        self.assertEqual(self.by_slug["kiwi"]["catalog_status"], "documented_authenticated_not_tested")
        self.assertIsNone(self.by_slug["agnes"]["catalog_url"])
        self.assertEqual(self.by_slug["agnes"]["catalog_status"], "api_model_listing_unconfirmed")

    def test_kiwi_and_agnes_require_account_specific_free_evidence(self):
        for slug in ("kiwi", "agnes"):
            provider = self.by_slug[slug]
            with self.subTest(provider=slug):
                evidence = " ".join(provider["free_policy"]["required_evidence"])
                conditions = " ".join(provider["free_policy"]["conditions"])
                self.assertIn("paid", evidence)
                self.assertIn("limits", evidence)
                self.assertIn(":free suffix", conditions)
                self.assertIn("REST endpoint", conditions)
        self.assertIn("optional", " ".join(self.by_slug["kiwi"]["free_policy"]["conditions"]))
        self.assertIn("Agent Plan", " ".join(self.by_slug["agnes"]["free_policy"]["conditions"]))

    def test_no_guessed_catalogue_or_local_server_success(self):
        for slug in ("opentyphoon", "nvidia", "agnes"):
            self.assertIsNone(self.by_slug[slug]["catalog_url"])
            self.assertIs(self.by_slug[slug]["catalog_public"], False)
        self.assertEqual(self.by_slug["ollama"]["catalog_scope"], "owner_local_server")
        self.assertIs(self.by_slug["ollama"]["catalog_public"], False)
        self.assertIn("owner_local_endpoint_unconfirmed", self.by_slug["ollama"]["blocked_reasons"])
        self.assertIn("account_id", self.by_slug["cloudflare"]["required_metadata"])
        self.assertIn("{account_id}", self.by_slug["cloudflare"]["catalog_url"])

    def test_paid_modes_are_explicitly_blocked(self):
        self.assertEqual(self.by_slug["mistral"]["free_policy"]["mode"], "free_mode_api_unavailable")
        self.assertIn("paid_scale_requests_not_authorized", self.by_slug["mistral"]["blocked_reasons"])
        self.assertEqual(self.by_slug["ollama"]["free_policy"]["mode"], "owner_local_inference_only")
        self.assertEqual(self.by_slug["cohere"]["free_policy"]["mode"], "evaluation_key_only")
        self.assertEqual(self.by_slug["gemini"]["free_policy"]["mode"], "unbilled_project")
        self.assertEqual(self.by_slug["cloudflare"]["free_policy"]["mode"], "free_plan_hard_cap")
        self.assertEqual(self.by_slug["requesty"]["free_policy"]["mode"], "zero_balance_and_zero_price_pinned_model")
        requesty_conditions = " ".join(self.by_slug["requesty"]["free_policy"]["conditions"])
        self.assertIn("Budget amount 0 means no spending limit", requesty_conditions)

    def test_no_stale_model_ids_or_claims_of_live_success(self):
        forbidden = {"default_model", "default_model_id", "selected_model", "selected_model_id", "api_key_value", "catalog_ok", "inference_ok", "slack_ok", "latency_ms"}
        for key, value in all_values(self.catalog):
            self.assertNotIn(key, forbidden)
            if key in {"model", "model_id", "allowed_model_ids"}:
                self.assertIn(value, (None, []))


if __name__ == "__main__":
    unittest.main()
