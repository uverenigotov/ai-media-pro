from serp_monitor.seo_strategy import build_owned_visibility_strategy


def test_strategy_counts_owned_positions_two_and_three_from_latest_measured_snapshot():
    rows = [
        {"business_id": 1, "target_id": 10, "keyword": "ремонт телевизоров", "region": "Армавир",
         "search_engine": "yandex", "checked_at": "2026-12-26T10:00:00Z", "snapshot_id": "new",
         "position": 2, "url": "https://owned-one.example/", "is_owned": True, "source": "xmlstock_yandex"},
        {"business_id": 1, "target_id": 10, "keyword": "ремонт телевизоров", "region": "Армавир",
         "search_engine": "yandex", "checked_at": "2026-12-26T10:00:00Z", "snapshot_id": "new",
         "position": 3, "url": "https://owned-two.example/", "is_owned": True, "source": "xmlstock_yandex"},
        {"business_id": 1, "target_id": 10, "keyword": "ремонт телевизоров", "region": "Армавир",
         "search_engine": "yandex", "checked_at": "2026-12-26T10:00:00Z", "snapshot_id": "new",
         "position": 1, "url": "https://competitor.example/", "is_owned": False, "source": "xmlstock_yandex"},
        {"business_id": 1, "target_id": 10, "keyword": "ремонт телевизоров", "region": "Армавир",
         "search_engine": "yandex", "checked_at": "2026-12-25T10:00:00Z", "snapshot_id": "old",
         "position": 8, "url": "https://owned-one.example/", "is_owned": True, "source": "xmlstock_yandex"},
    ]
    result = build_owned_visibility_strategy(rows)
    assert result["metrics"]["queries_analyzed"] == 1
    assert result["metrics"]["queries_with_two_owned_sites_top10"] == 1
    assert result["metrics"]["queries_with_preferred_positions_2_3"] == 1
    assert result["opportunities"][0]["owned_positions"] == [2, 3]


def test_strategy_includes_query_without_owned_results_and_ignores_assisted_rows():
    rows = [
        {"business_id": 1, "target_id": 11, "keyword": "ремонт LED телевизоров", "region": "Армавир",
         "search_engine": "google", "checked_at": "2026-12-26T10:00:00Z", "snapshot_id": "g1",
         "position": 1, "url": "https://competitor.example/", "is_owned": False, "source": "serper_google"},
        {"business_id": 1, "target_id": 12, "keyword": "мастер телевизоров", "region": "Армавир",
         "search_engine": "yandex", "checked_at": "2026-12-26T10:00:00Z", "snapshot_id": "y1",
         "position": 1, "url": "https://owned.example/", "is_owned": True,
         "source": "chatgpt_assisted", "rank_reliability": "unverified_assistant_observation"},
    ]
    result = build_owned_visibility_strategy(rows)
    assert result["metrics"]["queries_analyzed"] == 1
    assert result["metrics"]["queries_without_owned_sites_top10"] == 1
    assert result["opportunities"][0]["status"] == "no_owned_site_in_top10"


def test_strategy_never_recommends_downgrading_first_place():
    rows = [
        {"business_id": 1, "target_id": 10, "keyword": "ремонт телевизоров", "region": "Армавир",
         "search_engine": "yandex", "checked_at": "2026-12-26T10:00:00Z", "snapshot_id": "new",
         "position": 1, "url": "https://owned-one.example/", "is_owned": True, "source": "xmlstock_yandex"},
    ]
    result = build_owned_visibility_strategy(rows)
    item = result["opportunities"][0]
    assert item["status"] == "one_owned_site_in_top10"
    assert "не ухудшать" in item["recommended_action"]



def test_two_pages_on_one_owned_site_do_not_count_as_two_owned_sites():
    rows = [
        {"business_id": 1, "target_id": 10, "keyword": "ремонт телевизоров", "region": "Армавир",
         "search_engine": "yandex", "checked_at": "2026-12-26T10:00:00Z", "snapshot_id": "new",
         "position": 2, "url": "https://owned.example/service/", "site_id": 5,
         "is_owned": True, "source": "xmlstock_yandex"},
        {"business_id": 1, "target_id": 10, "keyword": "ремонт телевизоров", "region": "Армавир",
         "search_engine": "yandex", "checked_at": "2026-12-26T10:00:00Z", "snapshot_id": "new",
         "position": 3, "url": "https://owned.example/about/", "site_id": 5,
         "is_owned": True, "source": "xmlstock_yandex"},
    ]
    result = build_owned_visibility_strategy(rows)
    item = result["opportunities"][0]
    assert item["owned_top10_count"] == 1
    assert item["status"] == "one_owned_site_in_top10"
