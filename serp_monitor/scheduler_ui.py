"""Read-only UI for reports produced by the scheduled Zmeelov worker."""
from __future__ import annotations

import json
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


def render_scheduler_reports(st: Any, db_path: str | Path, limit: int = 10) -> None:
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
