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
                    competitor_rows: Iterable[Mapping[str, Any]] = ()) -> AnalysisResult:
    """Analyze provided snapshots. ChatGPT-assisted SERP is excluded from rank averages."""
    serp, direct = [dict(x) for x in serp_rows], [dict(x) for x in direct_rows]
    audits, competitors = [dict(x) for x in audit_rows], [dict(x) for x in competitor_rows]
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
               "chatgpt_assisted_ads":assisted_competitor_ads}
    quality = {"has_serp":bool(serp),"has_measured_serp":bool(positions),"has_direct":bool(direct),
               "has_audit":bool(audits),"has_competitors":bool(competitors),
               "limitations":["Отсутствующие данные не считаются нулевыми.",
                              "ChatGPT-assisted позиции не включаются в среднюю позицию; такие наблюдения учитываются отдельно в конкурентной аналитике.",
                              "Нулевые конверсии могут означать отсутствие целей или задержку атрибуции.",
                              "Рекомендации не изменяют рекламные настройки."]}
    summary = (f"Проанализировано: SERP {len(serp)}, рекламных строк {len(direct)}, "
               f"страниц аудита {len(audits)}, наблюдений конкурентов {len(competitors)}. "
               f"Рекомендаций: {len(findings)}.")
    return AnalysisResult(context, summary, findings, metrics, quality,
                          {"mode":"deterministic_local","model":None,"external_api_called":False,"paid_route_used":False})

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
