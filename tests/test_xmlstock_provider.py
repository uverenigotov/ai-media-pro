from __future__ import annotations

import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from serp_monitor.serp_providers import (
    SerpProviderError,
    fetch_target_serp,
    fetch_yandex_xmlstock,
    get_yandex_provider_name,
)


class XmlstockYandexProviderTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "query": "ремонт телевизоров Армавиртелеремонт",
            "date": "20261223T023714",
            "found": "465000",
            "found-human": "нашлось 465 тыс. результатов",
            "page": 0,
            "first": 1,
            "last": 3,
            "results": {
                "1": {
                    "url": "https://yandex.ru/maps/org/armavirteleremont/180287719806/",
                    "title": "Армавиртелеремонт — Яндекс Карты",
                    "contenttype": "organic",
                    "passage": "Ремонт аудио- и видеотехники",
                },
                "2": {
                    "url": "https://remontledtv.clients.site/",
                    "title": "Армавиртелеремонт",
                    "contenttype": "organic",
                    "passage": "Работаем в Армавире с 1995 года",
                },
                "3": {
                    "url": "https://ad.example.ru/",
                    "title": "Ремонт телевизоров — реклама",
                    "contenttype": "adv",
                    "passage": "Закажите ремонт",
                },
            },
            "_http_status": 200,
        }

    @patch("serp_monitor.serp_providers._http_json")
    def test_normalizes_organic_ads_region_and_provider_metadata(self, mocked):
        mocked.return_value = self.payload
        result = fetch_yandex_xmlstock(
            query="ремонт телевизоров Армавиртелеремонт",
            region_id="10987",
            location_name="Армавир",
            user_id="test-user",
            api_key="x" * 32,
        )
        self.assertEqual(result["provider"], "xmlstock_yandex")
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["region_id"], "10987")
        self.assertEqual(len(result["organic"]), 2)
        self.assertEqual(len(result["ads"]), 1)
        self.assertEqual(result["organic"][0]["position"], 1)
        self.assertEqual(result["organic"][1]["domain"], "remontledtv.clients.site")
        self.assertEqual(result["ads"][0]["position"], 3)
        self.assertEqual(result["ads"][0]["ad_text"], "Ремонт телевизоров — реклама Закажите ремонт")
        self.assertEqual(result["provider_metadata"]["found"], "465000")
        self.assertEqual(result["checked_at"], "2026-12-23T02:37:14")
        url = mocked.call_args.args[0]
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params["lr"], ["10987"])
        self.assertEqual(params["ads"], ["1"])
        self.assertEqual(params["query"], ["ремонт телевизоров Армавиртелеремонт"])
        self.assertEqual(params["user"], ["test-user"])
        self.assertEqual(params["key"], ["x" * 32])
        self.assertEqual(mocked.call_args.kwargs["timeout"], 60)

    @patch("serp_monitor.serp_providers._http_json")
    def test_normalizes_cyrillic_result_domain_to_idna(self, mocked):
        payload = {
            "results": {
                "1": {
                    "url": "https://ремонт-тв.рф/uslugi",
                    "title": "Ремонт телевизоров",
                    "contenttype": "organic",
                }
            },
            "_http_status": 200,
        }
        mocked.return_value = payload
        result = fetch_yandex_xmlstock(
            query="ремонт телевизоров", region_id="10987",
            location_name="Армавир", user_id="test-user", api_key="test-key",
        )
        expected = "ремонт-тв.рф".encode("idna").decode("ascii")
        self.assertEqual(result["organic"][0]["domain"], expected)

    @patch("serp_monitor.serp_providers._http_json")
    def test_region_fallback_for_armavir(self, mocked):
        mocked.return_value = {"results": {}, "_http_status": 200}
        result = fetch_yandex_xmlstock(
            query="test", region_id="", location_name="Армавир",
            user_id="test-user", api_key="test-key",
        )
        self.assertEqual(result["region_id"], "10987")
        self.assertEqual(parse_qs(urlsplit(mocked.call_args.args[0]).query)["lr"], ["10987"])

    def test_missing_credentials_or_region_are_rejected(self):
        with self.assertRaises(SerpProviderError):
            fetch_yandex_xmlstock(
                query="test", region_id="10987", location_name="Армавир",
                user_id="", api_key="",
            )
        with self.assertRaises(SerpProviderError):
            fetch_yandex_xmlstock(
                query="test", region_id="", location_name="Неизвестный регион",
                user_id="test-user", api_key="test-key",
            )

    @patch("serp_monitor.serp_providers._http_json")
    def test_xmlstock_api_error_codes_are_reported_without_credentials(self, mocked):
        mocked.return_value = {"error_code": 42, "_http_status": 200}
        with self.assertRaisesRegex(SerpProviderError, "неверный API KEY"):
            fetch_yandex_xmlstock(
                query="test", region_id="10987", location_name="Армавир",
                user_id="test-user", api_key="do-not-print-this",
            )

    def test_provider_selection_defaults_to_xmlstock_and_keeps_api_fallback(self):
        self.assertEqual(get_yandex_provider_name({}), "xmlstock")
        self.assertEqual(
            get_yandex_provider_name({"YANDEX_SERP_PROVIDER": "xmlstock"}),
            "xmlstock",
        )
        self.assertEqual(
            get_yandex_provider_name({"YANDEX_SERP_PROVIDER": "yandex_search_api"}),
            "yandex_search_api",
        )
        with self.assertRaises(SerpProviderError):
            get_yandex_provider_name({"YANDEX_SERP_PROVIDER": "unknown"})

    @patch("serp_monitor.serp_providers.fetch_yandex_xmlstock")
    def test_target_dispatch_uses_xmlstock_when_selected(self, mocked):
        mocked.return_value = {"provider": "xmlstock_yandex", "organic": [], "ads": []}
        target = {
            "search_engine": "yandex",
            "keyword": "ремонт телевизоров Армавир",
            "location_name": "Армавир",
            "provider_region_id": "10987",
        }
        result = fetch_target_serp(
            target,
            {
                "YANDEX_SERP_PROVIDER": "xmlstock",
                "XMLSTOCK_USER_ID": "test-user",
                "XMLSTOCK_API_KEY": "test-key",
            },
        )
        self.assertEqual(result["provider"], "xmlstock_yandex")
        self.assertEqual(mocked.call_args.kwargs["user_id"], "test-user")
        self.assertEqual(mocked.call_args.kwargs["api_key"], "test-key")
        self.assertEqual(mocked.call_args.kwargs["region_id"], "10987")


if __name__ == "__main__":
    unittest.main()
