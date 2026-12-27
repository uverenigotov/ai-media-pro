from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from serp_monitor.business_registry import list_businesses, list_business_sites
from serp_monitor.seo_task_manager import (
    list_seo_tasks,
    prepare_seo_tasks,
    refresh_seo_task_outcome,
    update_seo_task_status,
)
from serp_monitor.site_management import ensure_site_management_schema


class ZmeelovSeoTaskManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "zmeelov.sqlite3"
        ensure_site_management_schema(self.db_path)
        businesses = list_businesses(self.db_path, include_inactive=False)
        self.business = next(row for row in businesses if row["slug"] == "armavirtele-remont")
        self.site = next(row for row in list_business_sites(self.db_path, int(self.business["business_id"])) if row["is_primary"])
        self.target = {
            "target_id": 1,
            "keyword": "ремонт телевизоров Армавир",
            "search_engine": "yandex",
            "location_name": "Армавир",
        }
        self.page_url = "https://armavirteleremont.github.io/remontledtv/"

    def tearDown(self):
        self.temp_dir.cleanup()

    def brief(self):
        return {
            "page_url": self.page_url,
            "keyword": self.target["keyword"],
            "checked_at": "2026-12-26T10:00:00Z",
            "expected_effect": "Улучшить ясность страницы; рост позиции не гарантируется.",
            "issues": [
                {
                    "priority": "P1",
                    "field": "Title",
                    "problem": "Title отсутствует.",
                    "recommendation": "Добавить уникальный title с целевым запросом.",
                }
            ],
            "changes": [
                {
                    "field": "Meta description",
                    "before": "—",
                    "after": "Ремонт телевизоров в Армавире.",
                    "reason": "Черновик составлен из текста страницы.",
                }
            ],
            "position_history": [
                {
                    "position": 8,
                    "checked_at": "2026-12-26T09:00:00Z",
                    "source": "xmlstock_yandex",
                    "result_url": self.page_url,
                }
            ],
        }

    def content_plan(self):
        return {
            "competitor_count": 2,
            "content_gaps": [{"term": "выезд", "competitor_pages": 2}],
            "recommended_sections": [{"heading": "Стоимость", "purpose": "Указать подтверждённые условия."}],
            "competitor_comparison": [
                {"url": "https://competitor.example/page", "domain": "competitor.example"}
            ],
            "limitations": ["Не копировать тексты конкурентов."],
        }

    def test_tasks_are_created_idempotently_from_audit_and_competitor_evidence(self):
        first = prepare_seo_tasks(
            self.db_path, business=self.business, site=self.site, target=self.target,
            brief=self.brief(), content_plan=self.content_plan(),
        )
        second = prepare_seo_tasks(
            self.db_path, business=self.business, site=self.site, target=self.target,
            brief=self.brief(), content_plan=self.content_plan(),
        )
        tasks = list_seo_tasks(self.db_path, business_id=int(self.business["business_id"]))
        self.assertEqual(first["created"], 3)
        self.assertEqual(second["created"], 0)
        self.assertEqual(len(tasks), 3)
        self.assertTrue(all(item["status"] == "open" for item in tasks))
        self.assertTrue(all(item["baseline_position"] == 8 for item in tasks))

    def test_ai_dispatcher_action_plan_is_saved_as_persistent_tasks(self):
        brief = {
            "page_url": self.page_url,
            "keyword": self.target["keyword"],
            "expected_effect": "Повысить качество страницы; позиции не гарантируются.",
        }
        summary = prepare_seo_tasks(
            self.db_path,
            business=self.business,
            site=self.site,
            target=self.target,
            brief=brief,
            action_plan=[
                {
                    "priority": "P1",
                    "task": "Проверить индексацию страницы и устранить подтверждённые ошибки.",
                    "reason": "Собственная страница потеряла видимость",
                    "evidence": "Два измеренных снимка показали выход из ТОП-10.",
                    "requires_user_approval": True,
                }
            ],
        )
        tasks = list_seo_tasks(self.db_path, business_id=int(self.business["business_id"]))
        self.assertEqual(summary["created"], 1)
        self.assertEqual(tasks[0]["task_type"], "ai_dispatcher_action")
        self.assertEqual(tasks[0]["priority"], "P1")
        self.assertTrue(tasks[0]["evidence"]["requires_user_approval"])

    def test_completion_tracks_only_later_measured_positions(self):
        prepare_seo_tasks(
            self.db_path, business=self.business, site=self.site, target=self.target,
            brief=self.brief(), content_plan=self.content_plan(),
        )
        task = next(item for item in list_seo_tasks(self.db_path) if item["task_type"] == "on_page_issue")
        update_seo_task_status(self.db_path, task["task_id"], "done")
        completed = next(item for item in list_seo_tasks(self.db_path) if item["task_id"] == task["task_id"])
        after_time = (
            datetime.fromisoformat(completed["completed_at"].replace("Z", "+00:00"))
            + timedelta(hours=12)
        ).isoformat()
        history = [
            {
                "position": 3,
                "checked_at": after_time,
                "source": "chatgpt_assisted",
                "result_url": self.page_url,
            },
            {
                "position": 5,
                "checked_at": after_time,
                "source": "xmlstock_yandex",
                "result_url": self.page_url,
            },
        ]
        outcome = refresh_seo_task_outcome(self.db_path, task["task_id"], history)
        self.assertEqual(outcome["outcome_status"], "observed_improvement")
        self.assertEqual(outcome["after_position"], 5)
        self.assertEqual(outcome["outcome"]["delta_positions"], 3)
        self.assertFalse(outcome["outcome"]["causal_attribution"])

    def test_no_later_measured_position_keeps_task_awaiting_measurement(self):
        prepare_seo_tasks(
            self.db_path, business=self.business, site=self.site, target=self.target,
            brief=self.brief(), content_plan=self.content_plan(),
        )
        task = next(item for item in list_seo_tasks(self.db_path) if item["task_type"] == "on_page_issue")
        update_seo_task_status(self.db_path, task["task_id"], "done")
        outcome = refresh_seo_task_outcome(
            self.db_path, task["task_id"],
            [{
                "position": 4,
                "checked_at": "2026-12-26T10:00:00Z",
                "source": "xmlstock_yandex",
                "result_url": self.page_url,
            }],
        )
        self.assertEqual(outcome["outcome_status"], "awaiting_measurement")

    def test_invalid_task_status_is_rejected(self):
        prepare_seo_tasks(
            self.db_path, business=self.business, site=self.site, target=self.target,
            brief=self.brief(), content_plan=self.content_plan(),
        )
        task = list_seo_tasks(self.db_path)[0]
        with self.assertRaises(ValueError):
            update_seo_task_status(self.db_path, task["task_id"], "published")


if __name__ == "__main__":
    unittest.main()
