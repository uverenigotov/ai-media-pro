from serp_monitor.ai_dispatcher import AIDispatcher, AnalysisContext, analyze_dataset

def test_assisted_yandex_rows_are_excluded_from_measured_positions():
    result = analyze_dataset(context=AnalysisContext(project_name="ArmavirteleRemont"),
        serp_rows=[{"position":2,"url":"https://a.example","source":"serpapi"},
                   {"position":1,"url":"https://b.example","source":"chatgpt_assisted"}])
    assert result.metrics["average_position"] == 2
    assert result.metrics["assisted_serp_rows"] == 1
    assert result.dispatcher["external_api_called"] is False

def test_direct_metrics_and_no_conversion_warning():
    result = analyze_dataset(context=AnalysisContext(),
        direct_rows=[{"Impressions":"1000","Clicks":"20","Cost":"100.00","Conversions":"0"}])
    assert result.metrics["ctr_percent"] == 2
    assert result.metrics["average_cpc"] == 5
    assert result.metrics["cost_per_conversion"] is None
    assert any(x["code"] == "paid_spend_without_conversions" for x in result.findings)

def test_missing_data_is_not_treated_as_zero():
    result = analyze_dataset(context=AnalysisContext())
    assert result.metrics["ctr_percent"] is None
    assert result.metrics["average_position"] is None
    assert result.data_quality["has_direct"] is False

def test_dispatcher_requires_opt_in():
    called = []
    dispatcher = AIDispatcher({"gemini":lambda payload: called.append(payload) or "ok"})
    result = dispatcher.analyze({"x":1}, preferred="gemini", allow_external=False)
    assert result["mode"] == "deterministic_local" and called == []

def test_dispatcher_calls_only_explicitly_enabled_provider():
    called = []
    dispatcher = AIDispatcher({"approved_gateway":lambda payload: called.append(payload) or "summary"})
    result = dispatcher.analyze({"x":1}, preferred="approved_gateway", allow_external=True)
    assert result["analysis_text"] == "summary"
    assert result["external_api_called"] is True and len(called) == 1




def test_ai_analyst_prioritizes_owned_top10_loss_and_builds_hypotheses_and_plan():
    result = analyze_dataset(
        context=AnalysisContext(project_name="ArmavirteleRemont"),
        serp_event_rows=[{
            "event_type": "owned_site_left_top10", "subject": "armavirteleremont.ru",
            "old_position": 5, "new_position": 11, "is_factual": True,
            "older_snapshot_id": "old", "newer_snapshot_id": "new",
        }],
        owned_page_rows=[{
            "business_name": "Армавиртелеремонт", "url": "https://armavirteleremont.ru/",
            "page_health": {"level": "weak", "score": 45, "issues": ["Не найден H1.", "Мало текстового содержания."]},
        }],
        competitor_page_rows=[{
            "status": "ok", "competitor_domain": "competitor.example",
            "page_url": "https://competitor.example/service",
            "report": {"analysis": {"score": 85, "matched_terms": ["ремонт", "телевизоров"]}},
        }],
        query_suggestion_rows=[{
            "status": "new", "keyword": "ремонт матриц телевизоров",
            "evidence_score": 65, "distinct_domains": 3,
        }],
        collection_issue_rows=[{"event_type": "incomplete_collection", "is_factual": False}],
    )
    assert any(item["code"] == "owned_site_left_top10" for item in result.findings)
    assert any(item["code"] == "owned_page_weak" for item in result.findings)
    assert any(item["code"] == "competitor_page_strength" for item in result.findings)
    assert any(item["code"] == "new_query_opportunities" for item in result.findings)
    assert any(item["code"] == "serp_collection_quality" for item in result.findings)
    assert result.explanations[0]["confidence"] == "гипотеза, не доказанная причина"
    assert result.explanations[0]["evidence"]["owned_page_issues"] == ["Не найден H1.", "Мало текстового содержания."]
    assert result.explanations[0]["evidence"]["competitor_pages"][0]["domain"] == "competitor.example"
    assert result.explanations[0]["evidence"]["collection_issues"] == ["incomplete_collection"]
    assert result.action_plan[0]["priority"] == "P1"
    assert all(item["requires_user_approval"] for item in result.action_plan)
    assert result.dispatcher["external_api_called"] is False
    assert result.dispatcher["paid_route_used"] is False

def test_competitor_movement_gets_specific_page_evidence_explanation():
    result = analyze_dataset(
        context=AnalysisContext(project_name="Demo", keyword="ремонт телевизоров"),
        serp_event_rows=[{
            "event_type": "competitor_position_improved",
            "subject": "competitor.example",
            "old_position": 8,
            "new_position": 3,
            "is_factual": True,
        }],
        competitor_page_rows=[{
            "status": "ok",
            "competitor_domain": "competitor.example",
            "page_url": "https://competitor.example/tv-repair",
            "keyword": "ремонт телевизоров",
            "report": {"analysis": {"score": 88, "matched_terms": ["ремонт телевизоров", "цены"]}},
        }],
    )
    explanation = result.explanations[0]
    assert explanation["event_type"] == "competitor_position_improved"
    assert explanation["evidence"]["competitor_pages"][0]["domain"] == "competitor.example"
    assert "поднялся выше" in explanation["possible_factors"]
    assert explanation["confidence"] == "гипотеза, не доказанная причина"


def test_ai_explanation_does_not_match_owned_pages_by_domain_substring():
    result = analyze_dataset(
        context=AnalysisContext(project_name="Demo"),
        serp_event_rows=[{
            "event_type": "owned_site_left_top10",
            "subject": "example.com",
            "old_position": 4,
            "new_position": 12,
            "is_factual": True,
        }],
        owned_page_rows=[{
            "url": "https://notexample.com/",
            "page_health": {"level": "weak", "score": 20, "issues": ["Не найден H1."]},
        }],
    )
    explanation = result.explanations[0]
    assert explanation["evidence"]["owned_page_url"] == ""
    assert explanation["evidence"]["owned_page_issues"] == []
    assert "Не найден H1." not in explanation["possible_factors"]


def test_missing_direct_metrics_remain_unknown():
    result = analyze_dataset(
        context=AnalysisContext(),
        direct_rows=[{"Clicks": 3, "Impressions": 100, "Cost": 12}],
    )
    assert result.metrics["conversions"] is None
    assert result.metrics["cost_per_conversion"] is None
    assert not any(item["code"] == "paid_spend_without_conversions" for item in result.findings)


def test_chatgpt_competitor_observations_are_counted_separately_from_measured_ranks():
    result = analyze_dataset(
        context=AnalysisContext(search_engine="yandex"),
        serp_rows=[{"position": 4, "url": "https://owned.example", "source": "yandex_search_api"}],
        competitor_rows=[{
            "source": "chatgpt_assisted",
            "rank_reliability": "unverified_assistant_observation",
            "result_type": "organic",
            "position": 1,
            "canonical_domain": "competitor.example",
        }],
    )
    assert result.metrics["average_position"] == 4
    assert result.metrics["chatgpt_assisted_competitor_observations"] == 1
    assert result.metrics["chatgpt_assisted_competitor_domains"] == 1
    assert result.metrics["chatgpt_assisted_organic"] == 1
    assert any(item["code"] == "chatgpt_competitor_snapshot" for item in result.findings)

def test_owned_site_positions_are_reported_separately():
    result = analyze_dataset(
        context=AnalysisContext(project_name="ArmavirteleRemont"),
        serp_rows=[
            {"position": 3, "url": "https://owned.example/", "source": "serpapi",
             "is_owned": True},
            {"position": 8, "url": "https://competitor.example/", "source": "serpapi",
             "is_owned": False},
        ],
    )
    assert result.metrics["average_position"] == 3
    assert result.metrics["owned_site_position_count"] == 1
    assert result.metrics["owned_site_average_position"] == 3

def test_competitor_positions_are_not_used_as_company_average_when_ownership_is_explicit():
    result = analyze_dataset(
        context=AnalysisContext(),
        serp_rows=[
            {"position": 2, "url": "https://competitor.example/", "source": "serpapi",
             "is_owned": False},
        ],
    )
    assert result.metrics["average_position"] is None
    assert result.metrics["measured_position_count"] == 0
