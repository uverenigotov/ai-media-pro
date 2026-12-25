import unittest

from serp_monitor.seo_specialist import build_seo_brief, collect_page_position_history


class SeoSpecialistTests(unittest.TestCase):
    def test_builds_keyword_specific_drafts_from_existing_page_text(self):
        report = {
            "url": "https://example.ru/",
            "status": "ok",
            "title": "О компании",
            "description": "",
            "h1": ["Добро пожаловать"],
            "h2": [],
            "canonical": "https://example.ru/",
            "meta_robots": "index,follow",
            "text": "Ремонт телевизоров и диагностика телевизионной техники в мастерской. Принимаем заявки на обслуживание.",
            "page_health": {"score": 65, "level": "attention", "word_count": 18},
            "relevance": {"score": 40},
        }
        brief = build_seo_brief(
            report,
            keyword="ремонт телевизоров Армавир",
            business_name="Армавиртелеремонт",
        )
        self.assertIn("ремонт телевизоров армавир", brief["proposed"]["title"].lower())
        self.assertTrue(brief["proposed"]["description"])
        self.assertEqual(brief["mode"], "read_only_seo_brief")
        self.assertFalse(brief["site_write_enabled"])
        self.assertTrue(brief["requires_user_approval"])

    def test_noindex_is_reported_as_critical(self):
        brief = build_seo_brief(
            {
                "url": "https://example.ru/page",
                "status": "ok",
                "meta_robots": "noindex,follow",
                "title": "Page",
                "description": "Description",
                "h1": ["Heading"],
                "canonical": "https://example.ru/page",
                "text": "Some content here.",
                "page_health": {"word_count": 10},
            },
            keyword="test",
        )
        self.assertTrue(
            any(
                item["field"] == "Индексация" and item["priority"] == "P1"
                for item in brief["issues"]
            )
        )
        self.assertFalse(brief["site_write_enabled"])

    def test_position_history_uses_exact_owned_url_and_excludes_assisted_data(self):
        rows = [
            {
                "url": "https://example.ru/page/",
                "is_owned": True,
                "position": 7,
                "checked_at": "2026-12-20",
                "source": "serper",
            },
            {
                "url": "https://example.ru/page/",
                "is_owned": True,
                "position": 3,
                "checked_at": "2026-12-21",
                "source": "chatgpt_assisted",
            },
            {
                "url": "https://example.ru/other/",
                "is_owned": True,
                "position": 2,
                "checked_at": "2026-12-22",
                "source": "serper",
            },
            {
                "url": "https://competitor.ru/page/",
                "is_owned": False,
                "position": 1,
                "checked_at": "2026-12-23",
                "source": "serper",
            },
        ]
        history = collect_page_position_history(rows, "https://example.ru/page")
        self.assertEqual([item["position"] for item in history], [7])

    def test_inaccessible_page_is_not_given_content_edits(self):
        brief = build_seo_brief(
            {"url": "https://example.ru/", "status": "robots_blocked"},
            keyword="test",
        )
        self.assertEqual(len(brief["issues"]), 1)
        self.assertEqual(brief["issues"][0]["field"], "Доступность страницы")
        self.assertEqual(brief["changes"], [])


if __name__ == "__main__":
    unittest.main()
