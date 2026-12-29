import json
import sqlite3
from contextlib import contextmanager

from serp_monitor.analytics_adapter import (
    analyze_from_stores,
    collect_analytics_sources,
    load_analytics_options,
)


@contextmanager
def _sqlite_ro(path):
    conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _registry(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
    CREATE TABLE serp_businesses (
        business_id INTEGER PRIMARY KEY, slug TEXT, name TEXT, category TEXT,
        region TEXT, is_active INTEGER
    );
    CREATE TABLE serp_query_targets (
        target_id INTEGER PRIMARY KEY, business_id INTEGER, keyword TEXT,
        location_name TEXT, country_code TEXT, search_engine TEXT,
        language TEXT, is_active INTEGER
    );
    CREATE TABLE serp_position_snapshots (
        snapshot_id INTEGER PRIMARY KEY, target_id INTEGER, checked_at TEXT,
        position INTEGER, result_url TEXT, result_title TEXT, source TEXT,
        metadata_json TEXT
    );
    CREATE TABLE serp_business_sites (
        site_id INTEGER PRIMARY KEY, business_id INTEGER, url TEXT, label TEXT,
        is_primary INTEGER, is_active INTEGER, priority INTEGER
    );
    CREATE TABLE serp_campaign_assignments (
        campaign_id TEXT PRIMARY KEY, business_id INTEGER, campaign_name TEXT
    );
    CREATE TABLE serp_competitors (
        competitor_id INTEGER PRIMARY KEY, canonical_domain TEXT, display_name TEXT
    );
    CREATE TABLE serp_competitor_observations (
        observation_id INTEGER PRIMARY KEY, target_id INTEGER, competitor_id INTEGER,
        result_type TEXT, position INTEGER, page_url TEXT, result_title TEXT,
        checked_at TEXT, source TEXT, metadata_json TEXT DEFAULT '{}'
    );
    CREATE TABLE serp_site_audit_pages (
        audit_id INTEGER PRIMARY KEY, run_id INTEGER, site_id INTEGER,
        business_id INTEGER, url TEXT, status TEXT, http_status INTEGER,
        relevance_score INTEGER, report_json TEXT, checked_at TEXT
    );
    INSERT INTO serp_businesses VALUES (1,'demo','Demo business','repair','Armavir',1);
    INSERT INTO serp_query_targets VALUES (10,1,'ремонт телевизоров','Armavir','RU','yandex','ru',1);
    INSERT INTO serp_position_snapshots VALUES
      (1,10,'2026-12-01T10:00:00+00:00',4,'https://demo.ru/page','Demo','yandex_search_api','{}');
    INSERT INTO serp_business_sites VALUES (5,1,'https://demo.ru','Main',1,1,1);
    INSERT INTO serp_competitors VALUES (7,'competitor.ru','Competitor');
    INSERT INTO serp_competitor_observations VALUES
      (1,10,7,'organic',2,'https://competitor.ru','Competitor','2026-12-01T10:00:00+00:00','chatgpt_assisted',
       '{"collection_method":"chatgpt_assisted_import","rank_reliability":"unverified_assistant_observation"}');
    INSERT INTO serp_site_audit_pages VALUES
      (1,1,5,1,'https://demo.ru','ok',200,70,
       '{"recommendations":["Проверить title"],"relevance":{"score":70}}',
       '2026-12-01T10:00:00+00:00');
    """)
    conn.commit()
    conn.close()


def test_read_only_adapter_joins_registry_serp_competitors_and_audit(tmp_path):
    path = tmp_path / "serp.sqlite3"
    _registry(path)
    before = path.read_bytes()
    sources = collect_analytics_sources(
        path, business_id=1, target_id=10, site_id=5,
        date_from="2026-12-01", date_to="2026-12-31",
    )
    assert sources["source_counts"]["serp"] == 1
    assert sources["source_counts"]["competitors"] == 1
    assert sources["source_counts"]["chatgpt_assisted"] == 1
    assert sources["competitor_rows"][0]["rank_reliability"] == "unverified_assistant_observation"
    assert sources["competitor_rows"][0]["collection_method"] == "chatgpt_assisted_import"
    assert sources["source_counts"]["audit"] == 1
    assert sources["serp_rows"][0]["rank_reliability"] == ""
    assert sources["serp_rows"][0]["is_owned"] is True
    assert sources["serp_rows"][0]["site_id"] == 5
    assert sources["audit_rows"][0]["issues"] == ["Проверить title"]
    assert path.read_bytes() == before


def test_legacy_serp_rows_are_classified_by_current_project_owned_domains(tmp_path):
    path = tmp_path / "serp.sqlite3"
    _registry(path)
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO serp_position_snapshots VALUES "
        "(2,10,'2026-12-02T10:00:00+00:00',6,'https://blog.demo.ru/page','Owned subdomain','yandex_search_api','{}')"
    )
    conn.execute(
        "INSERT INTO serp_position_snapshots VALUES "
        "(3,10,'2026-12-02T10:00:00+00:00',2,'https://competitor.ru/page','Competitor','yandex_search_api','{}')"
    )
    conn.commit()
    conn.close()

    result, sources = analyze_from_stores(
        path, business_id=1, target_id=10, site_id=None,
        date_from="2026-12-01", date_to="2026-12-31",
    )
    ownership = {
        row["url"]: (row["is_owned"], row.get("site_id"))
        for row in sources["serp_rows"]
    }
    assert ownership["https://demo.ru/page"] == (True, 5)
    assert ownership["https://blog.demo.ru/page"] == (True, 5)
    assert ownership["https://competitor.ru/page"] == (False, None)
    assert result.metrics["average_position"] == 5.0
    assert result.metrics["owned_site_position_count"] == 2


def test_owned_domain_from_one_project_is_not_owned_in_another_project(tmp_path):
    path = tmp_path / "serp.sqlite3"
    _registry(path)
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO serp_businesses VALUES (2,'other','Other business','web','Russia',1)"
    )
    conn.execute(
        "INSERT INTO serp_query_targets VALUES (20,2,'создание сайтов','Russia','RU','yandex','ru',1)"
    )
    conn.execute(
        "INSERT INTO serp_business_sites VALUES (6,2,'https://other.example','Other site',1,1,1)"
    )
    conn.execute(
        "INSERT INTO serp_position_snapshots VALUES "
        "(4,20,'2026-12-02T10:00:00+00:00',3,'https://demo.ru/page','Foreign project domain','yandex_search_api','{}')"
    )
    conn.commit()
    conn.close()

    result, sources = analyze_from_stores(
        path, business_id=2, target_id=20, site_id=None,
        date_from="2026-12-01", date_to="2026-12-31",
    )
    assert sources["serp_rows"][0]["is_owned"] is False
    assert sources["serp_rows"][0]["site_id"] is None
    assert result.metrics["average_position"] is None
    assert result.metrics["owned_site_position_count"] == 0


def test_ai_dispatcher_receives_context_and_data_quality(tmp_path):
    path = tmp_path / "serp.sqlite3"
    _registry(path)
    result, sources = analyze_from_stores(
        path, business_id=1, target_id=10, site_id=5,
        date_from="2026-12-01", date_to="2026-12-31",
    )
    assert result.context.project_name == "Demo business"
    assert result.context.keyword == "ремонт телевизоров"
    assert result.metrics["average_position"] == 4.0
    assert result.data_quality["read_only"] is True
    assert sources["source_counts"]["competitors"] == 1
    assert result.metrics["chatgpt_assisted_competitor_observations"] == 1
    assert result.metrics["chatgpt_assisted_organic"] == 1
    assert any(item["code"] == "chatgpt_competitor_snapshot" for item in result.findings)




def test_saved_snapshot_classifier_separates_facts_from_collection_issues():
    from serp_monitor.analytics_adapter import _build_saved_serp_event_sources

    sources = {
        "snapshot_headers": [
            {"snapshot_id": "old", "target_id": 10, "business_id": 1,
             "captured_at": "2026-12-24T10:00:00Z", "provider": "xmlstock",
             "status": "success", "reliability": "provider_measured", "organic_count": 3},
            {"snapshot_id": "new", "target_id": 10, "business_id": 1,
             "captured_at": "2026-12-25T10:00:00Z", "provider": "xmlstock",
             "status": "success", "reliability": "provider_measured", "organic_count": 3},
        ],
        "snapshot_results": [
            {"snapshot_id": "old", "result_type": "organic", "domain": "demo.ru",
             "position": 5, "result_url": "https://demo.ru/"},
            {"snapshot_id": "old", "result_type": "organic", "domain": "alpha.example",
             "position": 2, "result_url": "https://alpha.example/"},
            {"snapshot_id": "old", "result_type": "organic", "domain": "beta.example",
             "position": 7, "result_url": "https://beta.example/"},
            {"snapshot_id": "new", "result_type": "organic", "domain": "demo.ru",
             "position": 11, "result_url": "https://demo.ru/"},
            {"snapshot_id": "new", "result_type": "organic", "domain": "alpha.example",
             "position": 4, "result_url": "https://alpha.example/"},
            {"snapshot_id": "new", "result_type": "organic", "domain": "gamma.example",
             "position": 8, "result_url": "https://gamma.example/"},
        ],
        "owned_sites": [{"site_id": 5, "business_id": 1, "url": "https://demo.ru",
                         "domain": "demo.ru"}],
        "run_journal": [
            {"target_id": 10, "status": "partial", "provider": "xmlstock",
             "metadata_json": '{"warnings":["truncated"]}'},
            {"target_id": 10, "status": "error", "provider": "xmlstock",
             "error_type": "TimeoutError", "error_message": "timeout"},
        ],
    }
    options = {
        "businesses": [{"business_id": 1, "slug": "demo"}],
        "targets": [{"target_id": 10, "business_id": 1, "keyword": "ремонт телевизоров",
                     "location_name": "Armavir", "search_engine": "yandex"}],
    }
    _build_saved_serp_event_sources(sources, options)
    assert any(row["event_type"] == "owned_site_left_top10" for row in sources["serp_event_rows"])
    assert any(row["event_type"] == "competitor_disappeared" for row in sources["serp_event_rows"])
    assert {row["event_type"] for row in sources["collection_issue_rows"]} == {
        "incomplete_collection", "collection_error"
    }

def test_options_do_not_initialize_missing_database(tmp_path):
    path = tmp_path / "missing.sqlite3"
    assert load_analytics_options(path) == {
        "businesses": [], "targets": [], "sites": [], "assignments": []
    }
    assert not path.exists()


def test_keyword_report_filter_does_not_mix_campaign_totals(tmp_path, monkeypatch):
    registry = tmp_path / "serp.sqlite3"
    _registry(registry)
    report_path = tmp_path / "reports.sqlite3"
    conn = sqlite3.connect(report_path)
    conn.executescript("""
    CREATE TABLE serp_report_snapshots (
        snapshot_id TEXT PRIMARY KEY, report_name TEXT, date_from TEXT, date_to TEXT,
        campaign_filter TEXT, request_id TEXT, rows_count INTEGER, created_at TEXT
    );
    CREATE TABLE serp_report_rows (
        row_id INTEGER PRIMARY KEY, snapshot_id TEXT, report_date TEXT,
        campaign_id TEXT, campaign_name TEXT, impressions INTEGER, clicks INTEGER,
        cost NUMERIC, ctr NUMERIC, avg_cpc NUMERIC, raw_json TEXT
    );
    INSERT INTO serp_campaign_assignments VALUES ('123',1,'Campaign');
    INSERT INTO serp_report_snapshots VALUES ('a','CampaignReport','2026-12-01','2026-12-31','[]','','1','2026-12-31');
    INSERT INTO serp_report_rows VALUES (1,'a','2026-12-01','123','Campaign',100,10,20,10,2,'{}');
    INSERT INTO serp_report_snapshots VALUES ('b','SearchQueriesReport','2026-12-01','2026-12-31','[]','','1','2026-12-31');
    """)
    conn.execute(
        "INSERT INTO serp_report_rows VALUES (2,'b','2026-12-01','123','Campaign',10,2,3,20,1.5,?)",
        (json.dumps({"Query":"ремонт телевизоров","Conversions":1}),)
    )
    conn.commit()
    conn.close()

    from serp_monitor import analytics_adapter
    monkeypatch.setattr(analytics_adapter, "_report_connection", lambda _db: _sqlite_ro(report_path))
    campaign, query, errors = analytics_adapter._load_direct_rows(
        registry, campaign_ids=["123"], business_id=1, keyword=None,
        date_from="2026-12-01", date_to="2026-12-31", limit=100,
    )
    assert len(campaign) == 1 and len(query) == 1 and not errors
    assert query[0]["Query"] == "ремонт телевизоров"
    assert query[0]["matches_target_keyword"] is False
    campaign, query, errors = analytics_adapter._load_direct_rows(
        registry, campaign_ids=["123"], business_id=1, keyword="ремонт телевизоров",
        date_from="2026-12-01", date_to="2026-12-31", limit=100,
    )
    assert campaign == [] and len(query) == 1 and query[0]["Conversions"] == 1
    assert query[0]["matches_target_keyword"] is True


def test_search_query_insights_aggregate_goal_specific_conversions():
    from serp_monitor.analytics_adapter import _build_search_query_insights

    insights = _build_search_query_insights([
        {"raw_data": {
            "Query": "ремонт телевизоров армавир",
            "Impressions": "10", "Clicks": "2", "Cost": "4.50",
            "Conversions_580987584_LC": "1",
            "Conversions_561255158_LC": "2",
        }},
        {"raw_data": {
            "Query": "ремонт телевизоров армавир",
            "Impressions": "5", "Clicks": "1", "Cost": "1.50",
            "Conversions_580987584_LC": "0",
            "Conversions_561255158_LC": "1",
        }},
        {"raw_data": {
            "Query": "как отремонтировать телевизор",
            "Impressions": "4", "Clicks": "1", "Cost": "2.00",
            "Conversions_580987584_LC": "0",
            "Conversions_561255158_LC": "0",
        }},
    ])

    assert len(insights) == 2
    converted = next(item for item in insights if item["query"] == "ремонт телевизоров армавир")
    assert converted["impressions"] == 15
    assert converted["clicks"] == 3
    assert converted["cost"] == 6.0
    assert converted["goal_actions"] == 4
    assert converted["goal_conversions"] == {"580987584": 1.0, "561255158": 3.0}
    no_conversion = next(item for item in insights if item["query"] == "как отремонтировать телевизор")
    assert no_conversion["status"] == "Клики без конверсии"


def test_direct_report_filters_bind_like_patterns_for_postgres_compatibility(tmp_path, monkeypatch):
    registry = tmp_path / "serp.sqlite3"
    _registry(registry)

    class _Cursor:
        def fetchall(self):
            return []

    class _RecordingConnection:
        def __init__(self):
            self.calls = []

        def execute(self, sql, params=()):
            self.calls.append((sql, tuple(params)))
            return _Cursor()

    connection = _RecordingConnection()

    @contextmanager
    def _report_connection(_path):
        yield connection

    from serp_monitor import analytics_adapter
    monkeypatch.setattr(analytics_adapter, "_report_connection", _report_connection)

    analytics_adapter._load_direct_rows(
        registry, campaign_ids=[], business_id=None, keyword=None,
        date_from="2026-12-01", date_to="2026-12-31", limit=100,
    )
    sql, params = connection.calls[-1]
    assert "s.report_name NOT LIKE ?" in sql
    assert "%SearchQueries%" in params
    assert "%SearchQueries%" not in sql

    analytics_adapter._load_direct_rows(
        registry, campaign_ids=[], business_id=None, keyword="ремонт",
        date_from="2026-12-01", date_to="2026-12-31", limit=100,
    )
    sql, params = connection.calls[-1]
    assert "s.report_name LIKE ?" in sql
    assert "%SearchQueries%" in params
    assert "%SearchQueries%" not in sql

