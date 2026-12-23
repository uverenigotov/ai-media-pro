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
        label = (
            f"{item['created_at']} · {status} · запросов: {total} · "
            f"XMLstock: {xmlstock_count} · оценка: {cost:.3f} ₽"
        )
        with st.expander(label, expanded=index == 0):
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
