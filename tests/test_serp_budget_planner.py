import unittest

from serp_monitor.budget_planner import calculate_monitoring_plan


class ZmeelovBudgetPlannerTests(unittest.TestCase):
    def setUp(self):
        self.targets = []
        self.sites = []
        self.assignments = []
        for site_id, business_id, slug, name in [
            (1, 1, "armavirtele-remont", "Армавиртелеремонт"),
            (2, 1, "armavirtele-remont", "Армавиртелеремонт"),
            (3, 1, "armavirtele-remont", "Армавиртелеремонт"),
            (4, 1, "armavirtele-remont", "Армавиртелеремонт"),
            (5, 2, "vibe-coding", "Vibe Coding"),
        ]:
            self.sites.append({
                "site_id": site_id, "business_id": business_id,
                "business_slug": slug, "business_name": name, "is_active": 1,
            })
        for business_id, slug, name, first_id in [
            (1, "armavirtele-remont", "Армавиртелеремонт", 1),
            (2, "vibe-coding", "Vibe Coding", 13),
        ]:
            for index in range(12):
                target_id = first_id + index
                engine = "yandex" if index < 6 else "google"
                self.targets.append({
                    "target_id": target_id, "business_id": business_id,
                    "business_slug": slug, "business_name": name,
                    "search_engine": engine, "is_active": 1,
                })
                if business_id == 1:
                    for site_id in (1, 2, 3, 4):
                        self.assignments.append({"site_id": site_id, "target_id": target_id})
                else:
                    self.assignments.append({"site_id": 5, "target_id": target_id})

    def test_forecast_deduplicates_site_assignments_and_calculates_full_coverage(self):
        plan = calculate_monitoring_plan(
            self.targets, self.sites, self.assignments,
            checks_per_day=2,
            yandex_cost_per_1000_rub=25,
            google_cost_per_1000_rub=25,
            approved_daily_budget_rub=0.55,
        )
        self.assertEqual(plan["active_sites"], 5)
        self.assertEqual(plan["assigned_active_sites"], 5)
        self.assertEqual(plan["active_targets_in_plan"], 24)
        self.assertEqual(plan["requests_per_full_cycle"], 24)
        self.assertEqual(plan["daily_requests_full_coverage"], 48)
        self.assertEqual(plan["monthly_requests_full_coverage"], 1440)
        self.assertAlmostEqual(plan["daily_cost_rub"], 1.2)
        self.assertAlmostEqual(plan["monthly_cost_rub"], 36.0)
        self.assertAlmostEqual(plan["coverage_within_approved_budget_percent"], 45.8)
        self.assertFalse(plan["full_coverage_within_approved_budget"])

    def test_unassigned_targets_are_not_counted_as_covered(self):
        plan = calculate_monitoring_plan(
            self.targets, self.sites, self.assignments[:-1],
            checks_per_day=2,
            approved_daily_budget_rub=10,
        )
        self.assertEqual(plan["active_targets_registered"], 24)
        self.assertEqual(plan["active_targets_in_plan"], 23)
        self.assertEqual(plan["unassigned_active_targets"], 1)

    def test_inactive_site_assignments_do_not_inflate_coverage(self):
        sites = [dict(row) for row in self.sites]
        sites[0]["is_active"] = 0
        plan = calculate_monitoring_plan(
            self.targets, sites, self.assignments,
            checks_per_day=1,
            approved_daily_budget_rub=10,
        )
        self.assertEqual(plan["active_sites"], 4)
        self.assertEqual(plan["assigned_active_sites"], 4)
        self.assertEqual(plan["active_targets_in_plan"], 24)


if __name__ == "__main__":
    unittest.main()
