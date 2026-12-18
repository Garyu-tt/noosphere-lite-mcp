#!/usr/bin/env python3
"""Operator-only OpenDot -> YodaBR compatibility check; no model is started.

Run with the deployed OpenDot interpreter and source tree. The actual
``opendot.connectors.MCPHub`` performs its normal initialize/list_tools flow,
then exactly two tool calls are permitted: health({}) and
memory_get for the explicitly supplied positive --memory-id. No connectors file, agent or live agent data
is created. OpenDot is bootstrapped in a disposable DOT_DATA_DIR instead.

The synthetic note's exact title, content, source and returned server hash
are pinned below. The server hash is checked separately from a calculated
content digest: the comparison establishes its meaning for this note only.
The operator supplies an HTTPS --endpoint with the exact path /mcp.

Optional authentication comes from a private JSON --headers-file, never a
command-line secret. Output contains check statuses only: no tool descriptions,
raw errors, credentials, health payload, note title or note content.
Deployment endpoint and record ID are saved only with --report-file (mode 0600),
and are omitted from ordinary stdout. Existing report files are not overwritten.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime as dt
import hashlib
import importlib.metadata
import json
import logging
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

NOTE_SOURCE = "opendot-lab/synthetic/2026-12-18"
SERVER_SHA256 = "1a399b5bf05210e5ef8ef96b472d2ce841ff202fbc37ce5f1f999933a9d69905"
EXPECTED_NOTE = {
    "title": "Noosphere OpenDot Lab — synthetic shared reference R01",
    "content": (
        "SYNTHETIC TEST DATA. Approved input for the owner's OpenDot provider integration tests; "
        "contains no real repositories, credentials, personal information or infrastructure details. "
        "Fictional task: design a queue with two workers processing job IDs. Requirements: a retried "
        "job must not apply the same side effect twice; preserve a reviewable outcome record; a "
        "crashed worker's job may be retried after a lease expires. Open design question: compare "
        "idempotency keys and transactional outbox with a reviewer challenge. Agents may propose and "
        "critique designs freely within their token, turn and time budgets. This note is a test "
        "reference, not a verified production architecture. End marker: NOOSPHERE_SYNTHETIC_R01."
    ),
}
APP_NAME = "yodabr_operator_check"
APPROVED_TOOLS = ("health", "memory_get")
MAX_JSON_BYTES = 16_000


class CheckFailure(Exception):
    """Only a local, fixed error code may reach the report."""


def _positive_memory_id(value: int) -> int:
    if type(value) is not int or value <= 0:
        raise CheckFailure("invalid_memory_id")
    return value


def validated_spec(endpoint: str, memory_id: int) -> dict:
    """Validate the explicit operator target before any import or network access."""
    memory_id = _positive_memory_id(memory_id)
    try:
        if (not isinstance(endpoint, str) or not endpoint.isascii()
                or re.search(r"[\s\x00-\x1f\x7f\\]", endpoint)
                or "?" in endpoint or "#" in endpoint):
            raise ValueError("invalid endpoint")
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.path != "/mcp"
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or parsed.port == 0):
            raise ValueError("invalid endpoint")
        # Accessing port also rejects malformed or out-of-range explicit ports.
        _ = parsed.port
    except (ValueError, TypeError) as error:
        raise CheckFailure("invalid_https_mcp_endpoint") from error
    return {"endpoint": endpoint, "memory_id": memory_id}


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _json_object(raw: str | bytes) -> dict:
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("document too large")
    value = json.loads(raw, object_pairs_hook=_unique_pairs)
    if not isinstance(value, dict):
        raise TypeError("object required")
    return value


def load_headers(path: Path | None) -> dict:
    """Secrets are accepted only from a private regular file, without symlinks."""
    if path is None:
        return {}
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                    or info.st_uid != os.geteuid()):
                raise ValueError("private owner file required")
            value = _json_object(stream.read(MAX_JSON_BYTES + 1))
        if any(not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,80}", key)
               or key.lower() in {"host", "content-length", "content-type", "accept"}
               or not isinstance(item, str) or not item or "\r" in item or "\n" in item
               for key, item in value.items()):
            raise ValueError("invalid authentication headers")
        return value
    except (OSError, ValueError, TypeError, UnicodeError) as error:
        raise CheckFailure("invalid_private_headers_file") from error


def initial_report(spec: dict | None = None) -> dict:
    return {
        "schema_version": 1,
        "checked_at": dt.datetime.now(dt.UTC).isoformat(),
        "ok": False,
        "endpoint": spec["endpoint"] if spec else None,
        "scope": "operator_only_initialize_list_tools_health_and_synthetic_note",
        "model_requests": 0,
        "live_agent_data_modified": False,
        "connection": {
            "transport": "streamable_http", "initialize": "not_checked",
            "list_tools": "not_checked", "protocol_version": None,
            "catalog_visibility": "operator_process_only_no_server_side_tool_filter",
        },
        "health": {"status": "not_checked"},
        "synthetic_note": {"id": spec["memory_id"] if spec else None, "status": "not_checked"},
        "tool_calls": [],
    }


def _tool_payload(response: object) -> dict:
    if (not isinstance(response, dict) or response.get("error")
            or response.get("is_error") is not False):
        raise CheckFailure("tool_reported_error")
    result = response.get("result")
    if not isinstance(result, str):
        raise CheckFailure("unexpected_tool_result_schema")
    try:
        return _json_object(result)
    except (ValueError, TypeError, UnicodeError) as error:
        raise CheckFailure("unexpected_tool_result_schema") from error


def check_health(payload: dict) -> dict:
    """Do not copy arbitrary server fields or mistake call success for health."""
    if type(payload.get("ok")) is bool:
        healthy = payload["ok"]
    elif isinstance(payload.get("status"), str):
        status = payload["status"].lower()
        healthy = True if status in {"ok", "healthy", "ready", "up"} else None
        if status in {"error", "unhealthy", "down", "failed"}:
            healthy = False
    else:
        healthy = None
    return {"status": "ok" if healthy is True else "not_verified", "healthy": healthy}


def check_note(payload: dict, expected: dict, expected_id: int) -> dict:
    """Exact identity/content equality; the server's SHA field has separate semantics."""
    expected_id = _positive_memory_id(expected_id)
    # YodaBR wraps the row as {"result": {...}}. Also accept the direct row and
    # named memory envelope, but never choose between conflicting wrappers.
    wrappers = [key for key in ("memory", "result") if key in payload]
    if len(wrappers) > 1:
        raise CheckFailure("unexpected_note_schema")
    row = payload[wrappers[0]] if wrappers else payload
    if not isinstance(row, dict):
        raise CheckFailure("unexpected_note_schema")
    checks = {
        "id_match": type(row.get("id")) is int and row["id"] == expected_id,
        "source_match": row.get("source") == NOTE_SOURCE,
        "title_match": row.get("title") == expected["title"],
        "content_match": row.get("content") == expected["content"],
        "server_sha256_match": row.get("sha256") == SERVER_SHA256,
    }
    # These are observed byte comparisons, not a claim about the server's algorithm.
    content = row.get("content")
    title = row.get("title")
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest() if isinstance(content, str) else None
    title_hash = hashlib.sha256(title.encode("utf-8")).hexdigest() if isinstance(title, str) else None
    return {
        "id": expected_id, "status": "match" if all(checks.values()) else "mismatch",
        **checks,
        "server_sha256_equals_content_utf8_sha256": content_hash == row.get("sha256")
            if content_hash else False,
        "server_sha256_equals_title_utf8_sha256": title_hash == row.get("sha256")
            if title_hash else False,
        "sha256_semantics": "observed_byte_comparison_for_this_note_only",
    }


async def check_with_hub(hub, expected: dict, headers: dict, report: dict, spec: dict) -> dict:
    """Use a real MCPHub instance; tests replace only its transport/session."""
    spec = validated_spec(spec["endpoint"], spec["memory_id"])
    allowed_calls = {"health": {}, "memory_get": {"memory_id": spec["memory_id"]}}
    stage = "connection"
    server = hub.launch(APP_NAME, {
        "url": spec["endpoint"], "transport": "streamable_http", "headers": headers,
        "label": "YodaBR operator compatibility check", "agents": [],
    })
    try:
        await asyncio.wait_for(server.ready.wait(), 50)
        if server.status != "connected" or server.session is None:
            raise CheckFailure("mcp_connection_not_ready")
        protocol = getattr(server.session, "protocol_version", None)
        if not isinstance(protocol, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", protocol):
            protocol = None
        report["connection"].update(initialize="ok", list_tools="ok", protocol_version=protocol)
        approved = {info["tool"]: full for full, info in server.tools.items()
                    if info.get("tool") in APPROVED_TOOLS}
        if set(approved) != set(APPROVED_TOOLS):
            raise CheckFailure("required_tools_not_listed")
        # MCPHub lists all definitions first. Drop everything except the two
        # operator-approved definitions before calls; no tool_defs/model path runs.
        server.tools = {full: info for full, info in server.tools.items()
                        if full in approved.values()}
        for name, fixed_arguments in allowed_calls.items():
            stage = "health" if name == "health" else "synthetic_note"
            report["tool_calls"].append({"name": name, "arguments": dict(fixed_arguments)})
            response = await asyncio.wait_for(hub.call(approved[name], dict(fixed_arguments)), 20)
            payload = _tool_payload(response)
            report[stage] = (check_health(payload) if name == "health"
                             else check_note(payload, expected, spec["memory_id"]))
        report["ok"] = (report["health"]["status"] == "ok"
                        and report["synthetic_note"]["status"] == "match")
    except CheckFailure as error:
        report["failed_stage"] = stage
        report["error_code"] = str(error)
    except TimeoutError:
        report["failed_stage"] = stage
        report["error_code"] = "bounded_check_timeout"
    except Exception:  # noqa: BLE001 — no raw transport errors may reach operator output
        # Transport/provider exceptions may contain credentials or response bodies.
        report["failed_stage"] = stage
        report["error_code"] = "mcp_check_failed"
    finally:
        await hub.remove(APP_NAME)
    return report


def run_isolated(source: Path, expected: dict, headers: dict, spec: dict) -> dict:
    """Import actual OpenDot in a new disposable data directory, with no runtime."""
    spec = validated_spec(spec["endpoint"], spec["memory_id"])
    report = initial_report(spec)
    source = source.resolve()
    module_file = source / "opendot/connectors.py"
    if (source / ".env").exists():
        raise CheckFailure("source_dotenv_not_allowed")
    if not module_file.is_file():
        raise CheckFailure("opendot_source_not_found")
    if any(name == "opendot" or name.startswith("opendot.") for name in sys.modules):
        raise CheckFailure("fresh_operator_process_required")
    old_dir = os.environ.get("DOT_DATA_DIR")
    old_logging = logging.root.manager.disable
    # OpenDot's connector warnings include raw error text. Suppress library output
    # for the entire isolated check and emit only this script's selected report.
    try:
        with tempfile.TemporaryDirectory(prefix="opendot-mcp-check-") as temporary:
            os.environ["DOT_DATA_DIR"] = temporary
            sys.path.insert(0, str(source))
            with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), \
                    contextlib.redirect_stderr(sink):
                logging.disable(logging.CRITICAL)
                from opendot import connectors
                from opendot.config import settings
                from opendot.db import db
                try:
                    if (Path(connectors.__file__).resolve() != module_file
                            or settings.DATA_DIR != Path(temporary).resolve()):
                        raise CheckFailure("opendot_bootstrap_scope_mismatch")
                    report["connector_source_sha256"] = hashlib.sha256(module_file.read_bytes()).hexdigest()
                    report["mcp_sdk_version"] = importlib.metadata.version("mcp")
                    return asyncio.run(check_with_hub(connectors.MCPHub(), expected,
                                                       headers, report, spec))
                finally:
                    db.conn.close()
    finally:
        logging.disable(old_logging)
        if old_dir is None:
            os.environ.pop("DOT_DATA_DIR", None)
        else:
            os.environ["DOT_DATA_DIR"] = old_dir
        if sys.path and sys.path[0] == str(source):
            sys.path.pop(0)


def public_report(report: dict) -> dict:
    """Ordinary stdout must not disclose deployment-specific target identifiers."""
    result = {key: value for key, value in report.items() if key != "endpoint"}
    result["synthetic_note"] = {key: value for key, value in report["synthetic_note"].items()
                                if key != "id"}
    result["tool_calls"] = [{"name": call["name"]} for call in report["tool_calls"]]
    return result


def write_private_report(path: Path, report: dict) -> None:
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags, 0o600), "w", encoding="utf-8") as stream:
            stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    except OSError as error:
        raise CheckFailure("private_report_file_unavailable") from error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendot-source", type=Path, required=True)
    parser.add_argument("--endpoint", required=True,
                        help="HTTPS MCP endpoint, exact /mcp path, no credentials/query/fragment")
    parser.add_argument("--memory-id", type=int, required=True,
                        help="positive ID of the exact synthetic fixture")
    parser.add_argument("--headers-file", type=Path,
                        help="optional private JSON authentication headers; never echoed")
    parser.add_argument("--report-file", type=Path,
                        help="optional new private report file including endpoint and record ID")
    args = parser.parse_args(argv)
    os.umask(0o077)
    spec = None
    try:
        spec = validated_spec(args.endpoint, args.memory_id)
        report = run_isolated(args.opendot_source, EXPECTED_NOTE,
                              load_headers(args.headers_file), spec)
    except CheckFailure as error:
        report = initial_report(spec)
        report["error_code"] = str(error)
    except Exception:  # noqa: BLE001 — no raw bootstrap errors may reach operator output
        report = initial_report(spec)
        report["error_code"] = "operator_bootstrap_failed"
    if args.report_file:
        try:
            write_private_report(args.report_file, report)
        except CheckFailure as error:
            report.update(ok=False, error_code=str(error))
    print(json.dumps(public_report(report), ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
