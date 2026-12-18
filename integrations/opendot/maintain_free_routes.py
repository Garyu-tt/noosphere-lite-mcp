#!/usr/bin/env python3
"""Maintain evidence for already approved native OpenDot free routes.

This is a bounded GET-only operator command, not an agent, router or scheduler.
It never invokes a model, changes a model/profile/limit, purchases credits, edits
an account, retries a request, or opens the model budget database.

    maintain_free_routes.py enroll --source ... --instance ... --state ... --budget-db ...
    maintain_free_routes.py check --source ... --instance ... --state ... --budget-db ...
    maintain_free_routes.py refresh --source ... --instance ... --state ... --budget-db ...

Enrollment explicitly binds one reviewed policy contract and the existing
native vault credential to private operator state. Refresh changes only public
evidence timestamps, after new observations. Account/UI attestations are never
renewed by this module. A key, model, proof-source or limit change requires a new
explicit enrollment. Human-dependent routes remain human-dependent.

The operator supplies the cadence. The default 15-minute proof TTL is bounded
to 60..900 seconds. Unknown provider allowance is null, never a local budget or
an invented free allowance. A confirmed contradiction shortens evidence validity
without changing its historical observation date. Native load_policy continues
to enforce freshness and the durable ledger on every actual model request.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import fcntl
import hashlib
import hmac
import importlib.util
import json
import logging
import math
import os
import re
import stat
import sys
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path


AUTO_ROUTES = {
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "liquid/lfm-3-1.7b:free",
        "credential_vault": "LLM_OPENROUTER",
        "catalog": "https://openrouter.ai/api/v1/models",
        "terms": "https://openrouter.ai/docs/guides/routing/model-variants/free",
        "account": "https://openrouter.ai/api/v1/key",
    },
    "kilo": {
        "base_url": "https://ai-gateway.kilo.ai/api/v1",
        "model": "recursive/flint-v1.1:free",
        "credential_vault": "LLM_KILO",
        "catalog": "https://ai-gateway.kilo.ai/api/v1/models",
        "terms": "https://kilo.ai/docs/gateway/usage-and-billing",
        "account": "https://ai-gateway.kilo.ai/api/v1/profile",
    },
    "routeway": {
        "base_url": "https://api.routeway.ai/v1",
        "model": "gemma-4-26b-a4b-it-chimerax:free",
        "credential_vault": "LLM_ROUTEWAY",
        "catalog": "https://api.routeway.ai/v1/models",
        "terms": "https://docs.routeway.ai/getting-started/models.md",
    },
    "requesty": {
        "base_url": "https://router.requesty.ai/v1",
        "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "credential_vault": "LLM_REQUESTY",
        "catalog": "https://router.requesty.ai/v1/models",
        "terms": "https://docs.requesty.ai/features/free-models",
        "no_byok": "https://docs.requesty.ai/features/bring-your-own-keys",
    },
}
PROVIDERS = frozenset({
    "gemini", "openrouter", "cloudflare", "nvidia", "kilo", "opentyphoon", "requesty",
    "sea_lion", "aihubmix", "ollama", "pollinations", "routeway", "kiwi", "agnes",
    "cohere", "mistral", "aionlabs",
})
HUMAN_DEPENDENCIES = {
    "cloudflare": "fresh_workers_free_account_proof_required",
    "opentyphoon": "fresh_research_showcase_account_proof_required",
    "sea_lion": "fresh_poc_trial_account_proof_required",
    "kiwi": "fresh_signed_in_free_plan_proof_required",
    "agnes": "quarantined_usage_and_trial_account_review_required",
    "aihubmix": "fresh_key_mapping_and_fallback_proof_required",
    "gemini": "fresh_unbilled_project_proof_required",
    "cohere": "fresh_trial_key_type_proof_required",
}
MAX_BODY = 4 * 1024 * 1024
MAX_JSON_FILE = 64 * 1024
MAX_HTTP_REQUESTS = 5
MAX_RUN_SECONDS = 45
MAX_PRICE_AGE = 300
MAX_ACCOUNT_AGE = 60
ENROLLMENT_FIELDS = frozenset({
    "schema_version", "provider", "base_url", "model", "credential_vault",
    "credential_digest", "policy_contract_sha256", "enrolled_at",
})
ERROR_CODES = frozenset({
    "invalid_arguments", "invalid_policy", "policy_disabled", "single_route_required",
    "unsupported_route", "human_evidence_required", "credential_binding_mismatch",
    "credential_unavailable", "credential_changed", "enrollment_required",
    "enrollment_exists", "enrollment_invalid", "policy_contract_changed", "unsafe_path",
    "private_file_required", "operator_directory_required", "policy_changed_during_check",
    "native_guard_unavailable", "metadata_endpoint_not_allowed", "metadata_unavailable",
    "metadata_status_not_ok", "metadata_redirect_rejected", "metadata_too_large",
    "metadata_invalid_json", "metadata_stale", "metadata_request_limit",
    "metadata_logging_not_allowed", "catalog_invalid", "model_missing_or_duplicate",
    "model_not_available", "price_not_zero", "price_schema_unknown",
    "output_cap_not_supported", "model_context_too_small", "public_terms_unverified",
    "byok_boundary_unverified", "account_auth_denied", "account_metadata_unknown",
    "provider_quota_exhausted", "key_expired", "persistence_failed",
})
CONTRADICTIONS = frozenset({
    "model_missing_or_duplicate", "model_not_available", "price_not_zero",
    "price_schema_unknown", "output_cap_not_supported", "model_context_too_small",
    "public_terms_unverified", "byok_boundary_unverified", "catalog_invalid",
    "provider_quota_exhausted", "key_expired", "account_auth_denied",
})


class MaintenanceBlocked(RuntimeError):
    def __init__(self, code):
        self.code = code if code in ERROR_CODES else "invalid_policy"
        super().__init__(self.code)


def require(condition, code="invalid_policy"):
    if not condition:
        raise MaintenanceBlocked(code)


def stamp(value):
    # ISO microsecond rounding must not manufacture an observation in the
    # future when the validator compares against the original float clock.
    return datetime.fromtimestamp(math.floor(value * 1000) / 1000, timezone.utc).isoformat()


def timestamp(value):
    require(type(value) is str)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(parsed.tzinfo is not None)
        result = parsed.timestamp()
        require(math.isfinite(result))
        return result
    except (ValueError, TypeError, OverflowError):
        raise MaintenanceBlocked("invalid_policy") from None


def unique_pairs(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, "metadata_invalid_json")
        value[key] = item
    return value


def strict_json(raw):
    try:
        return json.loads(raw, object_pairs_hook=unique_pairs,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))
    except MaintenanceBlocked:
        raise
    except Exception:
        raise MaintenanceBlocked("metadata_invalid_json") from None


def serial(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                       allow_nan=False) + "\n").encode()


def digest(value):
    return hashlib.sha256(serial(value)).hexdigest()


def credential_digest(provider, credential):
    require(type(credential) is str and 16 <= len(credential) <= 8192
            and all(32 < ord(c) < 127 for c in credential), "credential_unavailable")
    return hashlib.sha256(("noosphere-free-maintenance-v1\0" + provider + "\0"
                           + credential).encode()).hexdigest()


def checked_path(value):
    path = Path(value)
    require(path.is_absolute() and not re.search(r"[\x00-\x1f\x7f]", str(path)), "unsafe_path")
    require(path.resolve() == path and not path.is_symlink(), "unsafe_path")
    return path


def private_read(path, *, maximum=MAX_JSON_FILE, owners=None, policy=False):
    path = checked_path(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            allowed_owners = {0, os.geteuid()} if owners is None else owners
            permissions = (info.st_mode & 0o777) in {0o400, 0o440, 0o600, 0o640} if policy else (
                not info.st_mode & 0o077)
            require(stat.S_ISREG(info.st_mode) and permissions
                    and info.st_uid in allowed_owners and info.st_nlink == 1,
                    "private_file_required")
            require(info.st_size <= maximum, "private_file_required")
            raw = handle.read(maximum + 1)
            require(len(raw) <= maximum, "private_file_required")
            return raw
    except MaintenanceBlocked:
        raise
    except Exception:
        raise MaintenanceBlocked("private_file_required") from None


def operator_directory(path):
    path = checked_path(path)
    try:
        info = path.stat()
        require(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o022
                and info.st_uid in {0, os.geteuid()}, "operator_directory_required")
    except MaintenanceBlocked:
        raise
    except Exception:
        raise MaintenanceBlocked("operator_directory_required") from None
    return path


def native_guard(source):
    """Import only the pure native policy module; importing gatekeeper opens DB."""
    path = checked_path(Path(source) / "opendot/llm_policy.py")
    try:
        info = path.stat()
        require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o022,
                "native_guard_unavailable")
        name = "_opendot_free_maintenance_policy"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        # A read-only check must not create __pycache__ in the native checkout.
        # Execute only this operator-selected existing module, without importing
        # OpenDot's runtime/config/DB or changing process-wide import settings.
        exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
        require(callable(getattr(module, "validate_static_policy", None)),
                "native_guard_unavailable")
        return module
    except MaintenanceBlocked:
        raise
    except Exception:
        raise MaintenanceBlocked("native_guard_unavailable") from None


def read_native_credential(instance, label):
    """Read existing native Fernet vault in memory, without migration/key creation.

    This preserves OpenDot's storage format and avoids gatekeeper's import-time
    DB initialization. Only the single selected label is returned; the vault or
    its contents are never printed, copied to state, or passed to a model.
    """
    data = checked_path(Path(instance) / "data")
    require(not (data / "vault.json").exists(), "credential_unavailable")
    try:
        from cryptography.fernet import Fernet
        info = data.stat()
        require(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o077
                and info.st_uid in {0, os.geteuid(), 65534}, "credential_unavailable")
        # Existing isolated instances run as nobody (65534); their secrets are
        # private to that UID, while the policy is root:65534 0640. No ownership
        # changes are necessary or performed when reading these native files.
        key = private_read(data / "vault.key", maximum=256, owners={info.st_uid}).strip()
        encrypted = private_read(data / "vault.enc", maximum=512 * 1024, owners={info.st_uid})
        values = strict_json(Fernet(key).decrypt(encrypted))
        require(type(values) is dict and type(values.get(label)) is str,
                "credential_unavailable")
        return values[label]
    except Exception:
        raise MaintenanceBlocked("credential_unavailable") from None


def static_policy(document, guard, budget_db, now):
    require(type(document) is dict)
    require(document.get("enabled") is True, "policy_disabled")
    try:
        result = guard.validate_static_policy(document, budget_db, now)
    except Exception:
        raise MaintenanceBlocked("invalid_policy") from None
    require(len(result.routes) == 1, "single_route_required")
    return result


def renewable_contract(document):
    route = document["providers"][0]
    provider = route["provider"]
    spec = AUTO_ROUTES.get(provider)
    require(spec is not None, "human_evidence_required")
    for field in ("base_url", "model", "credential_vault"):
        require(route.get(field) == spec[field], "unsupported_route")
    require(route["zero_cost"].get("source") == spec["catalog"], "unsupported_route")
    result = copy.deepcopy(document)
    proof = result["providers"][0]["zero_cost"]
    for field in ("verified_at", "expires_at"):
        del proof[field]
    if provider == "requesty":
        require(proof["no_byok"].get("source") == spec["no_byok"], "unsupported_route")
        for field in ("verified_at", "expires_at"):
            del proof["no_byok"][field]
    return digest(result)


def make_enrollment(document, guard, budget_db, credential, now):
    static_policy(document, guard, budget_db, now)
    contract = renewable_contract(document)
    route = document["providers"][0]
    return {
        "schema_version": 1, "provider": route["provider"], "base_url": route["base_url"],
        "model": route["model"], "credential_vault": route["credential_vault"],
        "credential_digest": credential_digest(route["provider"], credential),
        "policy_contract_sha256": contract, "enrolled_at": stamp(now),
    }


def verify_enrollment(document, enrollment, credential, now):
    require(type(enrollment) is dict and set(enrollment) == ENROLLMENT_FIELDS
            and type(enrollment["schema_version"]) is int and enrollment["schema_version"] == 1,
            "enrollment_invalid")
    route = document["providers"][0]
    for field in ("provider", "base_url", "model", "credential_vault"):
        require(enrollment[field] == route[field], "policy_contract_changed")
    require(timestamp(enrollment["enrolled_at"]) <= now, "enrollment_invalid")
    for field in ("credential_digest", "policy_contract_sha256"):
        require(type(enrollment[field]) is str and re.fullmatch(r"[0-9a-f]{64}", enrollment[field]),
                "enrollment_invalid")
    require(hmac.compare_digest(enrollment["credential_digest"],
                                credential_digest(route["provider"], credential)), "credential_changed")
    require(hmac.compare_digest(enrollment["policy_contract_sha256"], renewable_contract(document)),
            "policy_contract_changed")


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "svg", "head"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "svg", "head"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, value):
        if not self.hidden:
            self.parts.append(value)


def visible_text(raw):
    try:
        parser = VisibleText()
        parser.feed(raw.decode("utf-8", errors="strict"))
        # Exact facts, not executable instructions or an LLM's interpretation.
        value = " ".join(parser.parts).lower().replace("’", "'").replace("`", "")
        return " ".join(value.split())
    except Exception:
        raise MaintenanceBlocked("public_terms_unverified") from None


def verify_terms(provider, raw):
    text = visible_text(raw)
    phrases = {
        "openrouter": ("the :free variant allows you to access free versions of models",
                       "free variants provide access to models without cost"),
        "kilo": ("models tagged with :free have zero cost", "usage is tracked but not billed"),
        "routeway": ("free models are identified by a :free suffix", "all tokens are free"),
        "requesty": ("the request costs nothing, whatever your balance is",
                     "nvidia/nemotron-3.5-lightning-30b-a3b"),
    }[provider]
    require(all(phrase in text for phrase in phrases), "public_terms_unverified")


def verify_no_byok(raw):
    text = visible_text(raw)
    require("they run on requesty's keys" in text
            and "you cannot add your own nvidia key today" in text, "byok_boundary_unverified")


def numeric(value):
    if type(value) not in (int, float, str) or type(value) is str and (
            len(value) > 100 or not re.fullmatch(
                r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value)):
        raise MaintenanceBlocked("price_schema_unknown")
    try:
        result = Decimal(str(value))
        require(result.is_finite() and result >= 0, "price_schema_unknown")
        return result
    except (ValueError, TypeError, OverflowError, InvalidOperation):
        raise MaintenanceBlocked("price_schema_unknown") from None


def zero(value):
    require(numeric(value) == 0, "price_not_zero")


def integer(value, maximum=10**12):
    return type(value) is int and 0 <= value <= maximum


def verify_catalog(document, raw):
    route = document["providers"][0]
    provider = route["provider"]
    payload = strict_json(raw)
    require(type(payload) is dict and type(payload.get("data")) is list
            and len(payload["data"]) <= 10000, "catalog_invalid")
    rows = [r for r in payload["data"] if type(r) is dict and r.get("id") == route["model"]]
    require(len(rows) == 1, "model_missing_or_duplicate")
    row = rows[0]
    require(row.get("alias_target") is None and not row.get("autoRouting"), "catalog_invalid")
    require(row.get("available", True) is True, "model_not_available")
    if provider in {"openrouter", "kilo"}:
        prices = row.get("pricing")
        require(type(prices) is dict and {"prompt", "completion"} <= set(prices),
                "price_schema_unknown")
        # No paid cache, request, reasoning or future charge dimension is silently ignored.
        for value in prices.values():
            zero(value)
        if provider == "kilo":
            require(row.get("isFree") is True, "price_not_zero")
        context = row.get("context_length")
        output = row.get("top_provider", {}).get("max_completion_tokens")
        require(integer(output) and output >= route["limits"]["max_output_tokens"],
                "output_cap_not_supported")
        field = "max_tokens"
    elif provider == "routeway":
        prices = row.get("pricing")
        require(type(prices) is dict and set(prices) <= {"input", "output", "caching"}
                and {"input", "output"} <= set(prices), "price_schema_unknown")
        entries = [prices["input"], prices["output"]]
        if "caching" in prices:
            cache = prices["caching"]
            require(type(cache) is dict and set(cache) <= {"read", "write"}, "price_schema_unknown")
            entries.extend(cache.values())
        for item in entries:
            require(type(item) is dict and set(item) == {"unit", "price_per_million_t"}
                    and item["unit"] == "1M tokens", "price_schema_unknown")
            zero(item["price_per_million_t"])
        context, field = row.get("context_length"), "max_completion_tokens"
    else:
        require(provider == "requesty", "unsupported_route")
        require(all(not name.endswith("_price") or name in
                    {"input_price", "output_price", "cached_price"} for name in row),
                "price_schema_unknown")
        for field_name in ("input_price", "output_price", "cached_price"):
            require(field_name in row, "price_schema_unknown")
            zero(row[field_name])
        prices = row.get("pricing")
        require(type(prices) is list and 1 <= len(prices) <= 64, "price_schema_unknown")
        for price in prices:
            require(type(price) is dict and set(price) == {
                "prompt_tokens_threshold", "input_price", "cached_price", "output_price"}
                and integer(price["prompt_tokens_threshold"]), "price_schema_unknown")
            for name in ("input_price", "output_price", "cached_price"):
                zero(price[name])
        require(any(p["prompt_tokens_threshold"] == 0 for p in prices), "price_schema_unknown")
        require(row.get("supports_caching") is False, "catalog_invalid")
        context, field = row.get("context_window"), None
        require(integer(row.get("max_output_tokens")) and
                row["max_output_tokens"] >= route["limits"]["max_output_tokens"],
                "output_cap_not_supported")
    if field is not None:
        parameters = row.get("supported_parameters")
        require(type(parameters) is list and field in parameters, "output_cap_not_supported")
    require(integer(context) and context >= route["limits"]["max_input_tokens"]
            + route["limits"]["max_output_tokens"], "model_context_too_small")
    return {"input_price": 0, "output_price": 0, "context_tokens": context,
            "output_parameter": "max_completion_tokens" if provider == "routeway" else "max_tokens"}


def no_raw_logging():
    prefixes = ("httpx", "httpcore", "urllib3")
    names = {"httpx", "httpcore", "urllib3"}
    names.update(name for name in logging.Logger.manager.loggerDict
                 if name.startswith(prefixes))
    require(all(not logging.getLogger(name).isEnabledFor(logging.DEBUG) for name in names),
            "metadata_logging_not_allowed")


class MetadataReader:
    """A per-run fixed GET allowlist with a byte, request and time bound."""
    def __init__(self, provider, *, transport=None, clock=time.time):
        import httpx
        self.provider, self.clock = provider, clock
        spec = AUTO_ROUTES[provider]
        self.allowed = {v for k, v in spec.items() if k in {"catalog", "terms", "account", "no_byok"}}
        self.auth_urls = {spec.get("account")}
        if provider == "requesty":
            self.auth_urls.add(spec["catalog"])
        self.client = httpx.Client(transport=transport or httpx.HTTPTransport(retries=0),
                                  follow_redirects=False, trust_env=False,
                                  timeout=httpx.Timeout(8.0), limits=httpx.Limits(max_connections=1))
        self.requests = []
        self.seen = set()
        self.started = clock()

    def close(self):
        self.client.close()

    def get(self, url, kind, *, credential=None):
        require(url in self.allowed and (credential is None or url in self.auth_urls),
                "metadata_endpoint_not_allowed")
        require(url not in self.seen and len(self.seen) < MAX_HTTP_REQUESTS
                and self.clock() - self.started <= MAX_RUN_SECONDS, "metadata_request_limit")
        no_raw_logging()
        self.seen.add(url)
        receipt = {"kind": kind, "source": url, "status": "unknown", "http_status": None}
        self.requests.append(receipt)
        headers = {"Accept": "application/json" if kind in {"catalog", "account"}
                   else "text/html,text/markdown;q=0.9", "Cache-Control": "no-cache, no-store",
                   "Pragma": "no-cache", "Accept-Encoding": "identity"}
        if credential is not None:
            credential_digest(self.provider, credential)
            headers["Authorization"] = "Bearer " + credential
        try:
            with self.client.stream("GET", url, headers=headers) as response:
                receipt["http_status"] = response.status_code
                require(str(response.url) == url, "metadata_endpoint_not_allowed")
                require(not 300 <= response.status_code < 400, "metadata_redirect_rejected")
                if response.status_code in {401, 403} and kind == "account":
                    raise MaintenanceBlocked("account_auth_denied")
                require(response.status_code == 200, "metadata_status_not_ok")
                body = bytearray()
                for block in response.iter_bytes():
                    require(len(body) + len(block) <= MAX_BODY, "metadata_too_large")
                    body.extend(block)
                    require(self.clock() - self.started <= MAX_RUN_SECONDS, "metadata_request_limit")
                if kind in {"account", "catalog"}:
                    age = response.headers.get("age", "0")
                    require(re.fullmatch(r"[0-9]{1,9}", age) is not None, "metadata_stale")
                    maximum = MAX_ACCOUNT_AGE if kind == "account" else MAX_PRICE_AGE
                    require(int(age) <= maximum, "metadata_stale")
                    date = response.headers.get("date")
                    if date:
                        moment = parsedate_to_datetime(date)
                        require(moment.tzinfo is not None and
                                -60 <= self.clock() - moment.timestamp() <= maximum,
                                "metadata_stale")
                    elif kind == "account":
                        raise MaintenanceBlocked("metadata_stale")
                receipt.update(status="observed", content_sha256=hashlib.sha256(body).hexdigest())
                return bytes(body)
        except MaintenanceBlocked as error:
            receipt["status"] = error.code
            raise
        except Exception:
            receipt["status"] = "metadata_unavailable"
            raise MaintenanceBlocked("metadata_unavailable") from None


def unknown_quota():
    return {"status": "unknown", "remaining_requests": None, "remaining_tokens": None,
            "limit_requests": None, "used_requests": None, "window": None,
            "observed_at": None, "reset_at": None, "source": None}


def account_observation(provider, raw, now):
    value = strict_json(raw)
    account = {"auth_status": "unknown", "balance": None, "balance_unit": None,
               "is_free_tier": None}
    quota = unknown_quota()
    if provider == "openrouter":
        require(type(value) is dict and type(value.get("data")) is dict,
                "account_metadata_unknown")
        data = value["data"]
        require(type(data.get("is_free_tier")) is bool, "account_metadata_unknown")
        require(data.get("is_management_key", False) is False and
                data.get("is_provisioning_key", False) is False, "account_auth_denied")
        if data.get("expires_at") is not None:
            require(timestamp(data["expires_at"]) > now, "key_expired")
        account.update(auth_status="authenticated_metadata", is_free_tier=data["is_free_tier"])
        remaining = data.get("free_model_daily_requests")
        if type(remaining) is dict and all(integer(remaining.get(k)) for k in ("limit", "used", "remaining")):
            limit, used, left = (remaining[k] for k in ("limit", "used", "remaining"))
            if left == max(0, limit - used) and left <= limit:
                quota.update(status="exhausted" if left == 0 else "known",
                             remaining_requests=left, limit_requests=limit, used_requests=used,
                             window="provider_daily", observed_at=stamp(now),
                             source=AUTO_ROUTES[provider]["account"])
    elif provider == "kilo":
        require(type(value) is dict and type(value.get("account")) is dict and
                type(value.get("balance")) is dict, "account_metadata_unknown")
        amount = value["balance"].get("credits")
        require(type(amount) in (int, float) and math.isfinite(amount) and amount >= 0,
                "account_metadata_unknown")
        # Credit depletion is not exhaustion of a zero-cost model's quota.
        account.update(auth_status="authenticated_metadata", balance=amount,
                       balance_unit="provider_credits")
    return account, quota


def report_base(document, now):
    rows = document.get("providers", []) if type(document) is dict else []
    route = rows[0] if type(rows) is list and len(rows) == 1 and type(rows[0]) is dict else {}
    provider = route.get("provider")
    return {
        "schema_version": 1, "provider": provider if provider in PROVIDERS else None,
        "model": route.get("model") if provider in AUTO_ROUTES and
                 route.get("model") == AUTO_ROUTES[provider]["model"] else None,
        "checked_at": stamp(now), "renewability": "automatic_public_route" if provider in AUTO_ROUTES
        else "human_account_dependent", "status": "blocked", "reason": None,
        "proof_expires_at": None, "candidate_expires_at": None, "policy_changed": False,
        "provider_quota": unknown_quota(), "local_budget": "not_read_or_changed",
        "account": {"auth_status": "unknown", "balance": None, "balance_unit": None,
                    "is_free_tier": None},
        "requests": [], "generation_requests": 0, "inference_authorized": False,
        "account_attestations_renewed": False,
    }


def check_route(document, guard, budget_db, credential, enrollment, reader, *, now=None, ttl=900):
    now = time.time() if now is None else now
    require(type(ttl) is int and 60 <= ttl <= 900, "invalid_arguments")
    report, candidate = report_base(document, now), None
    try:
        parsed = static_policy(document, guard, budget_db, now)
        report["proof_expires_at"] = stamp(parsed.routes[0].expires_at)
        provider = parsed.routes[0].provider
        if provider not in AUTO_ROUTES:
            report.update(status="human_dependent", reason=HUMAN_DEPENDENCIES.get(
                provider, "fresh_account_proof_required"))
            return report, None
        verify_enrollment(document, enrollment, credential, now)
        spec = AUTO_ROUTES[provider]
        if provider in {"openrouter", "kilo"}:
            try:
                account_raw = reader.get(spec["account"], "account", credential=credential)
                report["account"], report["provider_quota"] = account_observation(provider, account_raw, now)
            except MaintenanceBlocked:
                # Kilo profile scope can be absent while inference is permitted.
                # Only OpenRouter's dedicated current-key denial is authoritative here.
                report["account"]["auth_status"] = "metadata_unavailable"
                if provider == "openrouter":
                    raise
            if report["provider_quota"]["status"] == "exhausted":
                raise MaintenanceBlocked("provider_quota_exhausted")
        catalog = reader.get(spec["catalog"], "catalog",
                             credential=credential if provider == "requesty" else None)
        report["model_metadata"] = verify_catalog(document, catalog)
        if provider == "requesty":
            report["account"]["auth_status"] = "authenticated_catalog_not_quota"
        verify_terms(provider, reader.get(spec["terms"], "terms"))
        if provider == "requesty":
            verify_no_byok(reader.get(spec["no_byok"], "no_byok"))
        candidate = copy.deepcopy(document)
        proof = candidate["providers"][0]["zero_cost"]
        proof.update(verified_at=stamp(now), expires_at=stamp(now + ttl))
        if provider == "requesty":
            proof["no_byok"].update(verified_at=stamp(now), expires_at=stamp(now + ttl))
        require(renewable_contract(candidate) == enrollment["policy_contract_sha256"],
                "policy_contract_changed")
        # Native strict validation, without service-clock bypass, is the final
        # policy contract check. No candidate can grant new inference features.
        guard.parse_policy(candidate, budget_db, now)
        report.update(status="ready", reason="fresh_public_route_evidence",
                      candidate_expires_at=stamp(now + ttl))
    except MaintenanceBlocked as error:
        report.update(status="blocked", reason=error.code)
        if error.code == "policy_disabled":
            report["status"] = "disabled"
        if error.code in CONTRADICTIONS and enrollment is not None:
            # Do not rewrite a proof observation or erase a prior failure. Only
            # shorten validity when its historical window can remain well-formed.
            try:
                verify_enrollment(document, enrollment, credential, now)
                proof = document["providers"][0]["zero_cost"]
                if timestamp(proof["verified_at"]) < now < timestamp(proof["expires_at"]):
                    candidate = copy.deepcopy(document)
                    candidate["providers"][0]["zero_cost"]["expires_at"] = stamp(now)
                    static_policy(candidate, guard, budget_db, now)
                    report["candidate_expires_at"] = stamp(now)
            except Exception:
                candidate = None
    except Exception:
        # Neither SDK/provider errors nor parse bodies are formatted into a report.
        report.update(status="blocked", reason="metadata_unavailable")
        candidate = None
    finally:
        if reader is not None:
            report["requests"] = copy.deepcopy(reader.requests)
    return report, candidate


@contextlib.contextmanager
def enrollment_lock(path):
    path = checked_path(path)
    operator_directory(path.parent)
    lock = path.with_name(path.name + ".lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077
                and info.st_uid in {0, os.geteuid()} and info.st_nlink == 1, "private_file_required")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    except BlockingIOError:
        raise MaintenanceBlocked("persistence_failed") from None
    finally:
        os.close(fd)


def atomic_write(path, value, *, expected=None, exclusive=False):
    path = checked_path(path)
    operator_directory(path.parent)
    raw = serial(value)
    require(len(raw) <= MAX_JSON_FILE, "persistence_failed")
    temporary = None
    try:
        previous = path.stat() if expected is not None else None
        with tempfile.NamedTemporaryFile(prefix="." + path.name + ".", dir=path.parent,
                                         delete=False) as handle:
            temporary = Path(handle.name)
            if previous is not None:
                os.fchown(handle.fileno(), previous.st_uid, previous.st_gid)
                os.fchmod(handle.fileno(), previous.st_mode & 0o777)
            else:
                os.fchmod(handle.fileno(), 0o600)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        if expected is not None:
            require(hmac.compare_digest(private_read(path, policy=True), expected),
                    "policy_changed_during_check")
            current = path.stat()
            require((current.st_ino, current.st_uid, current.st_gid, current.st_mode) ==
                    (previous.st_ino, previous.st_uid, previous.st_gid, previous.st_mode),
                    "policy_changed_during_check")
        if exclusive:
            try:
                os.link(temporary, path, follow_symlinks=False)
            except FileExistsError:
                raise MaintenanceBlocked("enrollment_exists") from None
            temporary.unlink()
        else:
            os.replace(temporary, path)
        temporary = None
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except MaintenanceBlocked:
        raise
    except Exception:
        raise MaintenanceBlocked("persistence_failed") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run(mode, source, instance, state, budget_db, *, ttl=900, replace_enrollment=False,
        reader_factory=MetadataReader, now=None):
    live_clock = now is None
    now = time.time() if now is None else now
    require(mode in {"enroll", "check", "refresh"}, "invalid_arguments")
    require(type(ttl) is int and 60 <= ttl <= 900, "invalid_arguments")
    instance, state, budget_db = (checked_path(v) for v in (instance, state, budget_db))
    require(instance not in state.parents and state != budget_db and
            budget_db not in {instance, state}, "unsafe_path")
    policy_path = checked_path(instance / "config/llm-policy.json")
    require(budget_db != policy_path and instance not in budget_db.parents, "unsafe_path")
    raw = private_read(policy_path, policy=True)
    document = strict_json(raw)
    report = report_base(document, now)
    guard = native_guard(source)
    try:
        parsed = static_policy(document, guard, budget_db, now)
        provider = parsed.routes[0].provider
        report["proof_expires_at"] = stamp(parsed.routes[0].expires_at)
        if provider not in AUTO_ROUTES:
            report.update(status="human_dependent", reason=HUMAN_DEPENDENCIES.get(
                provider, "fresh_account_proof_required"))
            return report
        renewable_contract(document)
        credential = read_native_credential(instance, AUTO_ROUTES[provider]["credential_vault"])
        if mode == "enroll":
            enrollment = make_enrollment(document, guard, budget_db, credential, now)
            with enrollment_lock(state):
                if state.exists() and not replace_enrollment:
                    raise MaintenanceBlocked("enrollment_exists")
                atomic_write(state, enrollment, exclusive=not replace_enrollment)
            report.update(status="enrolled", reason="explicit_operator_enrollment")
            return report
        require(state.exists(), "enrollment_required")
        # The check command does not create even a lock file. Atomic renewal is
        # protected by a private lock and a compare-before-replace contract.
        locking = enrollment_lock(state) if mode == "refresh" else contextlib.nullcontext()
        with locking:
            enrollment = strict_json(private_read(state))
            verify_enrollment(document, enrollment, credential, now)
            reader = reader_factory(provider)
            try:
                report, candidate = check_route(document, guard, budget_db, credential,
                                                enrollment, reader, now=now, ttl=ttl)
            finally:
                reader.close()
            final_now = time.time() if live_clock else now
            if candidate is not None and report["status"] == "ready":
                try:
                    guard.parse_policy(candidate, budget_db, final_now)
                except Exception:
                    raise MaintenanceBlocked("metadata_stale") from None
            if mode == "refresh" and candidate is not None:
                # Detect rotation/rebinding during metadata IO before publication.
                current = read_native_credential(instance, AUTO_ROUTES[provider]["credential_vault"])
                verify_enrollment(document, enrollment, current, final_now)
                require(private_read(state) == serial(enrollment), "policy_contract_changed")
                atomic_write(policy_path, candidate, expected=raw)
                report.update(policy_changed=True, proof_expires_at=report["candidate_expires_at"])
        return report
    except MaintenanceBlocked as error:
        report.update(status="disabled" if error.code == "policy_disabled" else "blocked",
                      reason=error.code)
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("enroll", "check", "refresh"))
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--instance", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--budget-db", type=Path, required=True)
    parser.add_argument("--ttl-seconds", type=int, default=900)
    parser.add_argument("--replace-enrollment", action="store_true")
    args = parser.parse_args(argv)
    try:
        require(not args.replace_enrollment or args.mode == "enroll", "invalid_arguments")
        report = run(args.mode, args.source, args.instance, args.state, args.budget_db,
                     ttl=args.ttl_seconds, replace_enrollment=args.replace_enrollment)
    except MaintenanceBlocked as error:
        report = {"schema_version": 1, "status": "blocked", "reason": error.code,
                  "generation_requests": 0, "policy_changed": False}
    except Exception:
        report = {"schema_version": 1, "status": "blocked", "reason": "metadata_unavailable",
                  "generation_requests": 0, "policy_changed": False}
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False))
    return 0 if report["status"] in {"ready", "enrolled", "human_dependent", "disabled"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
