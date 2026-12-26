from __future__ import annotations

import unittest
from datetime import datetime, timezone

from serp_monitor.scheduler import (
    DEFAULT_XMLSTOCK_DAILY_BUDGET_RUB,
    _slot_key,
    estimate_xmlstock_cost,
    budget_limited_cycle_request_limit,
    scheduler_settings,
    select_due_targets,
    select_due_target_groups,
    effective_cycle_request_limit,
    xmlstock_stop_reason,
)
from serp_monitor.neon_history import _target_key


class SerpSchedulerTests(unittest.TestCase):
    def test_schedule_slots_are_nine_and_twenty_one_moscow(self):
        morning_date, morning_key = _slot_key(datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc))
        evening_date, evening_key = _slot_key(datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc))
        self.assertEqual(morning_date, "2026-12-24")
        self.assertEqual(evening_date, "2026-12-24")
        self.assertEqual(morning_key, "2026-12-24-09")
        self.assertEqual(evening_key, "2026-12-24-21")

    def test_default_settings_keep_two_daily_checks_and_existing_approved_budget(self):
        settings = scheduler_settings({})
        self.assertEqual(settings["checks_per_day"], 2)
        self.assertEqual(settings["serper_total_request_limit"], 0)
        self.assertEqual(settings["serpapi_monthly_request_limit"], 250)
        self.assertEqual(settings["xmlstock_daily_budget_rub"], DEFAULT_XMLSTOCK_DAILY_BUDGET_RUB)
        self.assertNotIn("max_requests_per_day", settings)
        self.assertNotIn("max_requests_per_cycle", settings)

    def test_cycle_limit_is_calculated_from_active_goals_and_budget(self):
        settings = scheduler_settings({
            "ZMELOV_XMLSTOCK_DAILY_BUDGET_RUB": "0.10",
            "XMLSTOCK_YANDEX_LIVE_COST_PER_1000_RUB": "20",
        })
        targets = [
            {"search_engine": "yandex" if index % 2 == 0 else "google"}
            for index in range(24)
        ]
        self.assertEqual(settings["xmlstock_daily_budget_rub"], 0.10)
        self.assertEqual(settings["xmlstock_cost_per_1000_rub"], 25.0)
        # Google defaults to a non-XMLstock provider here; only the Yandex half
        # consumes XMLstock budget, while the paired target still occupies a cycle slot.
        self.assertEqual(budget_limited_cycle_request_limit(targets, settings, {}), 4)
        higher_price = scheduler_settings({"XMLSTOCK_YANDEX_LIVE_COST_PER_1000_RUB": "50"})
        self.assertEqual(higher_price["xmlstock_cost_per_1000_rub"], 50.0)

    def test_cycle_budget_changes_with_configured_check_frequency(self):
        targets = [{"search_engine": "yandex"} for _ in range(24)]
        twice_daily = scheduler_settings({
            "ZMELOV_XMLSTOCK_DAILY_BUDGET_RUB": "0.10",
            "ZMELOV_CHECKS_PER_DAY": "2",
        })
        once_daily = scheduler_settings({
            "ZMELOV_XMLSTOCK_DAILY_BUDGET_RUB": "0.10",
            "ZMELOV_CHECKS_PER_DAY": "1",
        })
        self.assertEqual(budget_limited_cycle_request_limit(targets, twice_daily, {}), 2)
        self.assertEqual(budget_limited_cycle_request_limit(targets, once_daily, {}), 4)

    def test_cycle_budget_uses_target_mix_without_assuming_every_request_is_most_expensive(self):
        targets = (
            [{"search_engine": "yandex"} for _ in range(10)]
            + [{"search_engine": "google"} for _ in range(10)]
        )
        settings = {
            "checks_per_day": 1,
            "xmlstock_daily_budget_rub": 0.10,
            "xmlstock_cost_per_1000_rub": 25.0,
            "xmlstock_google_cost_per_1000_rub": 0.0,
        }
        env = {
            "YANDEX_SERP_PROVIDER": "xmlstock",
            "GOOGLE_SERP_PROVIDER": "xmlstock",
        }
        self.assertEqual(budget_limited_cycle_request_limit(targets, settings, env), 8)

    def test_budget_increase_requires_explicit_opt_in(self):
        blocked = scheduler_settings({"ZMELOV_XMLSTOCK_DAILY_BUDGET_RUB": "100"})
        approved = scheduler_settings({
            "ZMELOV_XMLSTOCK_DAILY_BUDGET_RUB": "1.20",
            "ZMELOV_ALLOW_HIGHER_XMLSTOCK_BUDGET": "true",
        })
        self.assertEqual(blocked["xmlstock_daily_budget_rub"], 0.55)
        self.assertEqual(approved["xmlstock_daily_budget_rub"], 1.20)
        targets = [
            {"search_engine": "yandex" if index % 2 == 0 else "google"}
            for index in range(24)
        ]
        self.assertEqual(budget_limited_cycle_request_limit(targets, approved, {}), 24)

    def test_competitor_alert_shift_threshold_is_configurable(self):
        self.assertEqual(scheduler_settings({})["competitor_alert_min_shift"], 3)
        self.assertEqual(
            scheduler_settings({"ZMELOV_COMPETITOR_ALERT_MIN_SHIFT": "1"})["competitor_alert_min_shift"],
            1,
        )

    def test_serpapi_free_plan_uses_four_pairs_per_cycle(self):
        self.assertEqual(effective_cycle_request_limit(11, {"SERPAPI_API_KEY": "test"}), 8)
        self.assertEqual(effective_cycle_request_limit(11, {"SERPER_API_KEY": "test"}), 11)
        self.assertEqual(effective_cycle_request_limit(11, {}), 11)

    def test_xmlstock_provider_errors_stop_remaining_yandex_requests(self):
        class XmlstockError(Exception):
            error_type = "XMLstockAPIError"

        self.assertEqual(xmlstock_stop_reason(XmlstockError("ошибка (код 200)")), "insufficient_balance")
        self.assertEqual(xmlstock_stop_reason(XmlstockError("ошибка (код 32)")), "provider_daily_limit")
        self.assertEqual(xmlstock_stop_reason(XmlstockError("ошибка (код 42)")), "invalid_api_key")
        self.assertIsNone(xmlstock_stop_reason(XmlstockError("ошибка (код 15)")))
        self.assertIsNone(xmlstock_stop_reason(RuntimeError("ошибка (код 200)")))

    def test_paid_serper_is_disabled_by_default_and_requires_an_explicit_cap(self):
        self.assertEqual(scheduler_settings({})["serper_total_request_limit"], 0)
        settings = scheduler_settings({
            "ZMELOV_SERPER_TOTAL_REQUEST_LIMIT": "120",
            "ZMELOV_SERPAPI_MONTHLY_REQUEST_LIMIT": "99999",
        })
        self.assertEqual(settings["serper_total_request_limit"], 120)
        self.assertEqual(settings["serpapi_monthly_request_limit"], 250)

    def test_cost_estimate_uses_cost_per_thousand(self):
        self.assertEqual(estimate_xmlstock_cost(22, 25.0), 0.55)
        self.assertEqual(estimate_xmlstock_cost(10, 25.0), 0.25)

    def test_zero_unit_price_does_not_disable_cost_guard(self):
        settings = scheduler_settings({"XMLSTOCK_YANDEX_LIVE_COST_PER_1000_RUB": "0"})
        self.assertEqual(settings["xmlstock_cost_per_1000_rub"], 25.0)

    def test_oldest_or_never_checked_targets_are_selected_first(self):
        targets = [
            {
                "business_slug": "project", "keyword": "new", "location_name": "Armavir",
                "country_code": "RU", "search_engine": "yandex", "language": "ru",
            },
            {
                "business_slug": "project", "keyword": "old", "location_name": "Armavir",
                "country_code": "RU", "search_engine": "google", "language": "ru",
            },
        ]
        last_checked = {
            _target_key(targets[0]): "2026-12-24T08:00:00+00:00",
            _target_key(targets[1]): "2026-12-23T08:00:00+00:00",
        }
        selected = select_due_targets(targets, last_checked, 2)
        self.assertEqual([item["keyword"] for item in selected], ["old", "new"])

    def test_google_yandex_targets_are_selected_as_complete_pairs(self):
        targets = []
        for index in range(6):
            for engine in ("google", "yandex"):
                targets.append({
                    "business_id": 1,
                    "business_slug": "project",
                    "keyword": f"keyword-{index}",
                    "location_name": "Armavir",
                    "country_code": "RU",
                    "provider_region_id": "yandex-77" if engine == "yandex" else "",
                    "search_engine": engine,
                    "language": "ru",
                })
        selected = select_due_target_groups(targets, {}, 11)
        self.assertEqual(len(selected), 10)
        self.assertEqual(sum(row["search_engine"] == "google" for row in selected), 5)
        self.assertEqual(sum(row["search_engine"] == "yandex" for row in selected), 5)
        selected_pairs = {}
        for row in selected:
            selected_pairs.setdefault(row["keyword"], set()).add(row["search_engine"])
        self.assertTrue(all(engines == {"google", "yandex"} for engines in selected_pairs.values()))

    def test_round_robin_prevents_one_project_from_consuming_every_cycle(self):
        targets = []
        for business_id, slug in ((1, "armavirtele-remont"), (2, "vibe-coding")):
            for index in range(4):
                for engine in ("google", "yandex"):
                    targets.append({
                        "business_id": business_id,
                        "business_slug": slug,
                        "keyword": f"{slug}-{index}",
                        "location_name": "Россия",
                        "country_code": "RU",
                        "search_engine": engine,
                        "language": "ru",
                    })
        selected = select_due_target_groups(targets, {}, 4)
        counts = {}
        for row in selected:
            counts[row["business_slug"]] = counts.get(row["business_slug"], 0) + 1
        self.assertEqual(counts, {"armavirtele-remont": 2, "vibe-coding": 2})

    def test_never_checked_targets_are_prioritized(self):
        targets = [
            {
                "business_slug": "project", "keyword": "checked", "location_name": "Armavir",
                "country_code": "RU", "search_engine": "yandex", "language": "ru",
            },
            {
                "business_slug": "project", "keyword": "new", "location_name": "Armavir",
                "country_code": "RU", "search_engine": "google", "language": "ru",
            },
        ]
        last_checked = {_target_key(targets[0]): "2026-12-24T08:00:00+00:00"}
        selected = select_due_targets(targets, last_checked, 1)
        self.assertEqual(selected[0]["keyword"], "new")


if __name__ == "__main__":
    unittest.main()
