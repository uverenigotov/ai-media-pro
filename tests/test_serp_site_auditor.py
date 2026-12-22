from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from serp_monitor.business_registry import ensure_business_schema, list_business_sites
from serp_monitor.site_auditor import (
    _PageParser,
    _relevance,
    audit_registered_sites,
    list_site_audit_pages,
    list_site_audit_runs,
)


class ZmeelovSiteAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "data" / "serp_monitor.sqlite3"
        ensure_business_schema(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_parser_extracts_seo_fields(self):
        parser = _PageParser()
        parser.feed(
            '<html lang="ru"><head><title>Ремонт телевизоров в Армавире</title>'
            '<meta name="description" content="Ремонт и диагностика телевизоров">'
            '<meta name="robots" content="index,follow">'
            '<link rel="canonical" href="https://example.ru/"></head>'
            '<body><h1>Ремонт телевизоров</h1><h2>Армавир</h2><p>Мастер и выезд</p></body></html>'
        )
        self.assertEqual(parser.title, "Ремонт телевизоров в Армавире")
        self.assertEqual(parser.description, "Ремонт и диагностика телевизоров")
        self.assertEqual(parser.headings["h1"], ["Ремонт телевизоров"])
        self.assertEqual(parser.lang, "ru")
        self.assertIn("Мастер", parser.text)

    def test_relevance_uses_context_for_repair_and_web_development(self):
        repair = _relevance("Ремонт телевизоров в Армавире. Диагностика, мастер, выезд.",
                            "Армавиртелеремонт", "Ремонт телевизоров", "Армавир")
        coding = _relevance("Создание сайтов, веб-разработка, вайбкодинг и автоматизация бизнеса.",
                            "Vibe Coding", "Создание сайтов и AI-разработка", "Россия")
        self.assertGreater(repair["score"], 0)
        self.assertIn("армавир", repair["matched_terms"])
        self.assertGreater(coding["score"], 0)
        self.assertTrue(any("сайт" in term or "разработ" in term for term in coding["matched_terms"]))

    def test_audit_persists_history_without_touching_other_registry_data(self):
        sites = list_business_sites(self.db_path)
        before_urls = {row["url"] for row in sites}

        def fake_fetch(url):
            return {
                "status": "ok", "http_status": 200, "final_url": url,
                "title": "Ремонт телевизоров в Армавире",
                "description": "Ремонт и диагностика телевизоров в Армавире",
                "h1": ["Ремонт телевизоров"], "h2": ["Армавир"],
                "h3": [], "text": "Мастер ремонт телевизоров Армавир выезд гарантия",
                "canonical": url, "robots": "robots.txt проверен.",
                "sitemap": "найден", "meta_robots": "index,follow",
                "lang": "ru", "truncated": False,
            }

        report = audit_registered_sites(self.db_path, sites, fetcher=fake_fetch)
        self.assertEqual(len(report["reports"]), 5)
        self.assertEqual(report["status"], "success")
        self.assertEqual(len(list_site_audit_runs(self.db_path)), 1)
        saved = list_site_audit_pages(self.db_path, report["run_id"])
        self.assertEqual(len(saved), 5)
        self.assertEqual({row["url"] for row in list_business_sites(self.db_path)}, before_urls)

    def test_fetch_error_is_saved_as_partial_report(self):
        sites = list_business_sites(self.db_path)[:1]

        def failing_fetch(_url):
            raise OSError("network unavailable")

        report = audit_registered_sites(self.db_path, sites, fetcher=failing_fetch)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["reports"][0]["status"], "error")
        self.assertEqual(list_site_audit_pages(self.db_path, report["run_id"])[0]["status"], "error")


if __name__ == "__main__":
    unittest.main()
