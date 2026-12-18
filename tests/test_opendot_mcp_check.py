"""Bounded MCP operator check: fixed record, no raw output, actual OpenDot hub."""
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PATH = Path(__file__).resolve().parents[1] / "integrations/opendot/check_mcp.py"
SPEC = importlib.util.spec_from_file_location("opendot_mcp_check", PATH)
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)
OPENDOT = Path(os.environ.get("OPENDOT_TEST_SOURCE", PATH.parents[3] / "OpenDot"))
TEST_ENDPOINT = "https://gateway.invalid/mcp"
TEST_MEMORY_ID = 123
TEST_SPEC = check.validated_spec(TEST_ENDPOINT, TEST_MEMORY_ID)


def note():
    return {"id": TEST_MEMORY_ID, "source": check.NOTE_SOURCE,
            "sha256": check.SERVER_SHA256, **check.EXPECTED_NOTE}


class ScopedCheckTests(unittest.TestCase):
    def test_exact_pinned_note_matches_and_hash_is_verified_from_bytes(self):
        result = check.check_note(note(), check.EXPECTED_NOTE, TEST_MEMORY_ID)
        self.assertEqual(result["status"], "match")
        self.assertTrue(result["server_sha256_equals_content_utf8_sha256"])
        self.assertFalse(result["server_sha256_equals_title_utf8_sha256"])
        self.assertEqual(hashlib.sha256(check.EXPECTED_NOTE["content"].encode()).hexdigest(),
                         check.SERVER_SHA256)
        self.assertNotIn(check.EXPECTED_NOTE["content"], json.dumps(result))

    def test_identity_source_text_and_server_hash_are_all_required(self):
        for field, value in (("id", TEST_MEMORY_ID + 1), ("id", True), ("source", "other/source"),
                             ("title", "Changed title"), ("content", "SENSITIVE_SENTINEL"),
                             ("sha256", "0" * 64)):
            with self.subTest(field=field):
                changed = note()
                changed[field] = value
                result = check.check_note(changed, check.EXPECTED_NOTE, TEST_MEMORY_ID)
                self.assertEqual(result["status"], "mismatch")
                self.assertNotIn("SENSITIVE_SENTINEL", json.dumps(result))

    def test_changed_content_cannot_inherit_expected_digest_match(self):
        changed = note()
        changed["content"] += " "
        result = check.check_note(changed, check.EXPECTED_NOTE, TEST_MEMORY_ID)
        self.assertFalse(result["server_sha256_equals_content_utf8_sha256"])

    def test_live_yodabr_result_wrapper_preserves_exact_checks(self):
        result = check.check_note({"result": note()}, check.EXPECTED_NOTE, TEST_MEMORY_ID)
        self.assertEqual(result["status"], "match")
        self.assertTrue(result["server_sha256_equals_content_utf8_sha256"])
        changed = note()
        changed["content"] += " "
        result = check.check_note({"result": changed}, check.EXPECTED_NOTE, TEST_MEMORY_ID)
        self.assertEqual(result["status"], "mismatch")
        self.assertFalse(result["content_match"])
        self.assertFalse(result["server_sha256_equals_content_utf8_sha256"])
        with self.assertRaises(check.CheckFailure):
            check.check_note({"result": note(), "memory": note()}, check.EXPECTED_NOTE,
                             TEST_MEMORY_ID)

    def test_tool_error_and_non_json_responses_are_not_echoed(self):
        for response in ({"error": "SENSITIVE_SENTINEL"},
                         {"result": "SENSITIVE_SENTINEL", "is_error": True},
                         {"result": "SENSITIVE_SENTINEL", "is_error": False},
                         {"result": "[]", "is_error": False},
                         {"result": "{\"ok\":true,\"ok\":false}", "is_error": False}):
            with self.subTest(response=response):
                with self.assertRaises(check.CheckFailure) as caught:
                    check._tool_payload(response)
                self.assertNotIn("SENSITIVE_SENTINEL", str(caught.exception))

    def test_health_does_not_infer_success_from_unknown_data(self):
        self.assertEqual(check.check_health({"status": "ok"})["status"], "ok")
        self.assertEqual(check.check_health({"ok": True})["status"], "ok")
        for payload in ({"status": "SENSITIVE_SENTINEL"}, {"ok": False}, {"ok": "true"}, {}):
            result = check.check_health(payload)
            self.assertEqual(result["status"], "not_verified")
            self.assertNotIn("SENSITIVE_SENTINEL", json.dumps(result))

    def test_headers_are_private_and_cannot_override_the_supplied_host(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "headers.json"
            path.write_text('{"Authorization":"Bearer SENSITIVE_SENTINEL"}')
            path.chmod(0o600)
            self.assertEqual(check.load_headers(path),
                             {"Authorization": "Bearer SENSITIVE_SENTINEL"})
            path.chmod(0o644)
            with self.assertRaises(check.CheckFailure):
                check.load_headers(path)
            path.chmod(0o600)
            alias = Path(temporary) / "alias.json"
            alias.symlink_to(path)
            with self.assertRaises(check.CheckFailure):
                check.load_headers(alias)
            path.write_text('{"Host":"attacker.invalid"}')
            with self.assertRaises(check.CheckFailure):
                check.load_headers(path)

    def test_source_dotenv_is_rejected_before_import(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / ".env").write_text("SENSITIVE_SENTINEL")
            with self.assertRaisesRegex(check.CheckFailure, "source_dotenv_not_allowed"):
                check.run_isolated(source, check.EXPECTED_NOTE, {}, TEST_SPEC)

    def test_only_target_is_configurable_not_tools_search_or_fixture_content(self):
        result = subprocess.run([sys.executable, str(PATH), "--help"],
                                capture_output=True, text=True, timeout=10, check=True)
        for flag in ("--tool", "--query", "--agent", "--content", "--title", "--source"):
            self.assertNotIn(flag, result.stdout)
        for flag in ("--endpoint", "--memory-id"):
            self.assertIn(flag, result.stdout)

    def test_endpoint_and_record_id_are_required(self):
        result = subprocess.run([sys.executable, str(PATH), "--opendot-source", "unused"],
                                capture_output=True, text=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--endpoint", result.stderr)
        self.assertIn("--memory-id", result.stderr)

    def test_invalid_endpoint_and_record_id_fail_before_bootstrap(self):
        invalid_endpoints = (
            "http://gateway.invalid/mcp", "https://gateway.invalid/other",
            "https://gateway.invalid/mcp/", "https://user:secret@gateway.invalid/mcp",
            "https://@gateway.invalid/mcp", "https://gateway.invalid/mcp?token=secret",
            "https://gateway.invalid/mcp?", "https://gateway.invalid/mcp#fragment",
            "https://gateway.invalid/mcp#", " https://gateway.invalid/mcp",
            "https://gateway.invalid/\nmcp", "https://gateway.invalid:99999/mcp",
            "https:///mcp", "https://gateway.invalid:0/mcp",
        )
        for endpoint in invalid_endpoints:
            with self.subTest(endpoint=endpoint), self.assertRaises(check.CheckFailure):
                check.validated_spec(endpoint, TEST_MEMORY_ID)
        for memory_id in (0, -1, True, None, "123", 1.5):
            with self.subTest(memory_id=memory_id), self.assertRaises(check.CheckFailure):
                check.validated_spec(TEST_ENDPOINT, memory_id)
        with patch.object(check, "run_isolated") as bootstrap, patch("sys.stdout", io.StringIO()):
            status = check.main(["--opendot-source", "unused", "--endpoint",
                                 "https://user:secret@gateway.invalid/mcp", "--memory-id", "123"])
            self.assertEqual(status, 2)
            bootstrap.assert_not_called()

    def test_deployment_identifiers_only_reach_private_report(self):
        report = check.initial_report(TEST_SPEC)
        report["ok"] = True
        report["synthetic_note"] = check.check_note(note(), check.EXPECTED_NOTE, TEST_MEMORY_ID)
        report["tool_calls"] = [{"name": "health", "arguments": {}},
                                {"name": "memory_get", "arguments": {"memory_id": TEST_MEMORY_ID}}]
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "private-report.json"
            stdout = io.StringIO()
            with patch.object(check, "run_isolated", return_value=report) as bootstrap, \
                    patch("sys.stdout", stdout):
                status = check.main(["--opendot-source", "unused", "--endpoint", TEST_ENDPOINT,
                                     "--memory-id", str(TEST_MEMORY_ID), "--report-file", str(output)])
            self.assertEqual(status, 0)
            self.assertEqual(bootstrap.call_args.args[-1], TEST_SPEC)
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            private = json.loads(output.read_text())
            self.assertEqual(private["endpoint"], TEST_ENDPOINT)
            self.assertEqual(private["synthetic_note"]["id"], TEST_MEMORY_ID)
            public = json.loads(stdout.getvalue())
            self.assertNotIn("endpoint", public)
            self.assertNotIn("id", public["synthetic_note"])
            self.assertNotIn(TEST_ENDPOINT, stdout.getvalue())
            self.assertNotIn("memory_id", stdout.getvalue())
            before = output.read_bytes()
            with self.assertRaises(check.CheckFailure):
                check.write_private_report(output, {"replacement": True})
            self.assertEqual(output.read_bytes(), before)


@unittest.skipUnless((OPENDOT / "opendot/connectors.py").is_file(),
                     "actual OpenDot source is not available; set OPENDOT_TEST_SOURCE")
class ActualOpenDotHubTests(unittest.TestCase):
    def test_real_hub_with_fake_sdk_transport_and_isolated_bootstrap(self):
        # A fresh subprocess gives actual OpenDot its own disposable SQLite/config
        # scope. Only SDK transport/session objects are replaced; MCPHub._open,
        # _load_tools, call, remove and the operator check all execute normally.
        code = r'''
import asyncio, contextlib, importlib.util, json, os, sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
spec = importlib.util.spec_from_file_location("operator_check", sys.argv[2])
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
calls = []
original_data_dir = Path(os.environ["DOT_DATA_DIR"])
target = check.validated_spec("https://gateway.invalid/mcp", 123)

@contextlib.asynccontextmanager
async def http_client(**kwargs):
    assert kwargs["headers"] == {"Authorization": "Bearer SENSITIVE_SENTINEL"}
    assert kwargs["auth"] is None
    yield object()

@contextlib.asynccontextmanager
async def http_transport(url, **kwargs):
    assert url == target["endpoint"]
    calls.append(["streamable_http", url])
    yield object(), object()

class Session:
    protocol_version = "2025-11-25"

    def __init__(self, read, write, *, client_info):
        assert client_info.name == "OpenDot"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def initialize(self):
        calls.append(["initialize"])
        if sys.argv[3] == "failure":
            raise RuntimeError("SENSITIVE_SENTINEL")
        return SimpleNamespace(server_info=SimpleNamespace(name="fixture", version="1"))

    async def list_tools(self, **kwargs):
        calls.append(["list_tools"])
        tools = [SimpleNamespace(name=name, title=name, description="SENSITIVE_SENTINEL",
                                 annotations=None, input_schema={"type": "object"})
                 for name in ("health", "memory_get", "exec_run", "memory_add")]
        return SimpleNamespace(tools=tools, next_cursor=None)

    async def call_tool(self, name, args):
        from opendot.config import settings
        from opendot.db import db
        assert settings.DATA_DIR != original_data_dir
        assert settings.DATA_DIR.name.startswith("opendot-mcp-check-")
        assert db.q("SELECT id FROM agents") == []
        assert not (settings.DATA_DIR / "connectors.json").exists()
        calls.append([name, args])
        if name == "health":
            assert args == {}
            payload = {"ok": True, "private_server_detail": "SENSITIVE_SENTINEL"}
        elif name == "memory_get":
            assert args == {"memory_id": 123}
            payload = {"result": {"id": 123, "source": check.NOTE_SOURCE,
                                  "sha256": check.SERVER_SHA256, **check.EXPECTED_NOTE}}
        else:
            raise AssertionError("forbidden tool call")
        return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(payload))],
                               is_error=False)

with patch("mcp.shared._httpx_utils.create_mcp_http_client", http_client), \
     patch("mcp.client.streamable_http.streamable_http_client", http_transport), \
     patch("mcp.ClientSession", Session):
    report = check.run_isolated(Path(sys.argv[1]), check.EXPECTED_NOTE,
                                {"Authorization": "Bearer SENSITIVE_SENTINEL"}, target)
from opendot.config import settings
assert not settings.DATA_DIR.exists()
assert Path(os.environ["DOT_DATA_DIR"]) == original_data_dir
assert list(original_data_dir.iterdir()) == []
assert "opendot.runtime" not in sys.modules and "opendot.llm" not in sys.modules
assert "SENSITIVE_SENTINEL" not in json.dumps(report)
print(json.dumps({"report": report, "calls": calls}))
'''
        for mode in ("success", "failure"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                env = dict(os.environ, DOT_DATA_DIR=temporary)
                result = subprocess.run([sys.executable, "-c", code, str(OPENDOT), str(PATH), mode],
                                        capture_output=True, text=True, timeout=20,
                                        env=env, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                payload = json.loads(result.stdout)
                if mode == "success":
                    self.assertTrue(payload["report"]["ok"])
                    self.assertEqual(payload["calls"], [["streamable_http", TEST_ENDPOINT],
                                                      ["initialize"], ["list_tools"],
                                                      ["health", {}],
                                                      ["memory_get", {"memory_id": TEST_MEMORY_ID}]])
                    self.assertEqual(payload["report"]["connection"]["protocol_version"],
                                     "2025-11-25")
                else:
                    self.assertFalse(payload["report"]["ok"])
                    self.assertEqual(payload["report"]["tool_calls"], [])
                    self.assertEqual(payload["report"]["error_code"], "mcp_connection_not_ready")
                self.assertNotIn("exec_run", json.dumps(payload))
                self.assertNotIn("SENSITIVE_SENTINEL", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
