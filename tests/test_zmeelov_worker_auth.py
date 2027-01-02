import json
import os
import unittest
from unittest.mock import patch

from services.zmeelov_serp_worker import index

INVOKE_KEY = "local-test-invoke-key"
MANUAL_KEY = "local-test-manual-key"


def http_event(payload, headers=None, **extra):
    return {
        "httpMethod": "POST",
        "headers": headers or {},
        "body": json.dumps(payload),
        "isBase64Encoded": False,
        **extra,
    }


def response_body(response):
    return json.loads(response["body"])


class ZmeelovWorkerAuthTests(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict(os.environ, {
            "ZMELOV_YC_INVOKE_API_KEY": INVOKE_KEY,
            "ZMELOV_MANUAL_PUBLISH_KEY": MANUAL_KEY,
            "ZMELOV_NEWS_GITHUB_TOKEN": "github-test-token",
        })
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()

    def test_http_health_without_key_is_401(self):
        response = index.handler(http_event({"action": "health"}))
        self.assertEqual(response["statusCode"], 401)
        self.assertEqual(response_body(response)["reason"], "authorization_header_missing")

    def test_http_health_with_wrong_key_is_401(self):
        response = index.handler(http_event(
            {"action": "health"}, {"Authorization": "Api-Key wrong"}
        ))
        self.assertEqual(response["statusCode"], 401)
        self.assertEqual(response_body(response)["reason"], "unauthorized")

    def test_http_health_with_correct_key_is_200_and_reports_presence_only(self):
        response = index.handler(http_event(
            {"action": "health"}, {"Authorization": f"Api-Key {INVOKE_KEY}"}
        ))
        body = response_body(response)
        self.assertEqual(response["statusCode"], 200)
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["checks"]["invoke_api_key_configured"])
        self.assertTrue(body["checks"]["manual_publish_key_configured"])
        self.assertTrue(body["checks"]["news_github_token_configured"])
        self.assertNotIn(INVOKE_KEY, response["body"])
        self.assertNotIn(MANUAL_KEY, response["body"])

    def test_http_health_accepts_lowercase_header_and_prefix(self):
        response = index.handler(http_event(
            {"action": "health"}, {"authorization": f"api-key {INVOKE_KEY}"}
        ))
        self.assertEqual(response["statusCode"], 200)

    def test_http_health_reports_missing_server_secret_as_503(self):
        with patch.dict(os.environ, {"ZMELOV_YC_INVOKE_API_KEY": ""}):
            response = index.handler(http_event(
                {"action": "health"}, {"Authorization": f"Api-Key {INVOKE_KEY}"}
            ))
        self.assertEqual(response["statusCode"], 503)
        self.assertEqual(response_body(response)["reason"], "authorization_not_configured")

    def test_news_requires_manual_key(self):
        response = index.handler(http_event(
            {"action": "news_list"}, {"Authorization": f"Api-Key {INVOKE_KEY}"}
        ))
        self.assertEqual(response["statusCode"], 403)
        self.assertEqual(response_body(response)["reason"], "manual_authorization_required")

    def test_news_list_with_both_keys_is_allowed(self):
        from serp_monitor import news_management
        with patch.object(news_management, "list_news", return_value={"status": "ok", "items": []}):
            response = index.handler(http_event(
                {"action": "news_list"}, {
                    "Authorization": f"Api-Key {INVOKE_KEY}",
                    "X-Zmeelov-Manual-Key": MANUAL_KEY,
                }
            ))
        self.assertEqual(response["statusCode"], 200)
        self.assertEqual(response_body(response), {"status": "ok", "items": []})

    def test_news_accepts_multivalue_gateway_headers(self):
        from serp_monitor import news_management
        with patch.object(news_management, "list_news", return_value={"status": "ok", "items": []}):
            response = index.handler(http_event(
                {"action": "news_list"}, {}, multiValueHeaders={
                    "Authorization": [f"Api-Key {INVOKE_KEY}"],
                    "X-Zmeelov-Manual-Key": [MANUAL_KEY],
                }
            ))
        self.assertEqual(response["statusCode"], 200)

    def test_http_health_accepts_raw_invoke_key_without_scheme(self):
        response = index.handler(http_event(
            {"action": "health"}, {"Authorization": INVOKE_KEY}
        ))
        self.assertEqual(response["statusCode"], 200)

    def test_news_list_accepts_both_keys_in_raw_or_prefixed_form(self):
        from serp_monitor import news_management
        with patch.object(news_management, "list_news", return_value={"status": "ok", "items": []}):
            response = index.handler(http_event(
                {"action": "news_list"}, {
                    "Authorization": INVOKE_KEY,
                    "X-Zmeelov-Manual-Key": f"Api-Key {MANUAL_KEY}",
                }
            ))
        self.assertEqual(response["statusCode"], 200)
        self.assertEqual(response_body(response), {"status": "ok", "items": []})

    def test_http_wrapper_accepts_object_body_and_still_authorizes(self):
        response = index.handler({
            "httpMethod": "POST",
            "headers": {"Authorization": INVOKE_KEY},
            "body": {"action": "health"},
            "isBase64Encoded": False,
        })
        self.assertEqual(response["statusCode"], 200)
        self.assertEqual(response_body(response)["status"], "ok")

    def test_http_wrapper_with_object_body_without_key_is_401(self):
        response = index.handler({
            "httpMethod": "POST",
            "headers": {},
            "body": {"action": "health"},
            "isBase64Encoded": False,
        })
        self.assertEqual(response["statusCode"], 401)

    def test_streamlit_editor_request_normalizes_both_keys_and_json(self):
        import io
        from serp_monitor.scheduler_ui import _news_editor_request

        captured = {}
        class FakeResponse:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, limit=-1):
                return b'{"status":"ok"}'

        def fake_urlopen(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse()

        payload = {"action": "news_list", "label": "Проверка кавычек"}
        with patch("serp_monitor.scheduler_ui.urllib.request.urlopen", side_effect=fake_urlopen):
            result = _news_editor_request(
                "https://example.test/worker",
                f"Api-Key {INVOKE_KEY}",
                f"Api-Key {MANUAL_KEY}",
                payload,
            )

        request = captured["request"]
        headers = {key.lower(): value for key, value in request.header_items()}
        self.assertEqual(result["status"], "ok")
        self.assertEqual(headers["authorization"], f"Api-Key {INVOKE_KEY}")
        self.assertEqual(headers["x-zmeelov-manual-key"], MANUAL_KEY)
        self.assertEqual(json.loads(request.data.decode("utf-8")), payload)
        self.assertEqual(captured["timeout"], 90)

    def test_direct_health_is_safe_and_does_not_require_http_key(self):
        response = index.handler({"action": "health"})
        self.assertEqual(response["statusCode"], 200)
        self.assertFalse(response_body(response)["publishing_enabled"])

    def test_direct_timer_event_is_delegated_without_running_real_scheduler(self):
        with patch.object(index, "scheduler_handler", return_value={"status": "timer_test"}):
            self.assertEqual(index.handler({"source": "timer"}), {"status": "timer_test"})

    def test_invalid_http_json_returns_400(self):
        response = index.handler({"headers": {}, "body": "{"})
        self.assertEqual(response["statusCode"], 400)
        self.assertEqual(response_body(response)["reason"], "invalid_json")


if __name__ == "__main__":
    unittest.main()
