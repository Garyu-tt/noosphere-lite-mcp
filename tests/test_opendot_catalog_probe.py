"""Read-only preflight must never expose credentials or initiate generation."""
import importlib.util
import io
import json
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

PATH = Path(__file__).resolve().parents[1] / "integrations/opendot/probe_catalogs.py"
SPEC = importlib.util.spec_from_file_location("opendot_catalog_probe", PATH)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class Response(io.BytesIO):
    status = 200


class ReadOnlyProbeTests(unittest.TestCase):
    def test_unknown_url_is_rejected_before_io(self):
        with patch.object(probe.urllib.request, "build_opener") as network:
            with self.assertRaises(ValueError):
                probe.get_json("https://attacker.invalid/collect", "SENSITIVE_SENTINEL", "bearer")
            network.assert_not_called()

    def test_auth_request_is_bounded_get_without_body(self):
        with patch.object(probe.urllib.request, "build_opener") as network:
            network.return_value.open.return_value = Response(b'{"data": []}')
            probe.get_json(probe.ENDPOINTS["openrouter"][1][1], "SENSITIVE_SENTINEL", "bearer")
            request = network.return_value.open.call_args.args[0]
            self.assertEqual(request.method, "GET")
            self.assertIsNone(request.data)
            self.assertEqual(request.get_header("Authorization"), "Bearer SENSITIVE_SENTINEL")
            self.assertEqual(network.return_value.open.call_count, 1)

    def test_public_catalog_never_receives_key(self):
        with patch.object(probe.urllib.request, "build_opener") as network:
            network.return_value.open.return_value = Response(b'{"data": []}')
            probe.get_json(probe.ENDPOINTS["kilo"][0][1], "SENSITIVE_SENTINEL", "public")
            request = network.return_value.open.call_args.args[0]
            self.assertNotIn("SENSITIVE_SENTINEL", repr(request.header_items()))

    def test_no_retry_or_error_body_disclosure(self):
        secret = "SENSITIVE_SENTINEL"
        with patch.object(probe.urllib.request, "build_opener") as network:
            network.return_value.open.side_effect = urllib.error.HTTPError(
                probe.ENDPOINTS["openrouter"][1][1], 429, secret, {}, io.BytesIO(secret.encode()))
            status, body = probe.get_json(probe.ENDPOINTS["openrouter"][1][1], secret, "bearer")
            self.assertEqual(status["status"], "rate_limited_no_retry")
            self.assertIsNone(body)
            self.assertNotIn(secret, json.dumps(status))
            self.assertEqual(network.return_value.open.call_count, 1)

    def test_redirect_cannot_forward_authorization(self):
        self.assertIsNone(probe.NoRedirect().redirect_request(
            None, None, 307, "redirect", {}, "https://attacker.invalid"))

    def test_catalogue_success_does_not_imply_auth_for_public_endpoint(self):
        with patch.object(probe, "get_json", return_value=(
                {"status": "json_received", "http_status": 200},
                {"data": [{"id": "vendor/synthetic:free", "pricing": {"prompt": "0", "completion": "0"}}]})):
            result = probe.probe("kilo", "SENSITIVE_SENTINEL")
            self.assertFalse(result["checks"][0]["auth_proven"])
            self.assertFalse(result["inference_tested"])
            self.assertFalse(result["inference_enabled"])

    def test_numeric_metadata_excludes_account_identity_strings(self):
        self.assertIsNone(probe.numeric_tree("SENSITIVE_SENTINEL"))
        self.assertEqual(probe.numeric_tree({"limit": "0", "owner": "SENSITIVE_SENTINEL"}),
                         {"limit": "0", "owner": None})

    def test_aihubmix_model_id_schema_is_not_silently_discarded(self):
        models, valid = probe.catalogue({"success": True, "data": [{
            "model_id": "synthetic-free", "model_name": "Display label",
            "max_output": 128, "pricing": {"input": "0", "output": "0"}}]})
        self.assertTrue(valid)
        self.assertEqual(models[0]["id"], "synthetic-free")
        self.assertEqual(models[0]["max_output"], 128)
        self.assertTrue(probe.zero_candidate(models[0]))

    def test_pollinations_paid_capable_key_is_visible_without_identity(self):
        with patch.object(probe, "get_json", side_effect=[
                ({"http_status": 200}, []),
                ({"http_status": 200}, {"valid": True, "questPollenOnly": False,
                                       "name": "SENSITIVE_SENTINEL", "userId": "PRIVATE_ACCOUNT"})]):
            result = probe.probe("pollinations", "SENSITIVE_SENTINEL")
        metadata = result["checks"][1]["account_policy_metadata"]
        self.assertIs(metadata["questPollenOnly"], False)
        self.assertIs(metadata["valid"], True)
        self.assertNotIn("SENSITIVE_SENTINEL", json.dumps(result))
        self.assertNotIn("PRIVATE_ACCOUNT", json.dumps(result))

    def test_routeway_balance_proves_only_auth_and_excludes_other_fields(self):
        with patch.object(probe, "get_json", side_effect=[
                ({"http_status": 200}, []),
                ({"http_status": 200}, {"balance": 0, "api_key": "SENSITIVE_SENTINEL"})]):
            result = probe.probe("routeway", "SENSITIVE_SENTINEL")
        self.assertTrue(result["checks"][1]["auth_proven"])
        self.assertEqual(result["checks"][1]["account_policy_metadata"], {"balance_usd": 0})
        self.assertFalse(result["inference_tested"])
        self.assertFalse(result["inference_enabled"])
        self.assertNotIn("SENSITIVE_SENTINEL", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
