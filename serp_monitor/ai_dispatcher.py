"""AI Dispatcher analytics core for Zmeelov.
Deterministic, dependency-free analysis of already collected rows.
No external API calls and no advertising mutations.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Iterable, Mapping

@dataclass(frozen=True)
class AnalysisContext:
    project_id: str = ""
    project_name: str = ""
    business_id: str = ""
    site_id: str = ""
    site_url: str = ""
    keyword: str = ""
    region: str = ""
    country_code: str = ""
    search_engine: str = ""
    language: str = ""
    period_from: str = ""
    period_to: str = ""

@dataclass
class AnalysisResult:
    context: AnalysisContext
    summary: str
    findings: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    data_quality: dict[str, Any] = field(default_factory=dict)
    dispatcher: dict[str, Any] = field(default_factory=dict)
    action_plan: list[dict[str, Any]] = field(default_factory=list)
    explanations: list[dict[str, Any]] = field(default_factory=list)

def _number(value: Any) -> float | None:
    if value is None or value == "": return None
    try:
        number = float(Decimal(str(value).replace(" ", "").replace(",", ".")))
        return number if number >= 0 else None
    except (InvalidOperation, ValueError, TypeError): return None

def _domain(url: str) -> str:
    value = str(url or "").strip().lower()
    value = value.split("://")[-1].split("/")[0].split("?")[0].split("#")[0]
    return value[4:] if value.startswith("www.") else value

def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None

def analyze_dataset(*, context: AnalysisContext, serp_rows: Iterable[Mapping[str, Any]] = (),
                    direct_rows: Iterable[Mapping[str, Any]] = (),
                    audit_rows: Iterable[Mapping[str, Any]] = (),
                    competitor_rows: Iterable[Mapping[str, Any]] = (),
                    serp_event_rows: Iterable[Mapping[str, Any]] = (),
                    owned_page_rows: Iterable[Mapping[str, Any]] = (),
                    competitor_page_rows: Iterable[Mapping[str, Any]] = (),
                    query_suggestion_rows: Iterable[Mapping[str, Any]] = (),
                    collection_issue_rows: Iterable[Mapping[str, Any]] = ()) -> AnalysisResult:
    """Analyze provided snapshots. ChatGPT-assisted SERP is excluded from rank averages."""
    serp, direct = [dict(x) for x in serp_rows], [dict(x) for x in direct_rows]
    audits, competitors = [dict(x) for x in audit_rows], [dict(x) for x in competitor_rows]
    serp_events = [dict(x) for x in serp_event_rows if bool(x.get("is_factual", True))]
    owned_pages = [dict(x) for x in owned_page_rows]
    competitor_pages = [dict(x) for x in competitor_page_rows]
    query_suggestions = [dict(x) for x in query_suggestion_rows if str(x.get("status") or "new") == "new"]
    collection_issues = [dict(x) for x in collection_issue_rows]
    assisted_competitors = [
        row for row in competitors
        if "chatgpt" in str(row.get("source") or "").lower()
        or "unverified_assistant" in str(row.get("rank_reliability") or "").lower()
    ]
    assisted_competitor_domains = {
        _domain(str(row.get("canonical_domain") or row.get("page_url") or ""))
        for row in assisted_competitors
    } - {""}
    assisted_competitor_organic = sum(1 for row in assisted_competitors if row.get("result_type") == "organic")
    assisted_competitor_ads = sum(1 for row in assisted_competitors if row.get("result_type") == "ad")
    owned_positions, legacy_positions, assisted, domains = [], [], 0, set()
    explicit_ownership_seen = False
    for row in serp:
        source = str(row.get("source") or row.get("method") or "").lower()
        reliability = str(row.get("rank_reliability") or "").lower()
        metadata = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
        if "chatgpt" in source or "unverified_assistant" in reliability:
            assisted += 1
        else:
            pos = _number(row.get("position"))
            if pos is not None:
                ownership_value = row.get("is_owned", metadata.get("is_owned"))
                if ownership_value is not None:
                    explicit_ownership_seen = True
                    if bool(ownership_value):
                        owned_positions.append(pos)
                else:
                    legacy_positions.append(pos)
        domain = _domain(str(row.get("url") or row.get("website") or row.get("domain") or ""))
        if domain: domains.add(domain)
    # Once explicit ownership flags exist, never average competitor ranks as if
    # they were the company's position. Legacy snapshots without flags remain usable.
    positions = owned_positions if explicit_ownership_seen else legacy_positions
    clicks, impressions, costs, conversions = [], [], [], []
    for row in direct:
        for dest, keys in ((clicks, ("Clicks", "clicks")), (impressions, ("Impressions", "impressions")),
                           (costs, ("Cost", "cost")), (conversions, ("Conversions", "conversions"))):
            value = _number(next((row[k] for k in keys if k in row), None))
            if value is not None: dest.append(value)
    total_clicks = sum(clicks) if clicks else None
    total_impressions = sum(impressions) if impressions else None
    total_cost = round(sum(costs), 2) if costs else None
    total_conversions = sum(conversions) if conversions else None
    ctr = round(total_clicks / total_impressions * 100, 2) if total_clicks is not None and total_impressions else None
    cpc = round(total_cost / total_clicks, 2) if total_cost is not None and total_clicks else None
    cpa = round(total_cost / total_conversions, 2) if total_cost is not None and total_conversions else None
    findings = []
    avg_position = _mean(positions)
    if avg_position is not None and avg_position > 10:
        findings.append({"code":"organic_visibility_low","severity":"high","title":"Слабая органическая видимость",
                         "detail":f"Средняя позиция по измеренным наблюдениям: {avg_position}.",
                         "action":"Проверить релевантность целевой страницы, конкурентов и внутреннюю перелинковку."})
    elif avg_position is not None and avg_position > 3:
        findings.append({"code":"organic_visibility_growth","severity":"medium","title":"Есть потенциал роста в органике",
                         "detail":f"Средняя позиция по измеренным наблюдениям: {avg_position}.",
                         "action":"Улучшить страницу и сниппет; проверить отличия от результатов выше."})
    if owned_positions:
        own_average = _mean(owned_positions)
        if own_average is not None and own_average > 10:
            findings.append({"code":"owned_site_visibility_low","severity":"high",
                             "title":"Собственные сайты слабо видны в органике",
                             "detail":f"Средняя позиция собственных сайтов по измеренным снимкам: {own_average}.",
                             "action":"Проверить посадочные страницы и релевантность запросу; не смешивать эти данные с позициями конкурентов."})
    visibility_strategy = None
    if not context.site_id:
        from .seo_strategy import build_owned_visibility_strategy
        visibility_strategy = build_owned_visibility_strategy(serp)
        strategy_metrics = visibility_strategy["metrics"]
        metrics_strategy_note = (
            f"Проверено целей: {strategy_metrics['queries_analyzed']}; "
            f"минимум два собственных сайта в ТОП-10: {strategy_metrics['queries_with_two_owned_sites_top10']}; "
            f"цель позиций 2 и 3 достигнута: {strategy_metrics['queries_with_preferred_positions_2_3']}."
        )
        if strategy_metrics["queries_without_owned_sites_top10"]:
            findings.append({
                "code": "owned_visibility_goal_missing",
                "severity": "high",
                "title": "Собственные сайты отсутствуют в ТОП-10 по части запросов",
                "detail": metrics_strategy_note,
                "action": "По каждому такому запросу проверить индексирование и релевантную страницу, сравнить её с фактическими страницами конкурентов и подготовить конкретный план улучшения.",
            })
        if strategy_metrics["queries_with_one_owned_site_top10"]:
            findings.append({
                "code": "owned_visibility_second_result_needed",
                "severity": "medium",
                "title": "Нужно усилить вторую собственную страницу в ТОП-10",
                "detail": metrics_strategy_note,
                "action": "Проверить наличие второй самостоятельной страницы проекта, отвечающей отдельному интенту; не создавать дубли и не ухудшать уже более высокую позицию.",
            })
        if strategy_metrics["queries_with_two_owned_sites_top10"] and strategy_metrics["queries_with_preferred_positions_2_3"] < strategy_metrics["queries_with_two_owned_sites_top10"]:
            findings.append({
                "code": "owned_visibility_positions_2_3_opportunity",
                "severity": "medium",
                "title": "Есть потенциал приблизить два собственных результата к позициям 2 и 3",
                "detail": metrics_strategy_note,
                "action": "Сопоставить страницы и конкурентов между ними; улучшать полезность, техническое состояние и внутреннюю перелинковку. Не перемещать результат с позиции №1 вниз ради формальной цели.",
            })
    else:
        metrics_strategy_note = "Стратегическая цель двух собственных результатов рассчитывается только в представлении всего проекта, без фильтра по одному сайту."

    if assisted:
        findings.append({"code":"assisted_serp_not_comparable","severity":"info","title":"Вспомогательные снимки выдачи",
                         "detail":f"Исключено из расчёта точной позиции: {assisted} наблюдений ChatGPT-assisted.",
                         "action":"Использовать для поиска конкурентов, не смешивать с измеренными позициями."})
    if total_cost is not None and total_cost > 0 and total_conversions == 0:
        findings.append({"code":"paid_spend_without_conversions","severity":"medium","title":"Расходы без зафиксированных конверсий",
                         "detail":f"Расход: {total_cost:.2f}; клики: {int(total_clicks or 0)}; конверсии: 0.",
                         "action":"Проверить передачу целей Метрики и период атрибуции; не отключать кампанию автоматически."})
    if total_impressions and total_clicks and ctr is not None and ctr < 1:
        findings.append({"code":"paid_ctr_low","severity":"medium","title":"Низкий CTR рекламы",
                         "detail":f"CTR по переданным строкам: {ctr}%.",
                         "action":"Сопоставить запросы с объявлениями и посадочными страницами."})
    for audit in audits:
        score = _number(audit.get("score"))
        issues = audit.get("issues") or audit.get("errors") or []
        if issues or str(audit.get("status") or "").lower() not in {"", "ok"} or (score is not None and score < 70):
            findings.append({"code":"site_audit_attention","severity":"high","title":"Технический аудит требует внимания",
                             "detail":str(audit.get("url") or audit.get("page_url") or context.site_url or "Страница"),
                             "action":"Разобрать конкретные ошибки аудита и исправлять по приоритету."})
    if assisted_competitors:
        findings.append({"code":"chatgpt_competitor_snapshot","severity":"info",
                         "title":"Снимки GPT включены в аналитику",
                         "detail":f"Учтено {len(assisted_competitors)} вспомогательных наблюдений по {len(assisted_competitor_domains)} доменам: органика — {assisted_competitor_organic}, реклама — {assisted_competitor_ads}.",
                         "action":"Использовать для изучения конкурентов и структуры выдачи; не трактовать позиции как подтверждённый замер Яндекса."})
    if competitors:
        competitor_domains = {_domain(str(r.get("website") or r.get("domain") or r.get("canonical_domain") or "")) for r in competitors} - {""}
        findings.append({"code":"competitor_landscape","severity":"info","title":"Конкурентное окружение учтено",
                         "detail":f"В наборе {len(competitor_domains)} уникальных доменов конкурентов.",
                         "action":"Сравнить их страницы и предложения с целевым сайтом по этому запросу."})

    event_labels = {
        "owned_site_left_top10": ("Критично: собственный сайт вышел из ТОП-10", "critical",
                                  "Проверить URL страницы, индексацию и сохранённый аудит; подготовить план восстановления."),
        "owned_site_position_declined": ("Позиция собственного сайта ухудшилась", "high",
                                         "Сопоставить аудит страницы, изменения контента и конкурирующие результаты."),
        "owned_site_entered_top10": ("Собственный сайт вошёл в ТОП-10", "info",
                                     "Зафиксировать удачную страницу и проверить, какие изменения могли помочь."),
        "competitor_position_improved": ("Конкурент усилил позиции", "medium",
                                         "Сравнить его страницу, структуру ответа и предложение с нашей посадочной."),
        "new_competitor": ("В выдаче появился новый конкурент", "medium",
                           "Проверить его страницу и определить, чем он отвечает на поисковый запрос."),
        "competitor_disappeared": ("Конкурент исчез из наблюдаемой выдачи", "info",
                                   "Проверить следующий полный снимок; не считать это устойчивым уходом без повторного подтверждения."),
        "competitor_position_declined": ("Позиция конкурента ухудшилась", "info",
                                         "Проверить, освободилось ли место для нашей страницы в следующем полном снимке."),
        "owned_site_position_improved": ("Позиция собственного сайта улучшилась", "info",
                                         "Зафиксировать положительную динамику и сохранить текущие удачные изменения."),
    }
    for event in serp_events:
        label = event_labels.get(str(event.get("event_type") or ""))
        if not label:
            continue
        title, severity, action = label
        findings.append({
            "code": str(event.get("event_type")), "severity": severity, "title": title,
            "detail": (
                f"{event.get('subject') or 'Сайт'}: "
                f"{event.get('old_position') if event.get('old_position') is not None else '—'} → "
                f"{event.get('new_position') if event.get('new_position') is not None else '—'}. "
                "Сравнение двух успешных снимков одного провайдера."
            ),
            "action": action,
            "evidence": {"older_snapshot_id": event.get("older_snapshot_id"),
                         "newer_snapshot_id": event.get("newer_snapshot_id")},
        })

    for page in owned_pages:
        health = page.get("page_health") if isinstance(page.get("page_health"), Mapping) else {}
        level = str(health.get("level") or "")
        if level not in {"critical", "weak", "attention"}:
            continue
        severity = "critical" if level == "critical" else "high" if level == "weak" else "medium"
        issues = health.get("issues") or []
        findings.append({
            "code": "owned_page_weak", "severity": severity,
            "title": "Слабая страница собственного сайта",
            "detail": (
                f"{page.get('business_name') or context.project_name}: "
                f"{page.get('url') or page.get('page_url') or context.site_url}. "
                f"On-page балл: {health.get('score') if health.get('score') is not None else 'не рассчитан'}; "
                + ("; ".join(map(str, issues[:5])) if issues else "есть замечания аудита.")
            ),
            "action": "Подготовить правки title, description, заголовков, содержания и индексации по конкретным замечаниям; перед публикацией проверить вручную.",
        })

    strong_competitors = []
    for page in competitor_pages:
        if str(page.get("status") or "") != "ok":
            continue
        report = page.get("report") if isinstance(page.get("report"), Mapping) else {}
        analysis = report.get("analysis") if isinstance(report.get("analysis"), Mapping) else {}
        score = _number(analysis.get("score", page.get("relevance_score")))
        if score is None or score < 70:
            continue
        strong_competitors.append(page)
        matched = analysis.get("matched_terms") or []
        findings.append({
            "code": "competitor_page_strength", "severity": "medium",
            "title": "Сильные on-page сигналы у конкурента",
            "detail": (
                f"{page.get('competitor_domain') or 'Конкурент'} · {page.get('page_url') or ''}. "
                f"Эвристический балл: {int(score)}; совпавшие части запроса: {', '.join(map(str, matched)) or 'не указаны'}."
            ),
            "action": "Сравнить полноту ответа, структуру заголовков и релевантность нашей страницы; использовать как ориентир, не копировать текст.",
        })

    if query_suggestions:
        top_suggestions = sorted(
            query_suggestions,
            key=lambda row: (_number(row.get("evidence_score")) or 0, _number(row.get("distinct_domains")) or 0),
            reverse=True,
        )[:5]
        phrases = ", ".join(str(row.get("keyword") or "") for row in top_suggestions if row.get("keyword"))
        findings.append({
            "code": "new_query_opportunities",
            "severity": "medium" if any((_number(row.get("evidence_score")) or 0) >= 50 for row in top_suggestions) else "info",
            "title": "Найдены новые поисковые фразы-кандидаты",
            "detail": phrases + ". Балл отражает повторяемость упоминаний в сохранённых SERP, а не частотность или объём спроса.",
            "action": "Проверить коммерческую релевантность и спрос отдельно; при согласии добавить фразу как неактивную цель мониторинга.",
        })

    if collection_issues:
        findings.append({
            "code": "serp_collection_quality", "severity": "medium",
            "title": "Есть проблемы или неполнота сбора SERP",
            "detail": (
                f"Ошибок: {sum(1 for row in collection_issues if row.get('event_type') == 'collection_error')}; "
                f"частичных сборов: {sum(1 for row in collection_issues if row.get('event_type') == 'incomplete_collection')}; "
                f"предупреждений: {sum(1 for row in collection_issues if row.get('event_type') == 'collection_warning')}. "
                "Эти события не трактуются как изменения позиций."
            ),
            "action": "Проверить журнал провайдера и повторить сбор только после выяснения причины; не делать выводов о потерянных конкурентах по неполному снимку.",
        })

    explanations: list[dict[str, Any]] = []
    explanation_event_types = {
        "owned_site_left_top10", "owned_site_entered_top10",
        "owned_site_position_declined", "owned_site_position_improved",
        "new_competitor", "competitor_disappeared",
        "competitor_position_improved", "competitor_position_declined",
    }
    for event in serp_events:
        event_type = str(event.get("event_type") or "")
        if event_type not in explanation_event_types:
            continue
        domain = _domain(str(event.get("subject") or ""))
        is_owned_event = event_type.startswith("owned_site_")
        matching_owned_page = next(
            (
                page for page in owned_pages
                if domain and (
                    _domain(str(page.get("url") or page.get("page_url") or "")) == domain
                    or _domain(str(page.get("url") or page.get("page_url") or "")).endswith("." + domain)
                )
            ),
            None,
        ) if is_owned_event else None
        own_health = (matching_owned_page or {}).get("page_health") or {}
        own_issues = [str(item) for item in (own_health.get("issues") or [])[:5]]

        matching_competitor_pages = []
        for page in competitor_pages:
            if str(page.get("status") or "").lower() != "ok":
                continue
            page_domain = _domain(str(page.get("competitor_domain") or page.get("page_url") or ""))
            if not domain or not (
                page_domain == domain or page_domain.endswith("." + domain)
                or (is_owned_event and page_domain)
            ):
                continue
            if context.keyword and page.get("keyword") and str(page.get("keyword")) != str(context.keyword):
                continue
            report = page.get("report") if isinstance(page.get("report"), Mapping) else {}
            analysis = report.get("analysis") if isinstance(report.get("analysis"), Mapping) else {}
            score = _number(analysis.get("score", page.get("relevance_score")))
            if score is None:
                continue
            matching_competitor_pages.append({
                "domain": str(page.get("competitor_domain") or page_domain),
                "url": str(page.get("page_url") or report.get("url") or ""),
                "score": score,
                "matched_terms": list(analysis.get("matched_terms") or [])[:8],
            })
        matching_competitor_pages.sort(key=lambda item: item["score"], reverse=True)
        competitor_evidence = matching_competitor_pages[:5]
        factors = []
        if own_issues:
            factors.append("В аудите собственной страницы обнаружено: " + "; ".join(own_issues) + ".")
        if own_health.get("score") is not None:
            factors.append(f"Оценка сохранённого аудита собственной страницы: {own_health.get('score')}/100.")
        if competitor_evidence:
            domains_text = ", ".join(
                f"{item['domain']} (on-page {int(item['score'])})"
                for item in competitor_evidence[:3]
            )
            factors.append(
                "В сохранённом анализе страниц конкурентов есть сигналы: " + domains_text
                + ". Это материал для сравнения, а не доказательство причины изменения позиции."
            )
        if event_type == "new_competitor":
            factors.append(
                "Домен впервые появился в зафиксированной верхней части выдачи; это не доказывает, "
                "что сайт новый или что он останется в выдаче."
            )
        elif event_type == "competitor_disappeared":
            factors.append(
                "Домен отсутствует в новом снимке верхней части выдачи; это не доказывает "
                "исчезновение сайта из поиска целиком."
            )
        elif event_type == "owned_site_entered_top10":
            factors.append("Собственный сайт вошёл в ТОП-10; зафиксируйте страницу и продолжайте наблюдение.")
        elif event_type == "owned_site_position_improved":
            factors.append("Зафиксирован рост позиции собственного сайта; причина роста пока не доказана.")
        elif event_type == "owned_site_left_top10":
            factors.append("Собственный сайт вышел из ТОП-10; проверьте страницу и качество новых снимков.")
        elif event_type == "owned_site_position_declined":
            factors.append("Зафиксировано снижение позиции собственного сайта; требуется проверка страницы и конкурентов.")
        elif event_type == "competitor_position_improved":
            factors.append("Конкурент поднялся выше в выдаче; сравните его страницу с нашей по этому запросу.")
        elif event_type == "competitor_position_declined":
            factors.append("Конкурент потерял позиции; это потенциальная возможность, но не гарантия роста нашего сайта.")
        if collection_issues:
            factors.append(
                "В периоде есть неполные или ошибочные сборы SERP; часть наблюдаемой динамики "
                "может быть неполной и требует повторного успешного снимка."
            )
        if not factors:
            factors.append(
                "В сохранённых данных недостаточно подтверждённых сигналов. "
                "Нужно проверить индексацию, изменения страницы, техническое состояние и ссылочный профиль."
            )
        explanations.append({
            "subject": event.get("subject") or "",
            "event_type": event_type,
            "old_position": event.get("old_position"),
            "new_position": event.get("new_position"),
            "possible_factors": " ".join(factors),
            "confidence": "гипотеза, не доказанная причина",
            "note": "Сопутствующие изменения и замечания не доказывают причинно-следственную связь.",
            "evidence": {
                "subject_domain": domain,
                "owned_page_url": str((matching_owned_page or {}).get("url") or (matching_owned_page or {}).get("page_url") or ""),
                "owned_page_health_score": own_health.get("score"),
                "owned_page_issues": own_issues,
                "competitor_pages": competitor_evidence,
                "collection_issues": [
                    str(item.get("event_type") or item.get("title") or "collection_issue")
                    for item in collection_issues[:5]
                ],
                "older_snapshot_id": event.get("older_snapshot_id"),
                "newer_snapshot_id": event.get("newer_snapshot_id"),
            },
        })

    priority_map = {"critical": "P1", "high": "P1", "medium": "P2", "info": "P3"}
    action_plan: list[dict[str, Any]] = []
    seen_actions: set[tuple[str, str]] = set()
    for finding in findings:
        action = str(finding.get("action") or "").strip()
        if not action:
            continue
        key = (str(finding.get("code") or ""), action)
        if key in seen_actions:
            continue
        seen_actions.add(key)
        action_plan.append({
            "priority": priority_map.get(str(finding.get("severity") or "info"), "P3"),
            "task": action, "reason": str(finding.get("title") or ""),
            "evidence": str(finding.get("detail") or ""),
            "requires_user_approval": True,
        })
    action_plan.sort(key=lambda row: row["priority"])

    metrics = {"serp_rows":len(serp),"measured_position_count":len(positions),"average_position":avg_position,
               "assisted_serp_rows":assisted,"unique_serp_domains":len(domains),
               "owned_site_position_count":len(owned_positions),
               "owned_site_average_position":_mean(owned_positions),"direct_rows":len(direct),
               "impressions":int(total_impressions) if total_impressions is not None else None,
               "clicks":int(total_clicks) if total_clicks is not None else None,"cost":total_cost,
               "conversions":total_conversions,"ctr_percent":ctr,"average_cpc":cpc,
               "cost_per_conversion":cpa,"audit_pages":len(audits),"competitor_observations":len(competitors),
               "chatgpt_assisted_competitor_observations":len(assisted_competitors),
               "chatgpt_assisted_competitor_domains":len(assisted_competitor_domains),
               "chatgpt_assisted_organic":assisted_competitor_organic,
               "chatgpt_assisted_ads":assisted_competitor_ads,
               "factual_serp_events":len(serp_events),
               "collection_issues":len(collection_issues),
               "weak_owned_pages":sum(1 for row in owned_pages if str((row.get("page_health") or {}).get("level") or "") in {"critical","weak","attention"}),
               "audited_competitor_pages":len(competitor_pages),
               "strong_competitor_pages":len(strong_competitors),
               "new_query_suggestions":len(query_suggestions),
               "owned_visibility_queries_analyzed": (
                   visibility_strategy["metrics"]["queries_analyzed"] if visibility_strategy else None
               ),
               "owned_visibility_two_sites_top10": (
                   visibility_strategy["metrics"]["queries_with_two_owned_sites_top10"] if visibility_strategy else None
               ),
               "owned_visibility_positions_2_3": (
                   visibility_strategy["metrics"]["queries_with_preferred_positions_2_3"] if visibility_strategy else None
               )}
    quality = {"has_serp":bool(serp),"has_measured_serp":bool(positions),"has_direct":bool(direct),
               "has_audit":bool(audits),"has_competitors":bool(competitors),
               "limitations":["Отсутствующие данные не считаются нулевыми.",
                              "ChatGPT-assisted позиции не включаются в среднюю позицию; такие наблюдения учитываются отдельно в конкурентной аналитике.",
                              "Нулевые конверсии могут означать отсутствие целей или задержку атрибуции.",
                              "Рекомендации не изменяют рекламные настройки."]}
    quality["factual_serp_events"] = len(serp_events)
    quality["collection_issues"] = len(collection_issues)
    quality["weak_owned_pages"] = metrics["weak_owned_pages"]
    quality["audited_competitor_pages"] = len(competitor_pages)
    quality["new_query_suggestions"] = len(query_suggestions)
    summary = (f"Проанализировано: SERP {len(serp)}, рекламных строк {len(direct)}, "
               f"страниц аудита {len(audits)}, наблюдений конкурентов {len(competitors)}. "
               f"Фактических изменений: {len(serp_events)}, проблем сбора: {len(collection_issues)}, "
               f"задач в плане: {len(action_plan)}.")
    result = AnalysisResult(context, summary, findings, metrics, quality,
                            {"mode":"deterministic_local","model":None,"external_api_called":False,"paid_route_used":False})
    result.action_plan = action_plan
    result.explanations = explanations
    if visibility_strategy is not None:
        result.dispatcher["owned_visibility_strategy"] = visibility_strategy
    return result

class AIDispatcher:
    """Policy-first router. External provider calls require explicit opt-in."""
    def __init__(self, providers: Mapping[str, Callable[[dict[str, Any]], str]] | None = None):
        self._providers = dict(providers or {})
    def analyze(self, payload: dict[str, Any], *, preferred: str = "local",
                allow_external: bool = False) -> dict[str, Any]:
        if preferred == "local" or not allow_external:
            return {"mode":"deterministic_local","model":None,"external_api_called":False,"paid_route_used":False}
        provider = self._providers.get(preferred)
        if provider is None:
            return {"mode":"deterministic_local","model":None,"external_api_called":False,
                    "paid_route_used":False,"fallback_reason":"provider_unavailable_or_not_configured"}
        text = provider(payload)
        return {"mode":"external_assisted","model":preferred,"external_api_called":True,
                "paid_route_used":False,"analysis_text":str(text)}
