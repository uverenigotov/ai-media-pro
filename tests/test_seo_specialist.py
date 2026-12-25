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


    def test_content_plan_compares_successful_competitors_and_excludes_failed_pages(self):
        from serp_monitor.seo_specialist import build_content_optimization_plan

        own = {
            "url": "https://own.example/service",
            "status": "ok",
            "title": "Услуга",
            "description": "Описание услуги",
            "h1": ["Услуга"],
            "h2": ["О компании"],
            "text": "Описание услуги и информация о компании.",
        }
        competitors = [
            {
                "status": "ok", "competitor_domain": "one.example",
                "page_url": "https://one.example/service", "result_position": 1,
                "report": {
                    "status": "ok", "title": "Услуга и цены",
                    "h1": ["Услуга"], "h2": ["Этапы работы", "Стоимость услуги"],
                    "text": "Услуга этапы работы стоимость диагностика сроки гарантия",
                    "word_count": 220,
                    "analysis": {"score": 80},
                },
            },
            {
                "status": "ok", "competitor_domain": "two.example",
                "page_url": "https://two.example/service", "result_position": 2,
                "report": {
                    "status": "ok", "title": "Услуга",
                    "h1": ["Услуга"], "h2": ["Этапы работы", "Частые вопросы"],
                    "text": "Услуга этапы работы диагностика гарантия ответы клиентам",
                    "word_count": 260,
                    "analysis": {"score": 75},
                },
            },
            {
                "status": "robots_blocked", "competitor_domain": "blocked.example",
                "page_url": "https://blocked.example/service",
                "report": {"status": "robots_blocked", "word_count": 0},
            },
        ]
        plan = build_content_optimization_plan(
            own, competitors, keyword="услуга", business_name="Тестовый проект",
        )
        self.assertEqual(plan["competitor_count"], 2)
        self.assertEqual(len(plan["competitor_comparison"]), 2)
        self.assertEqual(plan["competitor_word_reference"]["competitor_median_words"], 240)
        self.assertTrue(any("Этапы работы" in x["heading"] for x in plan["recommended_sections"]))
        self.assertIn("Этапы работы", plan["draft_outline"])
        self.assertFalse(plan["site_write_enabled"])


    def test_content_plan_without_competitor_audit_does_not_invent_competitor_evidence(self):
        from serp_monitor.seo_specialist import build_content_optimization_plan

        plan = build_content_optimization_plan(
            {"url": "https://own.example/", "status": "ok", "text": "Ремонт телевизоров",
             "h1": ["Ремонт телевизоров"], "h2": []},
            [],
            keyword="ремонт телевизоров",
            business_name="Армавиртелеремонт",
        )
        self.assertEqual(plan["competitor_count"], 0)
        self.assertEqual(plan["competitor_comparison"], [])
        self.assertIsNone(plan["competitor_word_reference"])
        self.assertFalse(plan["site_write_enabled"])


    def test_seo_generation_prompt_uses_factual_page_text_and_no_competitor_copy(self):
        from serp_monitor.seo_specialist import build_seo_generation_prompt

        prompt = build_seo_generation_prompt(
            {
                "url": "https://own.example/service",
                "title": "Услуги",
                "description": "Реальное описание услуги",
                "h1": ["Услуги"],
                "text": "Компания оказывает услугу в Армавире.",
            },
            {
                "recommended_sections": [
                    {"heading": "Этапы работы", "purpose": "Описать фактический процесс."}
                ],
                "competitor_comparison": [
                    {"domain": "competitor.example", "organic_position": 1,
                     "title": "Чужой заголовок", "h1": "Чужой H1", "h2_count": 4}
                ],
            },
            keyword="услуги Армавир",
            business_name="Тестовый проект",
            region="Армавир",
        )
        self.assertIn("Компания оказывает услугу в Армавире.", prompt)
        self.assertIn("[НУЖНО УТОЧНИТЬ", prompt)
        self.assertIn("Не копируй формулировки конкурентов", prompt)
        self.assertIn("competitor.example", prompt)
        self.assertNotIn("Чужой заголовок", prompt)


    def test_only_repeated_competitor_topics_become_content_gap_sections(self):
        from serp_monitor.seo_specialist import build_content_optimization_plan

        own = {"url": "https://own.example/", "status": "ok", "text": "Текст страницы",
               "h1": ["Основная тема"], "h2": []}
        competitors = [
            {"status": "ok", "competitor_domain": "one.example", "page_url": "https://one.example/",
             "report": {"status": "ok", "h2": ["Общие условия", "Редкая тема"],
                        "h3": [], "text": "Общие условия редкая тема", "word_count": 150,
                        "analysis": {"score": 70}}},
            {"status": "ok", "competitor_domain": "two.example", "page_url": "https://two.example/",
             "report": {"status": "ok", "h2": ["Общие условия"],
                        "h3": [], "text": "Общие условия и подробности", "word_count": 180,
                        "analysis": {"score": 75}}},
        ]
        plan = build_content_optimization_plan(own, competitors, keyword="основная тема")
        topics = [item["heading"] for item in plan["recommended_sections"]]
        self.assertIn("Общие условия", topics)
        self.assertNotIn("Редкая тема", topics)


if __name__ == "__main__":
    unittest.main()
