from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from serp_monitor.competitor_monitor import (
    ensure_competitor_schema,
    list_competitor_observations,
    list_competitor_runs,
    scan_competitor_target,
    import_chatgpt_snapshot,
)
from serp_monitor.query_registry import list_query_targets
from serp_monitor.serp_providers import (
    SerpProviderError,
    fetch_google_serpapi,
    fetch_google_serper,
    fetch_target_serp,
    get_google_provider_name,
    fetch_yandex_search,
)


class LiveSerpProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "zmeelov.sqlite3"
        ensure_competitor_schema(self.db_path)
        self.target = list_query_targets(self.db_path)[0]

    def tearDown(self):
        self.temp.cleanup()

    @patch("serp_monitor.serp_providers._http_json")
    def test_yandex_html_response_is_parsed_and_region_is_mapped(self, mocked):
        html = """
        <html><body>
          <div class="serp-item"><a href="https://example.ru/repair"><h2>Ремонт ТВ</h2></a><span>Описание услуги</span></div>
          <div class="serp-item serp-item_type_adv"><a href="https://ad-example.ru/"><h2>Реклама ремонта</h2></a><span>Объявление</span></div>
        </body></html>
        """
        mocked.return_value = {"rawData": base64.b64encode(html.encode()).decode()}
        result = fetch_yandex_search(
            query="ремонт телевизора в Армавире", region_id="",
            location_name="Армавир", api_key="test-key", folder_id="folder",
        )
        self.assertEqual(result["region_id"], "10987")
        self.assertEqual(len(result["organic"]), 1)
        self.assertEqual(len(result["ads"]), 1)
        self.assertEqual(result["organic"][0]["domain"], "example.ru")
        self.assertEqual(result["ads"][0]["domain"], "ad-example.ru")

    @patch("serp_monitor.serp_providers._http_json")
    def test_google_results_separate_organic_and_ads(self, mocked):
        mocked.return_value = {
            "organic_results": [
                {"position": 2, "link": "https://www.example.ru/page", "title": "Сайт", "snippet": "Описание"}
            ],
            "ads": [
                {"position": 1, "link": "https://advertiser.ru/", "title": "Объявление", "description": "Реклама"}
            ],
        }
        result = fetch_google_serpapi(
            query="tv repair", location="Armavir, Russia",
            country_code="ru", language="ru", api_key="test-key",
        )
        self.assertEqual(result["organic"][0]["domain"], "example.ru")
        self.assertEqual(result["ads"][0]["domain"], "advertiser.ru")
        self.assertEqual(result["ads"][0]["ad_text"], "Объявление Реклама")

    @patch("serp_monitor.serp_providers._http_json")
    def test_serper_results_are_normalized_and_include_location(self, mocked):
        mocked.return_value = {
            "searchParameters": {"q": "ремонт телевизоров Армавир", "gl": "ru", "hl": "ru"},
            "organic": [
                {"position": 1, "link": "https://www.example.ru/page", "title": "Сайт", "snippet": "Описание"}
            ],
            "ads": [
                {"position": 1, "link": "https://advertiser.ru/", "title": "Объявление",
                 "description": "Реклама", "displayedLink": "advertiser.ru"}
            ],
        }
        result = fetch_google_serper(
            query="ремонт телевизоров Армавир", location="Armavir, Russia",
            country_code="ru", language="ru", api_key="test-key",
        )
        self.assertEqual(result["provider"], "serper_google")
        self.assertEqual(result["organic"][0]["domain"], "example.ru")
        self.assertEqual(result["organic"][0]["position"], 1)
        self.assertEqual(result["ads"][0]["domain"], "advertiser.ru")
        self.assertEqual(result["ads"][0]["ad_text"], "Объявление Реклама")
        call = mocked.call_args
        self.assertEqual(call.args[0], "https://google.serper.dev/search")
        self.assertEqual(call.kwargs["payload"]["location"], "Armavir, Russia")
        self.assertEqual(call.kwargs["headers"]["X-API-KEY"], "test-key")

    def test_google_provider_selection_ignores_legacy_paid_provider_keys(self):
        self.assertEqual(get_google_provider_name({"SERPER_API_KEY": "legacy-serper"}), "xmlstock")
        self.assertEqual(
            get_google_provider_name({
                "SERPER_API_KEY": "legacy-serper",
                "SERPAPI_API_KEY": "legacy-serpapi",
                "GOOGLE_SERP_PROVIDER": "serpapi",
            }),
            "xmlstock",
        )
        self.assertEqual(get_google_provider_name({"GOOGLE_SERP_PROVIDER": "serper"}), "xmlstock")
        self.assertEqual(get_google_provider_name({"GOOGLE_SERP_PROVIDER": "xmlstock"}), "xmlstock")

    @patch("serp_monitor.serp_providers.fetch_google_xmlstock")
    def test_google_target_uses_xmlstock_and_its_credentials(self, mocked):
        mocked.return_value = {"provider": "xmlstock_google", "organic": [], "ads": []}
        target = dict(self.target, search_engine="google", keyword="ремонт телевизоров Армавир",
                      location_name="Армавир", country_code="ru", language="ru")
        result = fetch_target_serp(target, {
            "XMLSTOCK_USER_ID": "xmlstock-user",
            "XMLSTOCK_API_KEY": "xmlstock-key",
            "SERPER_API_KEY": "legacy-serper",
        })
        self.assertEqual(result["provider"], "xmlstock_google")
        self.assertEqual(mocked.call_args.kwargs["user_id"], "xmlstock-user")
        self.assertEqual(mocked.call_args.kwargs["api_key"], "xmlstock-key")

    def test_yandex_requires_credentials_and_region(self):
        with self.assertRaises(SerpProviderError):
            fetch_yandex_search(
                query="test", region_id="", location_name="unknown",
                api_key="", folder_id="",
            )
        with self.assertRaises(SerpProviderError):
            fetch_yandex_search(
                query="test", region_id="", location_name="unknown",
                api_key="test-key", folder_id="folder",
            )

    @patch("serp_monitor.serp_providers.fetch_target_serp")
    def test_scan_persists_competitor_observations_and_run(self, mocked):
        mocked.return_value = {
            "provider": "mock_serp", "checked_at": "2026-12-22T00:00:00Z",
            "organic": [{
                "url": "https://organic-example.ru/page",
                "title": "Органический результат", "snippet": "Текст", "position": 2,
            }],
            "ads": [{
                "url": "https://paid-example.ru/", "title": "Рекламное объявление",
                "ad_text": "Текст объявления", "advertiser": "Рекламодатель", "position": 1,
            }],
            "warnings": [],
        }
        result = scan_competitor_target(self.db_path, self.target, {})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["organic_count"], 1)
        self.assertEqual(result["ad_count"], 1)
        rows = list_competitor_observations(self.db_path, target_id=self.target["target_id"])
        self.assertEqual({row["result_type"] for row in rows}, {"organic", "ad"})
        runs = list_competitor_runs(self.db_path, target_id=self.target["target_id"])
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["status"], "success")

    def test_chatgpt_snapshot_import_is_saved_as_assisted_observation(self):
        payload = {
            "query": self.target["keyword"],
            "location": self.target["location_name"],
            "country_code": self.target["country_code"],
            "search_engine": self.target["search_engine"],
            "checked_at": "2026-12-22T01:00:00Z",
            "organic": [{
                "position": 1, "url": "https://chatgpt-found.example.ru/",
                "title": "Найденный сайт", "snippet": "Описание",
            }],
            "ads": [{
                "position": 1, "url": "https://chatgpt-ad.example.ru/",
                "title": "Рекламное объявление", "ad_text": "Текст",
                "advertiser": "Рекламодатель",
            }],
        }
        result = import_chatgpt_snapshot(self.db_path, self.target, payload)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["organic_count"], 1)
        self.assertEqual(result["ad_count"], 1)
        rows = list_competitor_observations(
            self.db_path, target_id=self.target["target_id"]
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["source"] for row in rows}, {"chatgpt_assisted"})
        runs = list_competitor_runs(self.db_path, target_id=self.target["target_id"])
        self.assertEqual(runs[0]["provider"], "chatgpt_assisted")
        self.assertEqual(runs[0]["status"], "partial")

    def test_chatgpt_snapshot_import_accepts_markdown_fenced_json(self):
        payload = {
            "query": self.target["keyword"],
            "location": self.target["location_name"],
            "country_code": self.target["country_code"],
            "search_engine": self.target["search_engine"],
            "organic": [{
                "position": 1, "url": "https://fenced-json.example.ru/",
                "title": "Снимок в Markdown-блоке",
            }],
            "ads": [],
        }
        fenced_payload = f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"
        result = import_chatgpt_snapshot(self.db_path, self.target, fenced_payload)
        self.assertEqual(result["organic_count"], 1)
        rows = list_competitor_observations(
            self.db_path, target_id=self.target["target_id"]
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["canonical_domain"], "fenced-json.example.ru")

    def test_chatgpt_import_rejects_wrong_target_before_writing(self):
        payload = {
            "query": "чужой запрос",
            "location": self.target["location_name"],
            "country_code": self.target["country_code"],
            "search_engine": self.target["search_engine"],
            "organic": [{
                "position": 1, "url": "https://must-not-save.example.ru/",
            }],
            "ads": [],
        }
        with self.assertRaisesRegex(ValueError, "другой цели"):
            import_chatgpt_snapshot(self.db_path, self.target, payload)
        rows = list_competitor_observations(
            self.db_path, target_id=self.target["target_id"]
        )
        self.assertEqual(rows, [])

    def test_chatgpt_import_validates_entire_payload_before_writing(self):
        payload = {
            "query": self.target["keyword"],
            "location": self.target["location_name"],
            "country_code": self.target["country_code"],
            "search_engine": self.target["search_engine"],
            "organic": [
                {"position": 1, "url": "https://valid.example.ru/"},
                {"position": "bad", "url": "https://invalid.example.ru/"},
            ],
            "ads": [],
        }
        with self.assertRaisesRegex(ValueError, "позиция"):
            import_chatgpt_snapshot(self.db_path, self.target, payload)
        rows = list_competitor_observations(
            self.db_path, target_id=self.target["target_id"]
        )
        self.assertEqual(rows, [])

    @patch("serp_monitor.serp_providers.fetch_target_serp")
    def test_scan_logs_provider_error_without_losing_existing_data(self, mocked):
        mocked.side_effect = SerpProviderError("ключ не настроен")
        with self.assertRaises(SerpProviderError):
            scan_competitor_target(self.db_path, self.target, {})
        runs = list_competitor_runs(self.db_path, target_id=self.target["target_id"])
        self.assertEqual(runs[0]["status"], "error")
        self.assertIn("ключ не настроен", runs[0]["error_message"])


if __name__ == "__main__":
    unittest.main()
