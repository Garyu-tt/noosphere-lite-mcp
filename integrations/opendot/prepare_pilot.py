#!/usr/bin/env python3
"""Prepare one native OpenDot instance; never start it or call a model.

Run with the verified OpenDot virtualenv. The operator vault stays outside the
instance. Only the OpenRouter credential is copied into its own native vault.
Existing instance directories are rejected so a rerun cannot reset memories,
spend counters, approvals or Slack bindings. Slack installation is a later step.
Model selection is explicit; no fallback or retry is performed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


UPSTREAM_SHA = "13b15c2378a3dcef1cdc63464f3e92eb347bf8d2"
MODEL = "google/gemma-4-31b-it:free"
BASE_URL = "https://openrouter.ai/api/v1"
SYNTHETIC_TITLE = "Noosphere OpenDot Lab — synthetic shared reference R01"
SYNTHETIC_CONTENT = (
    "SYNTHETIC TEST DATA. Approved input for the owner's OpenDot provider integration tests; "
    "contains no real repositories, credentials, personal information or infrastructure details. "
    "Fictional task: design a queue with two workers processing job IDs. Requirements: a retried "
    "job must not apply the same side effect twice; preserve a reviewable outcome record; a "
    "crashed worker's job may be retried after a lease expires. Open design question: compare "
    "idempotency keys and transactional outbox with a reviewer challenge. Agents may propose "
    "and critique designs freely within their token, turn and time budgets. This note is a test "
    "reference, not a verified production architecture. End marker: NOOSPHERE_SYNTHETIC_R01."
)


def fail(code: str):
    raise ValueError(code)


def _validate_model(model: str) -> None:
    if (not isinstance(model, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,180}:free", model)
            or ".." in model or "//" in model):
        fail("invalid_free_model")


def read_evidence(path: Path, now: dt.datetime, model: str = MODEL) -> tuple[dict, dt.datetime]:
    _validate_model(model)
    report = json.loads(path.read_text())
    checked = dt.datetime.fromisoformat(report["checked_at"].replace("Z", "+00:00"))
    if checked.tzinfo is None or not 0 <= (now - checked).total_seconds() <= 21_600:
        fail("catalogue_evidence_missing_or_stale")
    provider = next(p for p in report["providers"] if p["provider"] == "openrouter")
    checks = provider["checks"]
    key = next(c for c in checks if c["kind"] == "key")
    meta = key.get("account_policy_metadata", {})
    if key.get("http_status") != 200 or key.get("auth_proven") is not True:
        fail("openrouter_key_not_verified")
    if meta.get("is_free_tier") is not True:
        fail("openrouter_free_account_not_verified")
    daily = meta.get("free_model_daily_requests", {})
    remaining = daily.get("remaining")
    if type(remaining) not in (int, float) or not math.isfinite(remaining) or remaining < 1:
        fail("openrouter_free_quota_unavailable")
    catalogue = next(c for c in checks if c["kind"] == "models")
    if catalogue.get("http_status") != 200 or catalogue.get("status") != "catalogue_ok":
        fail("openrouter_catalogue_not_verified")
    row = next((r for r in catalogue.get("free_candidates", []) if r["id"] == model), None)
    if row is None:
        fail("selected_free_model_missing")
    price = row.get("pricing", {})
    if str(price.get("prompt")) != "0" or str(price.get("completion")) != "0":
        fail("selected_model_price_not_zero")
    # OpenRouter documents an omitted per-request fee as zero. An explicit
    # nonzero or unknown fee must not be rewritten into a zero-cost assertion.
    if str(price.get("request", "0")) != "0":
        fail("selected_model_request_price_not_zero")
    return row, checked


def build_llm_policy(checked: dt.datetime, slack_team_id: str, model: str = MODEL) -> dict:
    _validate_model(model)
    return {
        "schema_version": 1, "enabled": True,
        "providers": [{
            "provider": "openrouter", "base_url": BASE_URL, "model": model,
            "zero_cost": {
                "verified": True, "verified_at": checked.isoformat(),
                "expires_at": (checked + dt.timedelta(hours=6)).isoformat(),
                "source": "https://openrouter.ai/docs/guides/routing/provider-selection",
                "input_price": 0, "output_price": 0, "request_price": 0,
                "output_cap_includes_reasoning": True,
            },
            "limits": {"rpm": 1, "rpd": 20, "max_input_tokens": 16000,
                       "max_output_tokens": 256, "daily_tokens": 100000, "concurrency": 1},
        }],
        "global": {"rpm": 1, "rpd": 20, "daily_tokens": 100000, "concurrency": 1},
        "thread": {"max_calls": 6, "max_tokens": 50000, "max_seconds": 900},
        "allowed_kinds": ["chat", "test"], "allow_tools": False, "slack_team_id": slack_team_id,
    }


def private_file(path: Path, value: str):
    with path.open("x", encoding="utf-8") as handle:
        handle.write(value)
    path.chmod(0o600)


def prepare(source: Path, vault: Path, instance: Path, evidence: Path, budget_dir: Path,
            slack_team_id: str, model: str = MODEL) -> dict:
    if not isinstance(slack_team_id, str) or not re.fullmatch(r"T[A-Z0-9]{2,32}", slack_team_id):
        fail("invalid_slack_team_id")
    _validate_model(model)
    source, vault, instance = source.absolute(), vault.absolute(), instance.absolute()
    if source.is_symlink() or vault.is_symlink() or instance.is_symlink():
        fail("symlink_root_rejected")
    if (source / ".env").exists():
        fail("source_dotenv_not_allowed")
    if instance.exists():
        fail("instance_already_exists")
    if instance == vault or vault in instance.parents or instance in vault.parents:
        fail("operator_vault_must_be_separate")
    if not vault.is_dir() or stat.S_IMODE(vault.stat().st_mode) & 0o077:
        fail("operator_vault_must_be_private")
    for name in ("vault.enc", "vault.key"):
        path = vault / name
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
            fail("operator_vault_file_not_private")
    head = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    if head != UPSTREAM_SHA:
        fail("unexpected_opendot_revision")
    _, checked = read_evidence(evidence, dt.datetime.now(dt.timezone.utc), model)
    budget_dir = budget_dir.absolute()
    if budget_dir.is_symlink() or budget_dir == vault or vault in budget_dir.parents:
        fail("budget_directory_must_be_separate")
    if budget_dir.exists() and (not budget_dir.is_dir() or budget_dir.stat().st_mode & 0o077):
        fail("budget_directory_must_be_private")
    # Do not let inherited credentials or custom HTTP callbacks select another route.
    for name in list(os.environ):
        if name.startswith(("LLM_", "OPENAI_", "OPENROUTER_", "SLACK_", "DOT_", "LITELLM_")):
            os.environ.pop(name)
    os.umask(0o077)
    budget_dir.mkdir(mode=0o700, exist_ok=True)
    instance.mkdir(mode=0o700)
    data = instance / "data"
    config = instance / "config"
    data.mkdir(mode=0o700)
    config.mkdir(mode=0o700)
    os.environ.update(DOT_DATA_DIR=str(data), DOT_TIMEZONE="Europe/Kyiv",
                      DOT_LANGUAGE="en", DOT_MAX_STEPS="3", LLM_CONCURRENCY="1",
                      LLM_MAX_TOKENS="256", LLM_MODEL=model, LLM_BASE_URL=BASE_URL)
    sys.path.insert(0, str(source))
    from opendot.config import settings
    from opendot import gatekeeper, memory
    from opendot.db import db
    from opendot.runtime import make_agent
    from opendot.tools import TOOLS
    from opendot.llm_policy import load_policy

    settings.DATA_DIR = vault
    gatekeeper.vault_reset_cache()
    key = gatekeeper.vault_all().get("LLM_OPENROUTER")
    if not key:
        fail("openrouter_credential_missing")
    settings.DATA_DIR = data
    gatekeeper.vault_reset_cache()
    gatekeeper.vault_set("LLM_OPENROUTER", key)
    key = None
    agent, thread = make_agent(
        name="Aster · OpenRouter", role="Architecture and independent design review",
        emoji="🦉", color="#8FD6B8", avatar="owl", origin="default",
        tagline="Propose alternatives, expose assumptions, challenge weak designs.",
        responsibility=("Discuss synthetic engineering questions, compare architecture choices "
                        "and offer independent review. Choose your own reasoning approach."),
        context=SYNTHETIC_CONTENT,
        boundary=("This is an isolated test. Only synthetic task data is available. You have no "
                  "repository, infrastructure, browser, shell, payment or administrative access. "
                  "Never request, repeat or transmit credentials. Do not claim a test or action "
                  "was performed without evidence. Keep replies within 160 words."),
    )
    db.kv_set(f"heartbeat:{agent['id']}", False)
    db.kv_set(f"policy:{agent['id']}", {
        name: "deny" for name in set(gatekeeper.DEFAULT_POLICY) | set(TOOLS)})
    db.kv_set("llm_profiles", [{"name": "openrouter-free-lab", "base_url": BASE_URL,
                               "api_key": "{{vault:LLM_OPENROUTER}}", "model": model,
                               "reasoning_effort": "", "max_tokens": 256}])
    db.kv_set(f"profile:{agent['id']}", "openrouter-free-lab")
    db.kv_set("noosphere_lab", {"version": 1, "provider": "openrouter", "slack_ready": False,
                               "synthetic_fixture": "NOOSPHERE_SYNTHETIC_R01", "upstream_sha": UPSTREAM_SHA})
    memory.write(agent["id"], "MEMORY.md", "# Synthetic shared reference\n\n" + SYNTHETIC_CONTENT)
    llm_policy = config / "llm-policy.json"
    private_file(llm_policy, json.dumps(build_llm_policy(checked, slack_team_id, model), indent=2) + "\n")
    os.environ["DOT_LLM_POLICY_FILE"] = str(llm_policy)
    os.environ["DOT_LLM_BUDGET_DB"] = str(budget_dir / "budget.sqlite3")
    load_policy()  # Validate the actual installed guard, not a second schema implementation.
    receipt = {"prepared": True, "agents": 1, "provider": "openrouter", "model": model,
               "agent_id": agent["id"], "thread_id": thread["id"], "heartbeat": False,
               "tools_enabled": False, "slack_ready": False, "generation_requests": 0,
               "upstream_sha": UPSTREAM_SHA, "synthetic_fixture": "NOOSPHERE_SYNTHETIC_R01",
               "synthetic_content_sha256": hashlib.sha256(SYNTHETIC_CONTENT.encode()).hexdigest(),
               "catalogue_checked_at": checked.isoformat(),
               "expires_at": build_llm_policy(checked, slack_team_id, model)["providers"][0]["zero_cost"]["expires_at"]}
    private_file(instance / "receipt.json", json.dumps(receipt, indent=2) + "\n")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendot-source", type=Path, required=True)
    parser.add_argument("--vault-dir", type=Path, required=True)
    parser.add_argument("--instance-dir", type=Path, required=True)
    parser.add_argument("--catalogue-report", type=Path, required=True)
    parser.add_argument("--budget-dir", type=Path, required=True,
                        help="Private durable ledger directory; reuse it for later instances.")
    parser.add_argument("--slack-team-id", required=True,
                        help="Slack workspace ID authorized for this pilot.")
    parser.add_argument("--model", default=MODEL,
                        help="Explicit catalogue-verified :free model; no fallback or retry.")
    args = parser.parse_args()
    try:
        receipt = prepare(args.opendot_source, args.vault_dir, args.instance_dir,
                          args.catalogue_report, args.budget_dir, args.slack_team_id, args.model)
    except Exception:
        # Native library exceptions could include secrets; preserve no exception text.
        print(json.dumps({"prepared": False, "reason": "pilot_preparation_failed"}))
        raise SystemExit(1) from None
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
