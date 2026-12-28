"""Zmeelov scheduler reports and monitoring notifications UI."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def load_scheduler_reports(db_path: str | Path, limit: int = 10) -> list[dict[str, Any]]:
    from publishing.store import connect, get_database_provider

    if get_database_provider() != "neon_postgresql":
        return []
    try:
        with connect(db_path) as conn:
            rows = conn.execute("""
                SELECT report_id, run_id, report_type, created_at, report_json
                FROM zmeelov_serp_scheduler_reports
                ORDER BY created_at DESC LIMIT ?
            """, (max(1, min(int(limit), 50)),)).fetchall()
    except Exception:
        return []
    reports: list[dict[str, Any]] = []
    for row in rows:
        try:
            payload = json.loads(row["report_json"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        reports.append({
            "report_id": str(row["report_id"]),
            "run_id": str(row["run_id"]),
            "report_type": str(row["report_type"]),
            "created_at": str(row["created_at"]),
            "payload": payload,
        })
    return reports


def render_monitoring_budget_plan(st: Any, db_path: str | Path) -> dict[str, Any] | None:
    """Display a dynamic forecast without changing the approved execution budget."""
    from .budget_planner import calculate_monitoring_plan
    from .business_registry import list_business_sites
    from .query_registry import list_query_targets
    from .site_management import list_site_query_assignments
    from .scheduler import scheduler_settings

    try:
        targets = list_query_targets(db_path, include_inactive=False)
        sites = list_business_sites(db_path, include_inactive=True)
        assignments = list_site_query_assignments(db_path)
        settings = scheduler_settings()
        plan = calculate_monitoring_plan(
            targets, sites, assignments,
            checks_per_day=settings["checks_per_day"],
            yandex_cost_per_1000_rub=settings["xmlstock_cost_per_1000_rub"],
            google_cost_per_1000_rub=settings["xmlstock_google_cost_per_1000_rub"],
            approved_daily_budget_rub=settings["xmlstock_daily_budget_rub"],
        )
    except Exception as exc:
        st.caption(f"Прогноз покрытия временно недоступен: {type(exc).__name__}.")
        return None

    st.markdown("#### План покрытия и прогноз расходов")
    columns = st.columns(4)
    columns[0].metric("Активных сайтов", plan["active_sites"])
    columns[1].metric("Целей в плане", plan["active_targets_in_plan"])
    columns[2].metric("Запросов в сутки", plan["daily_requests_full_coverage"])
    columns[3].metric("Полный прогноз в месяц", f"{plan['monthly_cost_rub']:.2f} ₽")
    st.caption(
        f"Полный охват: {plan['checks_per_day']} проверки в сутки для каждой цели · "
        f"Google: {plan['google_targets']} · Яндекс: {plan['yandex_targets']} · "
        f"Прогноз в день: {plan['daily_cost_rub']:.3f} ₽."
    )
    if plan["unassigned_active_targets"]:
        st.warning(
            f"Активных целей без привязки к активному сайту: {plan['unassigned_active_targets']}. "
            "Их нужно проверить в реестре до включения в полный охват."
        )
    if not plan["full_coverage_within_approved_budget"]:
        st.warning(
            f"Текущий разрешённый предел: {plan['approved_daily_budget_rub']:.3f} ₽/сутки. "
            f"Для полного охвата требуется примерно {plan['daily_cost_rub']:.3f} ₽/сутки; "
            f"разница — {plan['daily_budget_gap_rub']:.3f} ₽/сутки. "
            f"При текущем пределе расчётное покрытие — {plan['coverage_within_approved_budget_percent']:.1f}%."
        )
    st.caption(
        "Это прогноз, а не запуск запросов. Лимит расходов не увеличивается, расписание и настройки провайдера не меняются. "
        + plan["assumption"]
    )
    if plan["per_business"]:
        st.dataframe(
            [
                {
                    "Проект": row["business"],
                    "Активных целей": row["active_targets"],
                    "Google": row["google_targets"],
                    "Яндекс": row["yandex_targets"],
                    "Запросов/сутки": row["daily_requests"],
                    "Прогноз ₽/сутки": round(row["daily_cost_rub"], 3),
                }
                for row in plan["per_business"]
            ],
            use_container_width=True,
            hide_index=True,
        )
    return plan



def _news_editor_secret(st: Any, key: str) -> str:
    try:
        value = st.secrets.get(key)
    except Exception:
        value = None
    return str(value or os.environ.get(key) or "").strip()


def _news_editor_request(url: str, invoke_key: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Api-Key " + invoke_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.loads(response.read(2_000_000).decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        try:
            result = json.loads(exc.read(1_000_000).decode("utf-8", errors="replace"))
        except Exception:
            result = {"status": "error", "reason": f"http_{exc.code}"}
    if isinstance(result, dict) and isinstance(result.get("body"), str):
        try:
            result = json.loads(result["body"])
        except (TypeError, ValueError):
            pass
    return result if isinstance(result, dict) else {"status": "error", "reason": "invalid_response"}


def render_news_management(st: Any) -> None:
    """Manual editor for existing published news; intentionally has no publishing queue."""
    st.markdown("#### Ручное управление существующими новостями")
    st.caption(
        "Здесь можно открыть, изменить или удалить уже опубликованную новость. "
        "Новые статьи, автопубликация, очередь и расписание публикаций не используются."
    )
    endpoint = _news_editor_secret(st, "ZMELOV_MANUAL_PUBLISH_URL")
    invoke_key = _news_editor_secret(st, "ZMELOV_YC_INVOKE_API_KEY")
    if not endpoint or not invoke_key:
        st.warning(
            "Не настроен вызов облачной функции. Проверьте ZMELOV_MANUAL_PUBLISH_URL "
            "и ZMELOV_YC_INVOKE_API_KEY в Streamlit Secrets."
        )
        return

    if st.button("Обновить список новостей", key="zmeelov_news_refresh"):
        for state_key in (
            "zmeelov_news_items", "zmeelov_news_current", "zmeelov_news_editor_slug",
            "zmeelov_news_selected_url", "zmeelov_news_edit_title",
            "zmeelov_news_edit_seo_title", "zmeelov_news_edit_excerpt",
            "zmeelov_news_edit_html", "zmeelov_news_confirm_save",
            "zmeelov_news_confirm_delete",
        ):
            st.session_state.pop(state_key, None)
    if "zmeelov_news_items" not in st.session_state or st.session_state.get("zmeelov_news_refresh_requested"):
        result = _news_editor_request(endpoint, invoke_key, {"action": "news_list"})
        if result.get("status") != "ok":
            st.error("Не удалось получить список новостей: " + str(result.get("reason") or result.get("status")))
            return
        st.session_state["zmeelov_news_items"] = result.get("items") or []
        st.session_state["zmeelov_news_refresh_requested"] = False

    items = st.session_state.get("zmeelov_news_items") or []
    if not items:
        st.info("В ленте сайта пока нет новостей.")
        return
    labels = {
        str(item.get("url") or ""): (
            str(item.get("date") or "") + " · " + str(item.get("title") or item.get("url") or "Без заголовка")
        )
        for item in items
    }
    selected_url = st.selectbox(
        "Выберите опубликованную новость",
        list(labels),
        format_func=lambda value: labels.get(value, value),
        key="zmeelov_news_selected_url",
    )
    slug = str(selected_url).removesuffix(".html")
    if st.button("Открыть новость для редактирования", key="zmeelov_news_open"):
        result = _news_editor_request(endpoint, invoke_key, {"action": "news_read", "slug": slug})
        if result.get("status") != "ok":
            st.error("Не удалось открыть новость: " + str(result.get("reason") or result.get("status")))
        else:
            for state_key in (
                "zmeelov_news_edit_title", "zmeelov_news_edit_seo_title",
                "zmeelov_news_edit_excerpt", "zmeelov_news_edit_html",
                "zmeelov_news_confirm_save", "zmeelov_news_confirm_delete",
            ):
                st.session_state.pop(state_key, None)
            st.session_state["zmeelov_news_current"] = result
            st.session_state["zmeelov_news_editor_slug"] = slug

    current = st.session_state.get("zmeelov_news_current")
    if not current or st.session_state.get("zmeelov_news_editor_slug") != slug:
        return
    item = current.get("item") or {}
    st.markdown("---")
    st.markdown("**Редактирование выбранной новости**")
    title = st.text_input("Заголовок в ленте", value=str(item.get("title") or ""), key="zmeelov_news_edit_title")
    seo_title = st.text_input("SEO Title (должен совпадать с <title> в HTML)", value=str(item.get("seo_title") or ""), key="zmeelov_news_edit_seo_title")
    excerpt = st.text_area("Краткое описание в ленте и RSS", value=str(item.get("excerpt") or ""), key="zmeelov_news_edit_excerpt", height=90)
    source_html = st.text_area("HTML статьи", value=str(current.get("html") or ""), height=420, key="zmeelov_news_edit_html")
    with st.expander("Предпросмотр HTML"):
        st.components.v1.html(source_html, height=650, scrolling=True)

    confirm_save = st.checkbox(
        "Проверил изменения и подтверждаю сохранение на сайте",
        key="zmeelov_news_confirm_save",
    )
    if st.button("Сохранить изменения", type="primary", disabled=not confirm_save, key="zmeelov_news_save"):
        result = _news_editor_request(endpoint, invoke_key, {
            "action": "news_save", "slug": slug, "html": source_html,
            "title": title, "seo_title": seo_title, "excerpt": excerpt,
        })
        if result.get("status") == "saved":
            st.success("Изменения записаны в GitHub и повторно прочитаны для проверки.")
            st.session_state.pop("zmeelov_news_current", None)
            st.session_state.pop("zmeelov_news_items", None)
            st.rerun()
        elif result.get("status") == "verification_pending":
            st.warning("Коммит создан, но повторная проверка не завершилась. Не повторяйте сохранение; проверьте сайт и GitHub.")
        elif result.get("status") == "conflict":
            st.error("Файл изменился после открытия редактора. Обновите список и откройте новость заново.")
        else:
            st.error("Сохранение не подтверждено: " + str(result.get("reason") or result.get("status")))

    st.markdown("**Удаление новости**")
    st.caption("Удаляется HTML-файл статьи и её записи из feed.json, rss.xml и sitemap.xml. Изображения не удаляются.")
    confirm_delete = st.checkbox(
        "Подтверждаю удаление этой новости с сайта",
        key="zmeelov_news_confirm_delete",
    )
    if st.button("Удалить новость", disabled=not confirm_delete, key="zmeelov_news_delete"):
        result = _news_editor_request(endpoint, invoke_key, {"action": "news_delete", "slug": slug})
        if result.get("status") == "deleted":
            st.success("Новость удалена; ленты и карта сайта обновлены и проверены.")
            st.session_state.pop("zmeelov_news_current", None)
            st.session_state.pop("zmeelov_news_items", None)
            st.rerun()
        elif result.get("status") == "verification_pending":
            st.warning("Коммит создан, но повторная проверка не завершилась. Не повторяйте удаление.")
        elif result.get("status") == "conflict":
            st.error("Сайт изменился после открытия редактора. Обновите список и повторите проверку.")
        else:
            st.error("Удаление не подтверждено: " + str(result.get("reason") or result.get("status")))


def render_scheduler_reports(st: Any, db_path: str | Path, limit: int = 10) -> None:
    render_monitoring_budget_plan(st, db_path)
    render_news_management(st)
    st.markdown("#### Автоматические отчёты SERP")
    reports = load_scheduler_reports(db_path, limit=limit)
    if not reports:
        st.caption("Отчёты появятся здесь после первого автоматического цикла Змеелова.")
        return

    for index, item in enumerate(reports):
        payload = item["payload"]
        status = str(payload.get("status") or "unknown")
        total = int(payload.get("requests_total") or 0)
        xmlstock_count = int(payload.get("xmlstock_requests") or 0)
        cost = float(payload.get("estimated_xmlstock_cost_rub") or 0)
        report_type = item["report_type"]
        google_counts = payload.get("google_provider_requests") or {}
        google_label = ", ".join(f"{provider}: {count}" for provider, count in sorted(google_counts.items()))
        label = (
            f"{item['created_at']} · {report_type} · {status} · запросов: {total} · "
            f"XMLstock: {xmlstock_count} · Google: {google_label or '—'} · оценка: {cost:.3f} ₽"
        )
        with st.expander(label, expanded=index == 0):
            if report_type in {"daily", "weekly"}:
                st.write(
                    f"Период: {payload.get('period_start')} — {payload.get('period_end')}. "
                    f"Циклов: {payload.get('runs_count', 0)}; изменений: {payload.get('changes_count', 0)}."
                )
                st.write("Google-запросы по провайдерам:", payload.get("google_provider_requests", {}))
                st.write("Статусы циклов:", payload.get("run_statuses", {}))
                for event in payload.get("notifications") or []:
                    st.markdown(f"• {event.get('message', '')}")
                    st.caption(f"{event.get('severity', '')} · доставка: {event.get('delivery_status', '')}")
                continue

            results = payload.get("results") or []
            if not results:
                st.caption("В этом цикле не было выполненных проверок.")
            for result in results:
                keyword = str(result.get("keyword") or "Без названия")
                engine = str(result.get("search_engine") or "").upper()
                region = str(result.get("region") or "")
                result_status = str(result.get("status") or "")
                st.markdown(f"**{engine}: {keyword}** — {region} — {result_status}")
                if result.get("reason"):
                    st.caption(f"Причина остановки: {result['reason']}")
                if result.get("error"):
                    st.warning(str(result["error"]))
                owned = result.get("owned_sites") or []
                if owned:
                    st.write("Позиции собственных сайтов:")
                    st.dataframe(owned, use_container_width=True, hide_index=True)
                competitors = result.get("top_competitors") or []
                if competitors:
                    st.write("Топ-5 органических конкурентов:")
                    st.dataframe(competitors, use_container_width=True, hide_index=True)


def load_scheduler_notifications(db_path: str | Path, limit: int = 30) -> list[dict[str, Any]]:
    from publishing.store import connect, get_database_provider

    if get_database_provider() != "neon_postgresql":
        return []
    try:
        with connect(db_path) as conn:
            rows = conn.execute("""
                SELECT created_at, event_type, severity, message,
                       delivery_status, delivery_error, payload_json
                FROM zmeelov_serp_notifications
                ORDER BY created_at DESC LIMIT ?
            """, (max(1, min(int(limit), 100)),)).fetchall()
    except Exception:
        return []
    result = []
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        result.append({**dict(row), "payload": payload})
    return result


def render_scheduler_notifications(st: Any, db_path: str | Path, limit: int = 30) -> None:
    st.markdown("#### Изменения позиций и конкурентов")
    notifications = load_scheduler_notifications(db_path, limit=limit)
    if not notifications:
        st.caption("Уведомления появятся после сравнения двух автоматических снимков.")
        return
    for item in notifications:
        payload = item.get("payload") or {}
        engine = str(payload.get("search_engine") or "").upper()
        keyword = str(payload.get("keyword") or "")
        region = str(payload.get("region") or "")
        context = " · ".join(value for value in (engine, keyword, region) if value)
        st.markdown(f"**{item.get('message', '')}**")
        st.caption(
            f"{item.get('created_at')} · {context} · "
            f"{item.get('severity')} · доставка: {item.get('delivery_status')}"
        )
        if item.get("delivery_error"):
            st.caption(f"Ошибка Telegram: {item['delivery_error']}")
