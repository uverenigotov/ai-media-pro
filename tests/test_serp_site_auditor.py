from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch

import serp_monitor.site_auditor as site_auditor
from pathlib import Path

from serp_monitor.business_registry import ensure_business_schema, list_business_sites
from serp_monitor.site_auditor import (
    _PageParser,
    _page_health,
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

    def test_page_health_marks_thin_page_and_noindex_as_weak_or_critical(self):
        thin = _page_health({
            "status": "ok", "title": "", "description": "", "h1": [],
            "h2": [], "canonical": "", "meta_robots": "index,follow",
            "text": "Короткий текст.",
            "relevance": {"score": 10},
        })
        self.assertEqual(thin["level"], "weak")
        self.assertLess(thin["score"], 60)
        self.assertTrue(thin["issues"])
        self.assertEqual(thin["word_count"], 2)

        noindex = _page_health({
            "status": "ok", "title": "Страница",
            "description": "Описание страницы для поисковой системы",
            "h1": ["Страница"], "h2": ["Раздел"],
            "canonical": "https://example.test/",
            "meta_robots": "noindex,follow",
            "text": " ".join(["полезный текст"] * 180),
            "relevance": {"score": 80},
        })
        self.assertEqual(noindex["level"], "critical")
        self.assertIn("noindex", " ".join(noindex["issues"]))

    def test_unavailable_page_is_not_scored_as_weak(self):
        result = _page_health({"status": "robots_blocked"})
        self.assertEqual(result["level"], "not_assessed")
        self.assertIsNone(result["score"])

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
                "internal_pages": [{
                    "url": url.rstrip("/") + "/service/", "status": "ok", "http_status": 200,
                    "title": "Ремонт телевизоров — услуги", "description": "Диагностика и ремонт",
                    "h1": ["Ремонт телевизоров"], "h2": [], "h3": [],
                    "text": "Ремонт телевизоров диагностика мастер", "canonical": url.rstrip("/") + "/service/",
                    "meta_robots": "index,follow", "lang": "ru", "robots": "robots.txt проверен.",
                }],
            }

        report = audit_registered_sites(self.db_path, sites, fetcher=fake_fetch)
        self.assertEqual(len(report["reports"]), 5)
        self.assertEqual(report["status"], "success")
        self.assertEqual(len(list_site_audit_runs(self.db_path)), 1)
        saved = list_site_audit_pages(self.db_path, report["run_id"])
        self.assertEqual(len(saved), 5)
        self.assertTrue(saved[0]["report"]["internal_pages"])
        self.assertIn("relevance", saved[0]["report"]["internal_pages"][0])
        self.assertIn("recommendations", saved[0]["report"]["internal_pages"][0])
        self.assertEqual({row["url"] for row in list_business_sites(self.db_path)}, before_urls)


    @patch.object(site_auditor, "_validate_public_url", side_effect=lambda value: value)
    @patch.object(site_auditor, "_read_url")
    def test_sitemap_discovery_is_same_host_and_bounded(self, read_url, _validate):
        read_url.return_value = {
            "status_code": 200,
            "content": (
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                '<url><loc>https://example.test/service/</loc></url>'
                '<url><loc>https://example.test/prices/</loc></url>'
                '<url><loc>https://example.test/about/</loc></url>'
                '<url><loc>https://other.test/escape/</loc></url>'
                '</urlset>'
            ),
        }
        with patch.object(site_auditor, "MAX_SITEMAP_PAGES", 2):
            status, urls = site_auditor._sitemap_page_urls("https://example.test/")
        self.assertIn("лимит 2", status)
        self.assertEqual(urls, ["https://example.test/service/", "https://example.test/prices/"])
        self.assertEqual(read_url.call_count, 1)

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
