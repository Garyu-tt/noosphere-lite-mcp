#!/usr/bin/env python3
"""Bounded, read-only provider diagnostics using OpenDot's existing vault.

This is an operator diagnostic, never an agent runtime. It cannot generate text,
create accounts, retry requests, follow redirects, or make purchases. Results
contain selected catalogue metadata, never credentials or raw response bodies.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ENDPOINTS = {
    "gemini": [("models", "https://generativelanguage.googleapis.com/v1beta/models", "google")],
    "openrouter": [("models", "https://openrouter.ai/api/v1/models", "public"),
                   ("key", "https://openrouter.ai/api/v1/key", "bearer")],
    "cloudflare": [("token", "https://api.cloudflare.com/client/v4/user/tokens/verify", "bearer")],
    "nvidia": [("models_optional", "https://integrate.api.nvidia.com/v1/models", "bearer")],
    "kilo": [("models", "https://ai-gateway.kilo.ai/api/v1/models", "public")],
    "opentyphoon": [("models_optional", "https://api.opentyphoon.ai/v1/models", "bearer")],
    "requesty": [("models", "https://router.requesty.ai/v1/models", "public")],
    "sea_lion": [("models", "https://api.sea-lion.ai/v1/models", "bearer")],
    "aihubmix": [("models", "https://aihubmix.com/api/v1/models?type=llm&sort_by=order", "public")],
    "ollama": [("models", "https://ollama.com/api/tags", "public")],
    "pollinations": [("models", "https://gen.pollinations.ai/models?free=true&category=text&agent=false&source=official", "public"),
                     ("key", "https://gen.pollinations.ai/account/key", "bearer")],
    "routeway": [("models", "https://api.routeway.ai/v1/models", "public"),
                 ("balance", "https://api.routeway.ai/v1/account/balance", "bearer")],
    "kiwi": [("models", "https://api.llm.kiwi/v1/models", "bearer")],
    # Owner confirmed the service; this conventional catalogue path is still
    # optional, so a response is not evidence of documented inference entitlement.
    "agnes": [("models_optional", "https://apihub.agnes-ai.com/v1/models", "bearer")],
    "cohere": [("models", "https://api.cohere.com/v1/models", "bearer")],
    "mistral": [("models", "https://api.mistral.ai/v1/models", "bearer")],
    "aionlabs": [("models", "https://api.aionlabs.ai/v1/models", "public")],
}
SAFE_ID = re.compile(r"^[A-Za-z0-9_@./:+ -]{1,180}$")
MAX_BYTES = 8 * 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_json(url: str, key: str, auth: str) -> tuple[dict, object]:
    allowed = {u for specs in ENDPOINTS.values() for _, u, _ in specs}
    if url not in allowed:
        raise ValueError("endpoint_not_allowlisted")
    headers = {"Accept": "application/json", "User-Agent": "Noosphere-OpenDot-ReadOnly-Preflight/1"}
    if auth == "bearer":
        headers["Authorization"] = "Bearer " + key
    elif auth == "google":
        headers["x-goog-api-key"] = key
    elif auth != "public":
        raise ValueError("unknown_auth_scheme")
    req = urllib.request.Request(url, headers=headers, method="GET")
    start = time.monotonic()
    result = {"url": url, "method": "GET", "credential_sent": auth != "public"}
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=20) as response:
            data = response.read(MAX_BYTES + 1)
            result["http_status"] = response.status
            if len(data) > MAX_BYTES:
                result["status"] = "response_too_large"
                return result, None
            try:
                body = json.loads(data)
            except (ValueError, UnicodeDecodeError):
                result["status"] = "non_json_response"
                return result, None
            result["status"] = "json_received"
            return result, body
    except urllib.error.HTTPError as error:
        result.update(http_status=error.code, status="http_error")
        if error.code == 429:
            result["status"] = "rate_limited_no_retry"
        elif error.code in (401, 403):
            result["status"] = "authentication_or_access_denied"
        elif 300 <= error.code < 400:
            result["status"] = "redirect_rejected"
        # Never persist error bodies: providers can echo credentials or prompts.
        error.close()
        return result, None
    except Exception as error:
        result.update(status="network_error", error_class=type(error).__name__)
        return result, None
    finally:
        result["elapsed_ms"] = int((time.monotonic() - start) * 1000)


def catalogue(body: object) -> tuple[list[dict], bool]:
    rows = body
    if isinstance(body, dict):
        rows = body.get("data", body.get("models", body.get("result")))
        if isinstance(rows, dict):
            rows = rows.get("models", rows.get("data", rows.get("list")))
    if not isinstance(rows, list):
        return [], False
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("id") or row.get("model_id") or row.get("name") or row.get("model")
        if not isinstance(name, str) or not SAFE_ID.fullmatch(name):
            continue
        item = {"id": name}
        for field in ("context_length", "inputTokenLimit", "outputTokenLimit", "max_output", "available", "is_deprecated"):
            if isinstance(row.get(field), (int, float, bool)):
                item[field] = row[field]
        for field in ("pricing", "input_price", "output_price", "free", "paid_only"):
            if field in row:
                item[field] = numeric_tree(row[field])
        for field in ("supported_parameters", "supportedGenerationMethods", "endpoints"):
            if isinstance(row.get(field), list):
                item[field] = [x for x in row[field] if isinstance(x, str) and SAFE_ID.fullmatch(x)][:40]
        out.append(item)
    return out, True


def numeric_tree(value: object, depth: int = 0) -> object:
    """Allow only numeric/boolean price metadata, never arbitrary account strings."""
    if depth > 4:
        return None
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", value):
        return value
    if isinstance(value, dict):
        return {k: numeric_tree(v, depth + 1) for k, v in value.items()
                if isinstance(k, str) and re.fullmatch(r"[A-Za-z_]{1,60}", k)}
    return None


def zero_candidate(row: dict) -> bool:
    name = row["id"]
    if name.endswith(":free") or name.endswith("-free") or row.get("free") is True:
        return True
    if "input_price" in row and "output_price" in row:
        try:
            return float(row["input_price"]) == float(row["output_price"]) == 0
        except (TypeError, ValueError):
            pass
    return False


def probe(provider: str, key: str) -> dict:
    result = {"provider": provider, "credential_present": bool(key), "inference_tested": False,
              "inference_enabled": False, "checks": []}
    if not ENDPOINTS[provider]:
        result["blocked_reason"] = "provider_identity_needs_confirmation"
    for label, url, auth in ENDPOINTS[provider]:
        if auth != "public" and not key:
            result["checks"].append({"kind": label, "status": "credential_missing"})
            continue
        status, body = get_json(url, key, auth)
        status["kind"] = label
        if label.startswith("models") and body is not None:
            models, valid = catalogue(body)
            status.update(status="catalogue_ok" if valid else "unexpected_catalogue_schema",
                          model_count=len(models), free_candidates=[x for x in models if zero_candidate(x)],
                          sample_models=models[:12],
                          auth_proven=auth != "public" and valid and label == "models",
                          catalogue_path_documented=not label.endswith("optional"))
            if auth == "public":
                status["auth_proven"] = False
        elif label == "key" and isinstance(body, dict):
            payload = body.get("data", body)
            status["auth_proven"] = isinstance(payload, dict) and not body.get("error")
            if provider == "openrouter" and isinstance(payload, dict):
                fields = ["is_free_tier", "limit", "limit_remaining", "usage", "usage_daily",
                          "free_model_daily_requests", "include_byok_in_limit"]
                status["account_policy_metadata"] = {f: numeric_tree(payload[f]) for f in fields if f in payload}
            elif provider == "pollinations" and isinstance(payload, dict):
                # Only key policy fields; names, tokens, account identity and balance are excluded.
                fields = ["pollenBudget", "rateLimit", "expiresAt", "maxPollenPerRequest",
                          "questOnly", "questPollenOnly", "valid", "freeOnly", "allowPaid", "remainingPollen", "canGenerate"]
                status["account_policy_metadata"] = {f: numeric_tree(payload[f]) for f in fields if f in payload}
                status["response_field_names"] = sorted(k for k in payload if re.fullmatch(r"[A-Za-z_]{1,50}", k))
        elif label == "balance" and provider == "routeway" and isinstance(body, dict):
            balance = body.get("balance")
            valid = type(balance) in (int, float) and not body.get("error")
            status["auth_proven"] = valid
            if valid:
                status["account_policy_metadata"] = {"balance_usd": balance}
        elif label == "token" and isinstance(body, dict):
            active = (body.get("result") or {}).get("status")
            status.update(auth_proven=body.get("success") is True and active == "active",
                          token_active=active == "active")
        result["checks"].append(status)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendot-source", type=Path, required=True)
    parser.add_argument("--vault-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--providers", nargs="+", choices=sorted(ENDPOINTS),
                        help="Probe only selected providers; defaults to all 17.")
    args = parser.parse_args()
    if (args.opendot_source / ".env").exists():
        raise SystemExit("source_dotenv_not_allowed")
    if args.vault_dir.is_symlink() or args.vault_dir.stat().st_mode & 0o077:
        raise SystemExit("vault_directory_must_be_private")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="opendot-catalogue-bootstrap-") as temporary:
        os.environ["DOT_DATA_DIR"] = temporary
        sys.path.insert(0, str(args.opendot_source.resolve()))
        from opendot import gatekeeper
        from opendot.config import settings
        settings.DATA_DIR = args.vault_dir.resolve()
        gatekeeper.vault_reset_cache()
        credentials = gatekeeper.vault_all()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            selected = list(dict.fromkeys(args.providers or ENDPOINTS))
            futures = {slug: executor.submit(probe, slug, credentials.get("LLM_" + slug.upper(), ""))
                       for slug in selected}
            results = [futures[slug].result() for slug in selected]
        report = {"schema_version": 1, "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                  "scope": "read-only catalogues and credential metadata; no generation",
                  "generation_requests": 0, "providers": results}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temp = args.output.with_suffix(".tmp")
        # A provider must not be able to reflect a key into the saved catalogue.
        temp.write_text(gatekeeper.redact(json.dumps(report, ensure_ascii=False, indent=2)) + "\n")
        temp.chmod(0o600)
        temp.replace(args.output)
        print(json.dumps({"report": str(args.output), "providers": len(results), "generation_requests": 0}))


if __name__ == "__main__":
    main()
