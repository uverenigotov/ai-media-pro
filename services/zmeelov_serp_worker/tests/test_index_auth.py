import json

import pytest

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


@pytest.fixture(autouse=True)
def configured_keys(monkeypatch):
    monkeypatch.setenv("ZMELOV_YC_INVOKE_API_KEY", INVOKE_KEY)
    monkeypatch.setenv("ZMELOV_MANUAL_PUBLISH_KEY", MANUAL_KEY)
    monkeypatch.setenv("ZMELOV_NEWS_GITHUB_TOKEN", "github-test-token")


def test_http_health_without_key_is_401():
    response = index.handler(http_event({"action": "health"}))
    assert response["statusCode"] == 401
    assert response_body(response)["reason"] == "authorization_header_missing"


def test_http_health_with_wrong_key_is_401():
    response = index.handler(http_event(
        {"action": "health"}, {"Authorization": "Api-Key wrong"}
    ))
    assert response["statusCode"] == 401
    assert response_body(response)["reason"] == "unauthorized"


def test_http_health_with_correct_key_is_200_and_reports_presence_only():
    response = index.handler(http_event(
        {"action": "health"}, {"Authorization": f"Api-Key {INVOKE_KEY}"}
    ))
    body = response_body(response)
    assert response["statusCode"] == 200
    assert body["status"] == "ok"
    assert body["checks"]["invoke_api_key_configured"] is True
    assert body["checks"]["manual_publish_key_configured"] is True
    assert body["checks"]["news_github_token_configured"] is True
    assert INVOKE_KEY not in response["body"]
    assert MANUAL_KEY not in response["body"]


def test_http_health_accepts_lowercase_header_and_prefix():
    response = index.handler(http_event(
        {"action": "health"}, {"authorization": f"api-key {INVOKE_KEY}"}
    ))
    assert response["statusCode"] == 200


def test_http_health_reports_missing_server_secret_as_503(monkeypatch):
    monkeypatch.delenv("ZMELOV_YC_INVOKE_API_KEY")
    response = index.handler(http_event(
        {"action": "health"}, {"Authorization": f"Api-Key {INVOKE_KEY}"}
    ))
    assert response["statusCode"] == 503
    assert response_body(response)["reason"] == "authorization_not_configured"


def test_news_requires_manual_key():
    response = index.handler(http_event(
        {"action": "news_list"}, {"Authorization": f"Api-Key {INVOKE_KEY}"}
    ))
    assert response["statusCode"] == 403
    assert response_body(response)["reason"] == "manual_authorization_required"


def test_news_list_with_both_keys_is_allowed(monkeypatch):
    from serp_monitor import news_management
    monkeypatch.setattr(news_management, "list_news", lambda token: {"status": "ok", "items": []})
    response = index.handler(http_event(
        {"action": "news_list"}, {
            "Authorization": f"Api-Key {INVOKE_KEY}",
            "X-Zmeelov-Manual-Key": MANUAL_KEY,
        }
    ))
    assert response["statusCode"] == 200
    assert response_body(response) == {"status": "ok", "items": []}


def test_news_accepts_multivalue_gateway_headers(monkeypatch):
    from serp_monitor import news_management
    monkeypatch.setattr(news_management, "list_news", lambda token: {"status": "ok", "items": []})
    response = index.handler(http_event(
        {"action": "news_list"}, {}, multiValueHeaders={
            "Authorization": [f"Api-Key {INVOKE_KEY}"],
            "X-Zmeelov-Manual-Key": [MANUAL_KEY],
        }
    ))
    assert response["statusCode"] == 200


def test_direct_health_is_safe_and_does_not_require_http_key():
    response = index.handler({"action": "health"})
    assert response["statusCode"] == 200
    assert response_body(response)["publishing_enabled"] is False


def test_direct_timer_event_is_delegated_without_running_real_scheduler(monkeypatch):
    monkeypatch.setattr(index, "scheduler_handler", lambda event, context: {"status": "timer_test"})
    assert index.handler({"source": "timer"}) == {"status": "timer_test"}


def test_invalid_http_json_returns_400():
    response = index.handler({"headers": {}, "body": "{"})
    assert response["statusCode"] == 400
    assert response_body(response)["reason"] == "invalid_json"
