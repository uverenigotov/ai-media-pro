from __future__ import annotations

import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from serp_monitor.serp_providers import (
    SerpProviderError,
    fetch_google_xmlstock,
    get_google_provider_name,
)
from serp_monitor.scheduler import scheduler_settings


class GoogleXmlstockProviderTests(unittest.TestCase):
    @patch("serp_monitor.serp_providers._http_json")
    def test_google_xmlstock_normalizes_organic_results_and_local_region(self, http_json):
        http_json.return_value = {
            "_http_status": 200,
            "query": "ремонт телевизоров",
            "date": "20261225T180000",
            "results": {
                "1": {
                    "contenttype": "organic",
                    "url": "https://www.example.ru/service",
                    "title": "Ремонт телевизоров",
                    "passage": "Описание страницы",
                },
                "2": {
                    "contenttype": "organic",
                    "url": "https://another.example.ru/",
                    "title": "Мастерская",
                    "snippet": "Второй результат",
                },
            },
        }

        result = fetch_google_xmlstock(
            query="ремонт телевизоров",
            region_id="",
            location_name="Армавир",
            user_id="test-user",
            api_key="test-key",
        )

        self.assertEqual(result["provider"], "xmlstock_google")
        self.assertEqual(result["region_id"], "10987")
        self.assertEqual(len(result["organic"]), 2)
        self.assertEqual(result["organic"][0]["domain"], "example.ru")
        self.assertEqual(result["organic"][0]["position"], 1)
        self.assertEqual(result["organic"][0]["snippet"], "Описание страницы")
        self.assertEqual(result["ads"], [])
        self.assertEqual(result["checked_at"], "2026-12-25T18:00:00")
        called_url = http_json.call_args.args[0]
        params = parse_qs(urlsplit(called_url).query)
        self.assertEqual(urlsplit(called_url).path, "/google/json/")
        self.assertEqual(params["user"], ["test-user"])
        self.assertEqual(params["key"], ["test-key"])
        self.assertEqual(params["lr"], ["10987"])
        self.assertEqual(params["device"], ["desktop"])
        self.assertEqual(params["hl"], ["ru"])
        self.assertEqual(params["ads"], ["0"])
        self.assertEqual(params["related"], ["0"])
        self.assertEqual(params["ai"], ["0"])

    @patch("serp_monitor.serp_providers._http_json")
    def test_google_xmlstock_parses_native_yandexsearch_response_shape(self, http_json):
        http_json.return_value = {
            "_http_status": 200,
            "yandexsearch": {
                "response": {
                    "results": {
                        "grouping": {
                            "group": [{
                                "doc": [
                                    {
                                        "contenttype": "organic",
                                        "url": "https://example.ru/page",
                                        "title": {"#text": "Заголовок страницы"},
                                        "passages": {"passage": [{"#text": "Первый фрагмент"}, {"#text": "Второй фрагмент"}]},
                                    }
                                ]
                            }]
                        }
                    }
                }
            },
        }
        result = fetch_google_xmlstock(
            query="запрос", region_id="225", location_name="Россия",
            user_id="user", api_key="key",
        )
        self.assertEqual(len(result["organic"]), 1)
        self.assertEqual(result["organic"][0]["title"], "Заголовок страницы")
        self.assertEqual(result["organic"][0]["snippet"], "Первый фрагмент Второй фрагмент")
        self.assertEqual(result["organic"][0]["position"], 1)

    @patch("serp_monitor.serp_providers._http_json")
    def test_google_xmlstock_treats_code_15_as_billable_empty_serp(self, http_json):
        http_json.return_value = {
            "_http_status": 200,
            "yandexsearch": {
                "response": {
                    "error": {"@_code": "15", "#text": "Nothing found"},
                    "results": {"grouping": {"group": []}},
                }
            },
        }
        result = fetch_google_xmlstock(
            query="нет такого", region_id="", location_name="",
            user_id="user", api_key="key",
        )
        self.assertTrue(result["empty"])
        self.assertEqual(result["organic"], [])
        self.assertEqual(result["raw_result_count"], 0)

    @patch("serp_monitor.serp_providers._http_json")
    def test_google_xmlstock_converts_provider_error_codes(self, http_json):
        http_json.return_value = {
            "_http_status": 200,
            "error": {"code": 200, "message": "balance is empty"},
        }
        with self.assertRaises(SerpProviderError) as raised:
            fetch_google_xmlstock(
                query="test", region_id="", location_name="",
                user_id="test-user", api_key="test-key",
            )
        self.assertIn("код 200", str(raised.exception))
        self.assertEqual(raised.exception.error_type, "XMLstockAPIError")

    def test_google_provider_prefers_xmlstock_when_shared_credentials_exist(self):
        self.assertEqual(
            get_google_provider_name({
                "XMLSTOCK_USER_ID": "user",
                "XMLSTOCK_API_KEY": "key",
                "SERPAPI_API_KEY": "fallback",
            }),
            "xmlstock",
        )

    def test_explicit_google_provider_keeps_existing_fallback_selection(self):
        self.assertEqual(
            get_google_provider_name({
                "GOOGLE_SERP_PROVIDER": "serpapi",
                "XMLSTOCK_USER_ID": "user",
                "XMLSTOCK_API_KEY": "key",
            }),
            "serpapi",
        )

    def test_google_xmlstock_uses_conservative_cost_guard(self):
        settings = scheduler_settings({})
        self.assertEqual(settings["xmlstock_google_cost_per_1000_rub"], 25.0)
        higher_price = scheduler_settings({"XMLSTOCK_GOOGLE_COST_PER_1000_RUB": "40"})
        self.assertEqual(higher_price["xmlstock_google_cost_per_1000_rub"], 40.0)
        lower_price = scheduler_settings({"XMLSTOCK_GOOGLE_COST_PER_1000_RUB": "12"})
        self.assertEqual(lower_price["xmlstock_google_cost_per_1000_rub"], 25.0)


if __name__ == "__main__":
    unittest.main()
