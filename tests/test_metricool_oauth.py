"""Offline tests for Metricool OAuth 2.1 / PKCE flow."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from publishing import metricool_oauth as oauth


class MetricoolOAuthTests(unittest.TestCase):
    def metadata(self):
        return (
            {
                "resource": oauth.RESOURCE,
                "authorization_servers": ["https://ai.metricool.com"],
            },
            {
                "issuer": "https://ai.metricool.com",
                "authorization_endpoint": "https://app.metricool.com/oauth/authorize",
                "token_endpoint": "https://app.metricool.com/oauth/token",
                "registration_endpoint": "https://app.metricool.com/oauth/register",
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
            },
        )

    @patch.object(oauth, "_request_json")
    @patch.object(oauth, "_metadata")
    def test_begin_authorization_registers_public_client_and_pkce(self, metadata, request):
        metadata.return_value = self.metadata()
        request.return_value = {"client_id": "public-client-123"}
        url, pending = oauth.begin_authorization("http://localhost:8501/?oauth_provider=metricool")
        query = parse_qs(urlparse(url).query)
        self.assertEqual(query["client_id"], ["public-client-123"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["scope"], [oauth.SCOPE])
        self.assertEqual(query["resource"], [oauth.RESOURCE])
        self.assertEqual(query["state"], [pending["state"]])
        self.assertTrue(pending["code_verifier"])
        registration = request.call_args.kwargs["payload"]
        self.assertEqual(registration["token_endpoint_auth_method"], "none")
        self.assertEqual(registration["redirect_uris"], ["http://localhost:8501/?oauth_provider=metricool"])


    @patch.object(oauth, "_request_json")
    @patch.object(oauth, "_metadata")
    def test_default_authorization_uses_hosted_streamlit_callback(self, metadata, request):
        metadata.return_value = self.metadata()
        request.return_value = {"client_id": "hosted-public-client"}
        url, pending = oauth.begin_authorization()
        query = parse_qs(urlparse(url).query)
        self.assertEqual(
            query["redirect_uri"],
            ["https://ai-media-pro-integrated-publishing.streamlit.app/?oauth_provider=metricool"],
        )
        self.assertTrue(pending["state"])

    @patch.object(oauth, "_request_json")
    @patch.object(oauth, "_metadata")
    def test_rejects_non_local_redirect_uri(self, metadata, request):
        metadata.return_value = self.metadata()
        with self.assertRaisesRegex(oauth.MetricoolOAuthError, "localhost"):
            oauth.begin_authorization("https://example.com/callback")
        request.assert_not_called()

    def test_rejects_state_mismatch_before_token_exchange(self):
        pending = {
            "state": "expected",
            "created_at": "2000000000",
            "client_id": "client",
            "redirect_uri": "http://localhost:8501/?oauth_provider=metricool",
            "code_verifier": "verifier",
        }
        with patch.object(oauth, "_metadata") as metadata:
            with self.assertRaisesRegex(oauth.MetricoolOAuthError, "state"):
                oauth.finish_authorization("code", "attacker-state", pending)
            metadata.assert_not_called()

    @patch.object(oauth, "_request_json")
    @patch.object(oauth, "_metadata")
    def test_exchanges_code_with_verifier_and_resource(self, metadata, request):
        metadata.return_value = self.metadata()
        request.return_value = {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}
        pending = {
            "state": "state-123",
            "created_at": str(int(__import__("time").time())),
            "client_id": "public-client",
            "redirect_uri": "http://localhost:8501/?oauth_provider=metricool",
            "code_verifier": "pkce-verifier",
        }
        tokens = oauth.finish_authorization("authorization-code", "state-123", pending)
        form = request.call_args.kwargs["form"]
        self.assertEqual(form["code_verifier"], "pkce-verifier")
        self.assertEqual(form["resource"], oauth.RESOURCE)
        self.assertEqual(tokens["access_token"], "access")
        self.assertEqual(tokens["refresh_token"], "refresh")

    def test_tokens_are_not_persisted_without_separate_encryption_key(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "tokens.enc"
            with patch.object(oauth, "_fernet", return_value=None):
                self.assertFalse(oauth.save_tokens({"access_token": "must-not-write"}, target))
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
