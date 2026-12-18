"""Synthetic-only tests for the administrative OpenDot native-vault importer.

Native integration tests use a sibling OpenDot checkout (or OPENDOT_TEST_SOURCE).
They require cryptography, already a Noosphere dependency, and never call a model.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cryptography.fernet import Fernet


SCRIPT = Path(__file__).resolve().parents[1] / "integrations" / "opendot" / "import_vault.py"
SPEC = importlib.util.spec_from_file_location("opendot_vault_import", SCRIPT)
importer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(importer)
NATIVE_SOURCE = Path(os.environ.get("OPENDOT_TEST_SOURCE", str(SCRIPT.parents[3] / "OpenDot")))


def document(rows=None):
    return {"schema_version": 1, "providers": rows or {
        "gemini": {"api_key": "SYNTHETIC_GEMINI_SECRET_123"},
        "openrouter": {"api_key": "SYNTHETIC_OPENROUTER_SECRET_456"},
    }}


class StagingGatekeeper:
    """Fault injection at the native vault_set/_vault_write transaction boundary."""
    def __init__(self, fail_on=None):
        self.disk = {"EXISTING": "SYNTHETIC_EXISTING"}
        self._vault_cache = dict(self.disk)
        self.fail_on = fail_on
        self.writes = 0

    def vault_all(self):
        return dict(self._vault_cache)

    def _vault_write(self, values):
        self.writes += 1
        self.disk = dict(values)
        self._vault_cache = dict(values)

    def vault_set(self, name, value):
        if name == self.fail_on:
            raise RuntimeError("SYNTHETIC_SECRET_MUST_NOT_BE_PRINTED")
        updated = self.vault_all()
        updated[name] = value
        self._vault_write(updated)


class SchemaAndTransactionTests(unittest.TestCase):
    def test_exact_17_names_and_uppercase_vault_labels(self):
        rows = {slug: {"api_key": "SYNTHETIC_" + slug} for slug in importer.PROVIDERS}
        values = importer._parse(json.dumps(document(rows)).encode())
        self.assertEqual(len(values), 17)
        self.assertEqual(set(values), {"LLM_" + slug.upper() for slug in importer.PROVIDERS})
        self.assertIn("LLM_SEA_LION", values)

    def test_duplicates_unknown_empty_and_oversize_are_rejected(self):
        bad = [
            b'{"schema_version":1,"schema_version":1,"providers":{}}',
            b'{"schema_version":1,"providers":{"gemini":{"api_key":"x","api_key":"y"}}}',
            b'{"schema_version":1,"providers":{"gemini":{"api_key":"x"},"gemini":{"api_key":"y"}}}',
            json.dumps(document({"not_a_provider": {"api_key": "secret"}})).encode(),
            json.dumps(document({"gemini": {"api_key": ""}})).encode(),
            json.dumps(document({"gemini": {"api_key": "with whitespace"}})).encode(),
            json.dumps(document({"gemini": {"api_key": "x" * (importer.MAX_KEY_BYTES + 1)}})).encode(),
            json.dumps(document({"gemini": {"api_key": "same"}, "cohere": {"api_key": "same"}})).encode(),
            json.dumps({"schema_version": True, "providers": {"gemini": {"api_key": "x"}}}).encode(),
            b" ", b"x" * (importer.MAX_INPUT_BYTES + 1), b"\xff", b"{}",
        ]
        for raw in bad:
            with self.subTest(case=bad.index(raw)), self.assertRaises(importer.ImportFailure):
                importer._parse(raw)

    def test_metadata_cannot_store_arbitrary_text_or_credentials(self):
        safe = document({"gemini": {"api_key": "SYNTHETIC_VALID", "metadata": {
            "source": "motes acces", "source_sheet": "apis", "source_row": 2}}})
        self.assertEqual(importer._parse(json.dumps(safe).encode()), {"LLM_GEMINI": "SYNTHETIC_VALID"})
        for metadata in ({"token": "SYNTHETIC_HIDDEN"}, {"source": "SYNTHETIC_HIDDEN"},
                         {"source_row": True}, {"source_sheet": "SYNTHETIC_HIDDEN"}):
            safe["providers"]["gemini"]["metadata"] = metadata
            with self.assertRaises(importer.ImportFailure):
                importer._parse(json.dumps(safe).encode())

    def test_batch_uses_one_native_write_and_preserves_existing_entries(self):
        gate = StagingGatekeeper()
        result = importer._commit_with_gatekeeper(gate, {"LLM_GEMINI": "one", "LLM_COHERE": "two"})
        self.assertEqual(gate.writes, 1)
        self.assertEqual(gate.disk, {"EXISTING": "SYNTHETIC_EXISTING", "LLM_GEMINI": "one", "LLM_COHERE": "two"})
        self.assertEqual(result["present_count"], 2)

    def test_failure_after_first_vault_set_does_not_publish_partial_batch(self):
        gate = StagingGatekeeper(fail_on="LLM_COHERE")
        before = dict(gate.disk)
        with self.assertRaises(RuntimeError):
            importer._commit_with_gatekeeper(gate, {"LLM_GEMINI": "one", "LLM_COHERE": "two"})
        self.assertEqual(gate.disk, before)
        self.assertEqual(gate.vault_all(), before)
        self.assertEqual(gate.writes, 0)
        gate.vault_set("RECOVERY", "synthetic")
        self.assertEqual(gate.writes, 1)

    def test_cli_never_echoes_third_party_exception_secrets(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(importer, "import_file", side_effect=RuntimeError("SYNTHETIC_LEAK")), \
                mock.patch("sys.stdout", stdout), mock.patch("sys.stderr", stderr):
            status = importer.main(["--opendot-source", "src", "--data-dir", "data", "--input", "input"])
        self.assertEqual(status, 1)
        self.assertNotIn("SYNTHETIC_LEAK", stdout.getvalue() + stderr.getvalue())
        self.assertEqual(json.loads(stderr.getvalue()), {"ok": False, "error_code": "vault_import_failed"})


@unittest.skipUnless((NATIVE_SOURCE / "opendot" / "gatekeeper.py").is_file(),
                     "A real OpenDot checkout is required for native vault integration tests")
class NativeVaultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="noosphere-vault-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "admin-vault"
        self.inbox = self.root / "private-input"
        self.data.mkdir(mode=0o700)
        self.inbox.mkdir(mode=0o700)
        self.input = self.inbox / "providers.json"
        self.write_input(document())

    def write_input(self, payload):
        self.input.write_text(json.dumps(payload))
        self.input.chmod(0o600)

    def run_import(self, **kwargs):
        return importer.import_file(opendot_source=kwargs.pop("opendot_source", NATIVE_SOURCE),
                                    data_dir=self.data, input_path=self.input, **kwargs)

    def decrypt(self):
        key = (self.data / "vault.key").read_bytes().strip()
        return json.loads(Fernet(key).decrypt((self.data / "vault.enc").read_bytes()))

    def test_native_round_trip_encrypts_only_keys_and_returns_redacted_receipt(self):
        result = self.run_import()
        expected = {"LLM_GEMINI": "SYNTHETIC_GEMINI_SECRET_123", "LLM_OPENROUTER": "SYNTHETIC_OPENROUTER_SECRET_456"}
        self.assertEqual(self.decrypt(), expected)
        self.assertEqual(result, {"ok": True, "imported_count": 2, "present_count": 2,
                                  "labels": sorted(expected), "input_deleted": False})
        self.assertEqual({p.name for p in self.data.iterdir()}, {"vault.enc", "vault.key"})
        for path in self.data.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            for value in expected.values():
                self.assertNotIn(value.encode(), path.read_bytes())
        self.assertTrue(self.input.exists())
        self.assertNotIn("SYNTHETIC_", json.dumps(result))

    def test_existing_vault_is_preserved_and_update_is_atomic(self):
        self.run_import()
        key_before = (self.data / "vault.key").read_bytes()
        self.write_input(document({"gemini": {"api_key": "SYNTHETIC_REPLACEMENT"}}))
        self.run_import()
        self.assertEqual((self.data / "vault.key").read_bytes(), key_before)
        self.assertEqual(self.decrypt(), {"LLM_GEMINI": "SYNTHETIC_REPLACEMENT", "LLM_OPENROUTER": "SYNTHETIC_OPENROUTER_SECRET_456"})
        before = {p.name: p.read_bytes() for p in self.data.iterdir()}
        self.write_input(document({"gemini": {"api_key": "SYNTHETIC_WONT_COMMIT"}, "unknown": {"api_key": "no"}}))
        with self.assertRaises(importer.ImportFailure):
            self.run_import(delete_input=True)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.data.iterdir()})
        self.assertTrue(self.input.exists())

    def test_delete_is_explicit_and_only_after_success(self):
        result = self.run_import(delete_input=True)
        self.assertTrue(result["input_deleted"])
        self.assertFalse(self.input.exists())
        self.assertEqual(len(self.decrypt()), 2)

    def test_input_replacement_during_import_is_not_deleted(self):
        real_run = subprocess.run

        def replace_input(*args, **kwargs):
            result = real_run(*args, **kwargs)
            replacement = self.inbox / "replacement.json"
            replacement.write_text('{"synthetic":"new owner input"}')
            replacement.chmod(0o600)
            replacement.replace(self.input)
            return result

        with mock.patch.object(importer.subprocess, "run", side_effect=replace_input):
            receipt = self.run_import(delete_input=True)
        self.assertTrue(receipt["ok"])
        self.assertFalse(receipt["input_deleted"])
        self.assertEqual(receipt["input_delete_status"], "retained_changed_input")
        self.assertEqual(json.loads(self.input.read_text()), {"synthetic": "new owner input"})

    def test_worker_does_not_inherit_credential_environment(self):
        real_run = subprocess.run
        seen = []

        def observe_worker(*args, **kwargs):
            seen.append(kwargs["env"])
            return real_run(*args, **kwargs)

        with mock.patch.dict(os.environ, {"LLM_API_KEY": "SYNTHETIC_AMBIENT_SECRET", "GOOGLE_APPLICATION_CREDENTIALS": "private.json"}), \
                mock.patch.object(importer.subprocess, "run", side_effect=observe_worker):
            self.run_import()
        self.assertEqual(len(seen), 1)
        self.assertNotIn("LLM_API_KEY", seen[0])
        self.assertNotIn("GOOGLE_APPLICATION_CREDENTIALS", seen[0])
        self.assertNotIn("SYNTHETIC_AMBIENT_SECRET", json.dumps(seen))

    def test_unsafe_input_permissions_and_hardlinks_are_rejected(self):
        self.input.chmod(0o644)
        with self.assertRaises(importer.ImportFailure):
            self.run_import()
        self.input.chmod(0o600)
        self.inbox.chmod(0o755)
        with self.assertRaises(importer.ImportFailure):
            self.run_import()
        self.inbox.chmod(0o700)
        os.link(self.input, self.inbox / "second-link")
        with self.assertRaises(importer.ImportFailure):
            self.run_import()
        self.assertEqual(list(self.data.iterdir()), [])

    def test_symlink_input_ancestor_or_vault_is_rejected(self):
        real = self.input.with_name("actual.json")
        self.input.rename(real)
        self.input.symlink_to(real)
        with self.assertRaises(importer.ImportFailure):
            self.run_import()
        self.input.unlink()
        real.rename(self.input)
        alias = self.root / "inbox-link"
        alias.symlink_to(self.inbox, target_is_directory=True)
        with self.assertRaises(importer.ImportFailure):
            importer.import_file(opendot_source=NATIVE_SOURCE, data_dir=self.data, input_path=alias / self.input.name)
        (self.data / "vault.key").symlink_to(self.input)
        with self.assertRaises(importer.ImportFailure):
            self.run_import()

    def test_live_or_legacy_target_and_git_storage_are_rejected(self):
        for marker in ("dot.db", "vault.json", "vault.tmp"):
            path = self.data / marker
            path.write_text("synthetic")
            path.chmod(0o600)
            with self.assertRaises(importer.ImportFailure):
                self.run_import()
            path.unlink()
        (self.root / ".git").mkdir()
        with self.assertRaises(importer.ImportFailure):
            self.run_import()

    def test_source_dotenv_is_rejected_without_loading_credentials(self):
        source = self.root / "clean-source"
        (source / "opendot").mkdir(parents=True, mode=0o700)
        for name in importer.SOURCE_FILES:
            shutil.copyfile(NATIVE_SOURCE / "opendot" / name, source / "opendot" / name)
        (source / ".env").write_text("LLM_API_KEY=SYNTHETIC_SOURCE_SECRET")
        with self.assertRaises(importer.ImportFailure):
            self.run_import(opendot_source=source)
        self.assertEqual(list(self.data.iterdir()), [])

    def test_corrupt_native_vault_fails_without_losing_existing_ciphertext(self):
        self.run_import()
        ciphertext = self.data / "vault.enc"
        ciphertext.write_bytes(b"corrupt-ciphertext")
        before = {p.name: p.read_bytes() for p in self.data.iterdir()}
        with self.assertRaises(importer.ImportFailure):
            self.run_import(delete_input=True)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.data.iterdir()})
        self.assertTrue(self.input.exists())


if __name__ == "__main__":
    unittest.main()
