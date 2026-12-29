"""Read-only UI for optional Yandex Metrica and Webmaster sources."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit


def _safe_number(value: Any) -> float:
    try:
        return max(0.0, float(str(value or "0").replace(" ", "").replace(",", ".")))
    except (TypeError, ValueError):
        return 0.0



def _is_webmaster_host_unverified_error(exc: Exception) -> bool:
    """Recognize Yandex's host-verification denial in either API error format."""
    message = str(exc).casefold().replace("-", "_").replace(" ", "_")
    return "host_not_verified" in message or "host_is_not_verified" in message

def _metric_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in report.get("data") or []:
        dimensions = item.get("dimensions") or []
        metrics = item.get("metrics") or []
        row: dict[str, Any] = {
            "Сегмент": " / ".join(
                str(value.get("name") or value.get("id") or "")
                for value in dimensions if isinstance(value, dict)
            ) or "Итого"
        }
        for index, value in enumerate(metrics):
            row[f"Метрика {index + 1}"] = value
        rows.append(row)
    if not rows and report.get("totals"):
        rows.append({
            "Сегмент": "Итого",
            **{f"Метрика {index + 1}": value for index, value in enumerate(report["totals"])},
        })
    return rows


def _webmaster_query_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in payload.get("text_indicator_to_statistics") or []:
        indicator = item.get("text_indicator") or {}
        complementary = item.get("popular_complementary_indicator") or {}
        totals: dict[str, float] = {}
        counts: dict[str, int] = {}
        for statistic in item.get("statistics") or []:
            field = str(statistic.get("field") or "")
            try:
                value = float(statistic.get("value") or 0)
            except (TypeError, ValueError):
                value = 0.0
            totals[field] = totals.get(field, 0.0) + value
            counts[field] = counts.get(field, 0) + 1
        rows.append({
            "Запрос / URL": indicator.get("value") or "—",
            "Связанный URL / запрос": complementary.get("value") or "—",
            "Показы": round(totals.get("IMPRESSIONS", 0)),
            "Клики": round(totals.get("CLICKS", 0)),
            "Средняя позиция": round(
                totals.get("POSITION", 0) / max(1, counts.get("POSITION", 0)), 2
            ),
            "Средний CTR": round(
                totals.get("CTR", 0) / max(1, counts.get("CTR", 0)), 2
            ),
        })
    return rows


def attach_external_source_insights(
    result: Any,
    session_state: Any,
    business_id: int | None,
) -> dict[str, int]:
    """Attach persisted or current-session read-only external snapshots to AI findings."""
    counts = {"metrika": 0, "webmaster_queries": 0}
    metrika = (
        session_state.get("metrika")
        or session_state.get("metrika_snapshot")
        or session_state.get("zmeelov_metrika_snapshot")
    )
    if metrika and metrika.get("business_id") == business_id:
        report = metrika.get("report") or {}
        metrics = metrika.get("metrics") or []
        totals = report.get("totals") or []
        total_by_metric = {
            metric: totals[index]
            for index, metric in enumerate(metrics)
            if index < len(totals)
        }
        goals = metrika.get("goals") or []
        goal_names = {
            str(goal.get("id")): str(goal.get("name") or goal.get("id"))
            for goal in goals
        }
        goal_totals = {
            goal_names.get(metric.split("goal", 1)[1].split("reaches", 1)[0], metric): value
            for metric, value in total_by_metric.items()
            if metric.startswith("ym:s:goal") and metric.endswith("reaches")
        }
        result.dispatcher["metrika_read_only"] = {
            "counter_id": metrika.get("counter_id"),
            "date_from": metrika.get("date_from"),
            "date_to": metrika.get("date_to"),
            "goals": goals,
            "totals_by_metric": total_by_metric,
            "traffic_source_rows": _metric_rows(report),
        }
        if "ym:s:visits" in total_by_metric:
            result.metrics["metrika_visits"] = total_by_metric["ym:s:visits"]
        if "ym:s:users" in total_by_metric:
            result.metrics["metrika_users"] = total_by_metric["ym:s:users"]
        if "ym:s:pageviews" in total_by_metric:
            result.metrics["metrika_pageviews"] = total_by_metric["ym:s:pageviews"]
        if goal_totals:
            result.dispatcher["metrika_read_only"]["goal_totals"] = goal_totals
        result.findings.append({
            "code": "metrika_site_analytics",
            "severity": "low",
            "title": "Подключена статистика Яндекс Метрики",
            "detail": (
                f"Визиты: {total_by_metric.get('ym:s:visits', '—')}; "
                f"пользователи: {total_by_metric.get('ym:s:users', '—')}; "
                f"просмотры: {total_by_metric.get('ym:s:pageviews', '—')}; "
                f"цели: {goal_totals or 'нет данных'}."
            ),
            "action": (
                "Сопоставить источники трафика и достижения целей с поисковыми запросами "
                "Директа и органическими запросами Вебмастера."
            ),
        })
        counts["metrika"] = len(report.get("data") or [])

    webmaster = (
        session_state.get("webmaster")
        or session_state.get("webmaster_snapshot")
        or session_state.get("zmeelov_webmaster_snapshot")
    )
    if webmaster and webmaster.get("business_id") == business_id:
        summary = webmaster.get("summary") or {}
        query_rows = _webmaster_query_rows(webmaster.get("queries") or {})
        result.dispatcher["webmaster_read_only"] = {
            "site_url": webmaster.get("site_url"),
            "host_id": webmaster.get("host_id"),
            "summary": summary,
            "organic_queries": query_rows[:100],
        }
        result.metrics["webmaster_search_queries"] = len(query_rows)
        result.metrics["webmaster_indexed_pages"] = summary.get("searchable_pages_count")
        result.metrics["webmaster_excluded_pages"] = summary.get("excluded_pages_count")
        problems = summary.get("site_problems") or {}
        problem_items = (
            list(problems.items()) if isinstance(problems, dict)
            else [(str(item), 1) for item in problems] if isinstance(problems, list)
            else []
        )
        if any(str(key).upper() in {"FATAL", "CRITICAL"} and _safe_number(value) > 0
               for key, value in problem_items):
            result.findings.append({
                "code": "webmaster_indexing_critical",
                "severity": "high",
                "title": "В Яндекс Вебмастере есть критичные проблемы сайта",
                "detail": str(problems),
                "action": (
                    "Открыть диагностику Вебмастера и устранить критичные ошибки "
                    "индексации до изменения рекламных настроек."
                ),
            })
        for row in query_rows[:15]:
            impressions = _safe_number(row.get("Показы"))
            clicks = _safe_number(row.get("Клики"))
            position = _safe_number(row.get("Средняя позиция"))
            if impressions <= 0:
                continue
            query = str(row.get("Запрос / URL") or "")
            landing = str(row.get("Связанный URL / запрос") or "")
            if position > 10:
                action = (
                    "Проверить релевантность этой страницы запросу, полноту ответа, "
                    "внутренние ссылки и технические факторы индексации."
                )
                severity = "high"
            elif clicks <= 0:
                action = (
                    "Проверить Title и Description: показы есть, кликов нет; "
                    "предложить улучшение сниппета через предварительный просмотр."
                )
                severity = "medium"
            else:
                action = (
                    "Сохранить страницу как органический результат и отслеживать "
                    "изменение позиции и кликов после следующих публикаций."
                )
                severity = "low"
            result.findings.append({
                "code": "webmaster_organic_query",
                "severity": severity,
                "title": f"Органический запрос: {query}",
                "detail": (
                    f"URL: {landing}; показы: {impressions}; клики: {clicks}; "
                    f"средняя позиция за доступные даты: {position}."
                ),
                "action": action,
            })
            result.action_plan.append({
                "priority": severity,
                "task": f"Проверить страницу {landing} по запросу «{query}»",
                "reason": action,
                "evidence": (
                    f"Яндекс Вебмастер: {impressions} показов, {clicks} кликов, "
                    f"средняя позиция {position}."
                ),
                "confirmation": "Требуется",
            })
        counts["webmaster_queries"] = len(query_rows)
    return counts


def render_external_search_sources(
    st: Any,
    *,
    db_path: str,
    businesses: list[dict[str, Any]],
    business_id: int | None,
    site_id: int | None,
    project_sites: list[dict[str, Any]],
    selected_site: dict[str, Any] | None,
    date_from: Any,
    date_to: Any,
) -> None:
    """Render opt-in, read-only Metrica and Webmaster API refresh controls."""
    import os

    business = next(
        (item for item in businesses if business_id is not None
         and int(item.get("business_id") or 0) == int(business_id)),
        None,
    )
    site = selected_site or next(
        (item for item in project_sites if item.get("is_primary")),
        project_sites[0] if project_sites else None,
    )
    from .metrika_api import YandexMetrikaConfig
    from .webmaster_api import YandexWebmasterConfig
    from .external_analytics_store import load_external_analytics_status

    metrika_configured = YandexMetrikaConfig.from_env(st.secrets) is not None
    webmaster_configured = YandexWebmasterConfig.from_env(st.secrets) is not None
    try:
        source_status = load_external_analytics_status(
            db_path, business_id=int(business_id),
            site_id=int(site_id) if site_id is not None else None,
        )
    except Exception:
        source_status = {}

    st.markdown("#### Органическая аналитика: Метрика и Вебмастер")
    st.caption(
        "Единый контроль источников. Все запросы к Метрике и Вебмастеру выполняются "
        "только на чтение; рекламные настройки не затрагиваются."
    )
    status_columns = st.columns(2)
    for column, source, title, configured in (
        (status_columns[0], "metrika", "Яндекс Метрика", metrika_configured),
        (status_columns[1], "webmaster", "Яндекс Вебмастер", webmaster_configured),
    ):
        with column:
            st.markdown(f"**{title}**")
            if not configured:
                st.warning("OAuth-токен не найден в Secrets.")
            else:
                st.caption("OAuth-токен задан; доступ API подтверждается успешным запросом.")
            saved = source_status.get(source)
            if saved:
                period_text = (
                    f" · {saved['date_from']} — {saved['date_to']}"
                    if saved.get("date_from") or saved.get("date_to") else ""
                )
                st.success(
                    f"Последнее успешное получение: {saved['created_at']}{period_text}. "
                    f"{saved['detail']}."
                )
            else:
                st.info("Успешных снимков в хранилище пока нет.")

    with st.expander("Яндекс Метрика — цели и посещаемость сайта", expanded=False):
        from .metrika_api import YandexMetrikaClient, YandexMetrikaConfig

        secret_counter = ""
        try:
            secret_counter = str(st.secrets.get("YANDEX_METRIKA_COUNTER_ID", "") or "").strip()
        except Exception:
            pass
        default_counter = (
            secret_counter
            or os.getenv("YANDEX_METRIKA_COUNTER_ID", "").strip()
        )
        if not default_counter and business:
            name = str(business.get("name") or business.get("slug") or "").casefold()
            if "армавир" in name or "armavir" in name:
                default_counter = "109234230"
        counter_id = st.text_input(
            "ID счётчика сайта", value=default_counter,
            key="zmeelov_metrika_counter_id",
        )
        config = YandexMetrikaConfig.from_env(st.secrets)
        if not config:
            st.warning(
                "Для подключения добавьте YANDEX_METRIKA_TOKEN в Secrets. "
                "Токен должен иметь доступ metrika:read."
            )
        elif st.button(
            "Получить цели и статистику Метрики",
            key="zmeelov_metrika_refresh",
        ):
            try:
                if not date_from or not date_to:
                    st.warning("Выберите период анализа.")
                else:
                    client = YandexMetrikaClient(config)
                    with st.spinner("Читаю цели и статистику Яндекс Метрики…"):
                        goals = client.get_counter_goals(counter_id)
                        goal_ids = [
                            str(goal["id"]) for goal in goals
                            if str(goal.get("id") or "").isdigit()
                        ]
                        metrics = [
                            "ym:s:visits", "ym:s:users", "ym:s:pageviews",
                            "ym:s:bounceRate", "ym:s:avgVisitDurationSeconds",
                            *client.goal_metrics(goal_ids[:15]),
                        ]
                        report = client.get_report(
                            counter_id,
                            date_from=date_from.isoformat(),
                            date_to=date_to.isoformat(),
                            metrics=metrics,
                            dimensions=["ym:s:trafficSource"],
                            limit=1000,
                        )
                    from .external_analytics_store import save_external_analytics_snapshot
                    snapshot_payload = {
                        "counter_id": str(counter_id),
                        "goals": goals,
                        "metrics": metrics,
                        "report": report,
                    }
                    snapshot_id = save_external_analytics_snapshot(
                        db_path,
                        source="metrika",
                        business_id=int(business_id),
                        site_id=int(site_id) if site_id is not None else (
                            int((site or {}).get("site_id")) if (site or {}).get("site_id") else None
                        ),
                        date_from=date_from.isoformat(),
                        date_to=date_to.isoformat(),
                        payload=snapshot_payload,
                    )
                    st.session_state["zmeelov_metrika_snapshot"] = {
                        "business_id": business_id,
                        "counter_id": str(counter_id),
                        "date_from": date_from.isoformat(),
                        "date_to": date_to.isoformat(),
                        "goals": goals,
                        "metrics": metrics,
                        "report": report,
                        "snapshot_id": snapshot_id,
                    }
                    st.success(
                        f"Метрика ответила: найдено целей — {len(goals)}, "
                        f"строк статистики — {len(report.get('data') or [])}."
                    )
            except Exception as exc:
                st.error(f"Не удалось получить данные Метрики: {type(exc).__name__}: {exc}")

        metrika_data = st.session_state.get("zmeelov_metrika_snapshot")
        if metrika_data and metrika_data.get("business_id") == business_id:
            st.caption(
                f"Счётчик {metrika_data['counter_id']} · "
                f"{metrika_data['date_from']} — {metrika_data['date_to']}"
            )
            st.markdown("**Цели счётчика**")
            st.dataframe([{
                "ID": goal.get("id"),
                "Цель": goal.get("name"),
                "Тип": goal.get("type"),
                "Статус": goal.get("status"),
                "Цена": goal.get("default_price"),
            } for goal in metrika_data.get("goals") or []],
                use_container_width=True, hide_index=True)
            st.markdown("**Статистика по источникам трафика**")
            st.dataframe(
                _metric_rows(metrika_data.get("report") or {}),
                use_container_width=True, hide_index=True,
            )


    with st.expander("Яндекс Вебмастер — органические запросы и индексация", expanded=False):
        from .webmaster_api import YandexWebmasterClient, YandexWebmasterConfig
        from .external_analytics_store import (
            load_webmaster_api_block,
            save_webmaster_api_block,
        )

        config = YandexWebmasterConfig.from_env(st.secrets)

        # The Webmaster host is selected explicitly here, rather than silently
        # inheriting whichever project happens to be active in the main registry.
        webmaster_sites = [
            {
                "label": "Армавиртелеремонт — ремонт LED TV",
                "url": "https://armavirteleremont.github.io/remontledtv/",
                "business_match": ("армавир", "armavir"),
            },
            {
                "label": "Vibe Coding",
                "url": "https://uverenigotov.github.io/vibe-coding/",
                "business_match": ("vibe",),
            },
        ]
        site_labels = [item["label"] for item in webmaster_sites]
        current_url = str((site or {}).get("url") or "").rstrip("/") + "/"
        default_index = next(
            (index for index, item in enumerate(webmaster_sites)
             if item["url"].rstrip("/") + "/" == current_url),
            0 if business and any(
                marker in str(business.get("name") or business.get("slug") or "").casefold()
                for marker in ("армавир", "armavir")
            ) else 1,
        )
        selected_label = st.radio(
            "Какой сайт проверять в Яндекс Вебмастере?",
            options=site_labels,
            index=default_index,
            key="zmeelov_webmaster_site_choice",
        )
        webmaster_site = next(item for item in webmaster_sites if item["label"] == selected_label)
        site_url = webmaster_site["url"]
        domain = urlsplit(site_url).hostname or ""

        # Preserve the registry identifiers when the chosen URL is already registered.
        normalized_url = site_url.rstrip("/")
        matching_site = next(
            (item for item in project_sites
             if str(item.get("url") or "").rstrip("/") == normalized_url),
            None,
        )
        selected_business = business
        if matching_site:
            matching_business_id = matching_site.get("business_id")
            selected_business = next(
                (item for item in businesses
                 if matching_business_id is not None
                 and int(item.get("business_id") or 0) == int(matching_business_id)),
                business,
            )
        else:
            marker = " ".join(webmaster_site["business_match"])
            selected_business = next(
                (item for item in businesses
                 if any(part in str(item.get("name") or item.get("slug") or "").casefold()
                        for part in webmaster_site["business_match"])),
                business,
            )
        webmaster_business_id = (
            int((matching_site or {}).get("business_id"))
            if (matching_site or {}).get("business_id") is not None
            else int(selected_business.get("business_id"))
            if selected_business and selected_business.get("business_id") is not None
            else None
        )
        webmaster_site_id = (
            int(matching_site.get("site_id"))
            if matching_site and matching_site.get("site_id") is not None
            else None
        )
        st.caption(f"Сайт для проверки: {site_url}")
        webmaster_api_block = None
        if webmaster_business_id is not None:
            try:
                webmaster_api_block = load_webmaster_api_block(
                    db_path,
                    business_id=webmaster_business_id,
                    site_id=webmaster_site_id,
                    domain=domain,
                )
            except Exception:
                # A status-store problem must not prevent the rest of Zmeelov from working.
                webmaster_api_block = None
        if webmaster_api_block:
            st.info(
                "Аналитика Яндекс Вебмастера для этого хоста временно не запрашивается: "
                "API ранее сообщил, что права на управление хостом не подтверждены. "
                "Повторная попытка будет доступна после окончания паузы; сайт при этом "
                "может индексироваться. Метрика и SERP продолжают работать."
            )
        if not config:
            st.warning(
                "Для подключения добавьте YANDEX_WEBMASTER_TOKEN в Secrets. "
                "Для чтения аналитики нужны права webmaster:hostinfo; подтверждение прав на управление сайтом не проверяется."
            )
        elif st.button(
            "Получить органические запросы и состояние индексации",
            key="zmeelov_webmaster_refresh",
            disabled=bool(webmaster_api_block),
        ):
            try:
                if not domain:
                    st.warning("У выбранного сайта не определён домен.")
                elif webmaster_business_id is None:
                    st.error(
                        "Не удалось сопоставить выбранный сайт с отдельным проектом в реестре "
                        "Змеелова. Снимок не сохранён, чтобы не смешать данные двух сайтов."
                    )
                else:
                    client = YandexWebmasterClient(config)
                    with st.spinner("Читаю поисковую аналитику Яндекс Вебмастера…"):
                        # Resolve the account and host once per Streamlit session.
                        # Do not request or inspect the host's verified flag: it is
                        # unrelated to whether the public search crawler indexes it.
                        identity_cache = st.session_state.get("zmeelov_webmaster_identity") or {}
                        identity = identity_cache.get(domain)
                        if identity:
                            user_id = identity["user_id"]
                            host_id = identity["host_id"]
                        else:
                            user = client.get_user()
                            user_id = user.get("user_id") or user.get("id")
                            if not user_id:
                                raise ValueError("Яндекс Вебмастер не вернул user_id.")
                            hosts = client.get_hosts(user_id)
                            matched_host = client.find_host(hosts, domain)
                            if not matched_host:
                                raise ValueError(
                                    f"Сайт {domain} отсутствует в списке сайтов этого OAuth-пользователя."
                                )
                            host_id = str(matched_host.get("host_id") or "")
                            if not host_id:
                                raise ValueError("Яндекс Вебмастер не вернул host_id для выбранного сайта.")
                            identity_cache[domain] = {
                                "user_id": user_id,
                                "host_id": host_id,
                            }
                            st.session_state["zmeelov_webmaster_identity"] = identity_cache

                        summary = client.get_host_summary(user_id, host_id)
                        query_data = client.get_query_analytics(
                            user_id, host_id, limit=500,
                            text_indicator="QUERY",
                            search_location="WEB_LOCATION",
                        )
                        from .external_analytics_store import save_external_analytics_snapshot
                        snapshot_payload = {
                            "site_url": site_url,
                            "host_id": host_id,
                            "summary": summary,
                            "queries": query_data,
                        }
                        snapshot_id = save_external_analytics_snapshot(
                            db_path,
                            source="webmaster",
                            business_id=int(webmaster_business_id),
                            site_id=webmaster_site_id,
                            date_from="",
                            date_to="",
                            payload=snapshot_payload,
                        )
                        st.session_state["zmeelov_webmaster_snapshot"] = {
                            "business_id": webmaster_business_id,
                            "site_url": site_url,
                            "host_id": host_id,
                            "summary": summary,
                            "queries": query_data,
                            "snapshot_id": snapshot_id,
                        }
                        st.success(
                            f"Вебмастер ответил: получено строк поисковой аналитики — "
                            f"{query_data.get('count', len(query_data.get('text_indicator_to_statistics') or []))}."
                        )
            except Exception as exc:
                if _is_webmaster_host_unverified_error(exc):
                    try:
                        save_webmaster_api_block(
                            db_path,
                            business_id=int(webmaster_business_id),
                            site_id=webmaster_site_id,
                            domain=domain,
                            host_id=str(locals().get("host_id") or ""),
                            reason=str(exc),
                            cooldown_days=30,
                        )
                    except Exception:
                        # Keep the UI non-fatal even if persistent status storage is unavailable.
                        pass
                    st.info(
                        "Аналитика Яндекс Вебмастера для этого хоста сейчас недоступна через API: "
                        "Яндекс сообщил, что права на управление хостом не подтверждены. "
                        "Повторные запросы приостановлены на 30 дней. Сам сайт может индексироваться; "
                        "Метрика и SERP продолжают работать."
                    )
                else:
                    st.error(f"Не удалось получить данные Вебмастера: {type(exc).__name__}: {exc}")

        webmaster_data = st.session_state.get("zmeelov_webmaster_snapshot")
        if (webmaster_data and webmaster_data.get("business_id") == webmaster_business_id
                and webmaster_data.get("site_url") == site_url):
            summary = webmaster_data.get("summary") or {}
            st.caption(
                f"Хост: {webmaster_data.get('host_id')} · "
                "органические поисковые данные за последние две недели"
            )
            summary_columns = st.columns(3)
            summary_columns[0].metric("Страниц в поиске", summary.get("searchable_pages_count", "—"))
            summary_columns[1].metric("Исключено страниц", summary.get("excluded_pages_count", "—"))
            summary_columns[2].metric("ИКС", summary.get("sqi", "—"))
            problems = summary.get("site_problems") or {}
            if isinstance(problems, dict) and problems:
                st.caption("Проблемы сайта по категориям: " + "; ".join(
                    f"{key}: {value}" for key, value in problems.items()
                ))
            elif isinstance(problems, list) and problems:
                st.caption("Проблемы сайта: " + "; ".join(str(item) for item in problems[:10]))
            query_rows = _webmaster_query_rows(webmaster_data.get("queries") or {})
            if query_rows:
                st.dataframe(query_rows, use_container_width=True, hide_index=True)
            else:
                st.info("Вебмастер не вернул поисковые запросы за доступный период.")
