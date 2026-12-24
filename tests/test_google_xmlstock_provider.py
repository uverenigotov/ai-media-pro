from __future__ import annotations

import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from serp_monitor import serp_providers


class GoogleXmlstockProviderTests(unittest.TestCase):
    def test_google_request_uses_shared_credentials_and_target_parameters(self):
        payload = {
            "_http_status": 200,
            "query": "ремонт телевизоров",
            "date": "20261224T171000",
            "results": [
                {
                    "contenttype": "organic",
                    "url": "https://example.ru/service",
                    "title": "Ремонт телевизоров",
                    "snippet": "Описание результата",
                    "position": 1,
                }
            ],
        }
        with patch.object(serp_providers, "_http_json", return_value=payload) as request:
            result = serp_providers.fetch_google_xmlstock(
                query="ремонт телевизоров",
                region_id="225",
                location_name="Россия",
                user_id="test-user",
                api_key="test-key",
                language="ru-RU",
                device="mobile",
            )

        url = request.call_args.args[0]
        self.assertEqual(urlsplit(url).path, "/google/json/")
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params["user"], ["test-user"])
        self.assertEqual(params["key"], ["test-key"])
        self.assertEqual(params["query"], ["ремонт телевизоров"])
        self.assertEqual(params["lr"], ["225"])
        self.assertEqual(params["hl"], ["ru"])
        self.assertEqual(params["device"], ["mobile"])
        self.assertEqual(result["provider"], "xmlstock_google")
        self.assertEqual(result["organic"][0]["domain"], "example.ru")
        self.assertEqual(result["organic"][0]["position"], 1)

    def test_missing_shared_credentials_stops_before_http(self):
        with patch.object(serp_providers, "_http_json") as request:
            with self.assertRaises(serp_providers.SerpProviderError):
                serp_providers.fetch_google_xmlstock(
                    query="test",
                    region_id="",
                    location_name="",
                    user_id="",
                    api_key="",
                )
        request.assert_not_called()

    def test_google_provider_is_xmlstock_only(self):
        self.assertEqual(serp_providers.get_google_provider_name({}), "xmlstock")
        self.assertEqual(
            serp_providers.get_google_provider_name({"GOOGLE_SERP_PROVIDER": "xmlstock"}),
            "xmlstock",
        )
        with self.assertRaises(serp_providers.SerpProviderError):
            serp_providers.get_google_provider_name({"GOOGLE_SERP_PROVIDER": "serper"})

    def test_google_target_routes_to_xmlstock(self):
        target = {
            "search_engine": "google",
            "keyword": "ремонт телевизоров",
            "provider_region_id": "225",
            "location_name": "Россия",
            "language": "ru",
        }
        with patch.object(
            serp_providers, "fetch_google_xmlstock",
            return_value={"provider": "xmlstock_google", "organic": []},
        ) as fetch:
            result = serp_providers.fetch_target_serp(
                target,
                {"XMLSTOCK_USER_ID": "user", "XMLSTOCK_API_KEY": "key"},
            )
        self.assertEqual(result["provider"], "xmlstock_google")
        self.assertEqual(fetch.call_args.kwargs["region_id"], "225")
        self.assertEqual(fetch.call_args.kwargs["user_id"], "user")


if __name__ == "__main__":
    unittest.main()
