"""Read-only completeness and isolation audit for Zmeelov search targets."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .query_registry import list_query_targets


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone() is not None


def _parse_timestamp(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _target_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(row.get("business_id") or 0),
        str(row.get("keyword") or "").strip().casefold(),
        str(row.get("location_name") or "").strip().casefold(),
        str(row.get("country_code") or "").strip().upper(),
        str(row.get("provider_region_id") or "").strip(),
        str(row.get("language") or "ru").strip().lower(),
    )


def audit_query_registry(
    db_path: str | Path, *, stale_after_hours: int = 36
) -> dict[str, Any]:
    """Audit every registered target without calling providers or changing settings."""
    targets = list_query_targets(db_path, include_inactive=True)
    target_by_id = {int(row["target_id"]): dict(row) for row in targets}
    businesses: dict[int, dict[str, Any]] = {}
    assignments_by_target: dict[int, list[dict[str, Any]]] = {}
    runs_by_target: dict[int, list[dict[str, Any]]] = {}
    snapshot_counts: dict[int, dict[str, Any]] = {}
    assignment_table_exists = False

    with sqlite3.connect(Path(db_path)) as raw:
        raw.row_factory = sqlite3.Row
        if _table_exists(raw, "serp_businesses"):
            for row in raw.execute(
                "SELECT business_id, slug, name, is_active FROM serp_businesses"
            ).fetchall():
                businesses[int(row["business_id"])] = dict(row)

        assignment_table_exists = (
            _table_exists(raw, "serp_site_query_assignments")
            and _table_exists(raw, "serp_business_sites")
        )
        if assignment_table_exists:
            rows = raw.execute(
                """
                SELECT a.site_id, a.target_id, a.assignment_scope,
                       s.business_id AS site_business_id, s.url AS site_url,
                       s.label AS site_label, s.is_active AS site_active
                FROM serp_site_query_assignments a
                LEFT JOIN serp_business_sites s ON s.site_id=a.site_id
                ORDER BY a.target_id, a.site_id
                """
            ).fetchall()
            for item in rows:
                assignment = dict(item)
                target_id = int(assignment["target_id"])
                assignments_by_target.setdefault(target_id, []).append(assignment)
                target = target_by_id.get(target_id)

        if _table_exists(raw, "serp_run_journal"):
            rows = raw.execute(
                """
                SELECT target_id, provider, status, started_at, finished_at,
                       error_type, error_message, metadata_json
                FROM serp_run_journal
                ORDER BY COALESCE(finished_at, started_at) DESC, started_at DESC
                """
            ).fetchall()
            for item in rows:
                run = dict(item)
                runs_by_target.setdefault(int(run["target_id"]), []).append(run)

        if _table_exists(raw, "serp_snapshot_headers"):
            rows = raw.execute(
                """
                SELECT target_id, COUNT(*) AS snapshot_count,
                       MAX(captured_at) AS last_snapshot_at
                FROM serp_snapshot_headers GROUP BY target_id
                """
            ).fetchall()
            snapshot_counts = {
                int(row["target_id"]): {
                    "snapshot_count": int(row["snapshot_count"] or 0),
                    "last_snapshot_at": row["last_snapshot_at"] or "",
                }
                for row in rows
            }
        elif _table_exists(raw, "serp_position_snapshots"):
            rows = raw.execute(
                """
                SELECT target_id, COUNT(*) AS snapshot_count,
                       MAX(checked_at) AS last_snapshot_at
                FROM serp_position_snapshots GROUP BY target_id
                """
            ).fetchall()
            snapshot_counts = {
                int(row["target_id"]): {
                    "snapshot_count": int(row["snapshot_count"] or 0),
                    "last_snapshot_at": row["last_snapshot_at"] or "",
                }
                for row in rows
            }

    counterpart_map: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in targets:
        key = _target_key(row)
        counterpart_map[(key, str(row.get("search_engine") or "").lower())] = row

    issues: list[dict[str, Any]] = []
    if not assignment_table_exists:
        issues.append({
            "severity": "warning",
            "code": "site_assignment_registry_unavailable",
            "business": "",
            "target_id": None,
            "description": (
                "Реестр привязок поисковых целей к сайтам ещё не создан; "
                "проверка полноты привязок и межпроектной изоляции пока невозможна."
            ),
        })
    target_reports: list[dict[str, Any]] = []
    business_reports: dict[int, dict[str, Any]] = {
        business_id: {
            "business_id": business_id,
            "business": str(row.get("name") or row.get("slug") or ""),
            "business_slug": str(row.get("slug") or ""),
            "total_targets": 0,
            "active_targets": 0,
            "inactive_targets": 0,
            "active_google": 0,
            "active_yandex": 0,
            "active_without_counterpart": 0,
            "active_without_site": 0,
            "active_without_measured_success": 0,
            "latest_partial_or_error": 0,
            "stale_active_targets": 0,
        }
        for business_id, row in businesses.items()
    }
    normalized_keys: dict[tuple[Any, ...], list[int]] = {}

    for target in targets:
        target_id = int(target["target_id"])
        business_id = int(target["business_id"])
        active = bool(target.get("is_active"))
        engine = str(target.get("search_engine") or "").lower()
        key = _target_key(target)
        normalized_keys.setdefault((key, engine), []).append(target_id)
        other_engine = "google" if engine == "yandex" else "yandex"
        counterpart = counterpart_map.get((key, other_engine))
        counterpart_active = bool(counterpart and counterpart.get("is_active"))

        assignments = assignments_by_target.get(target_id, [])
        valid_active_assignments = [
            item for item in assignments
            if item.get("site_business_id") is not None
            and int(item["site_business_id"]) == business_id
            and bool(item.get("site_active"))
        ]
        cross_assignments = [
            item for item in assignments
            if item.get("site_business_id") is not None
            and int(item["site_business_id"]) != business_id
        ]
        inactive_site_assignments = [
            item for item in assignments
            if item.get("site_business_id") is not None
            and int(item["site_business_id"]) == business_id
            and not bool(item.get("site_active"))
        ]

        runs = runs_by_target.get(target_id, [])
        latest_run = runs[0] if runs else {}
        measured_success = any(
            str(run.get("status") or "").lower() == "success"
            and not any(token in str(run.get("provider") or "").lower() for token in ("chatgpt", "assisted"))
            for run in runs
        )
        assisted_only = bool(runs) and not measured_success and all(
            any(token in str(run.get("provider") or "").lower() for token in ("chatgpt", "assisted"))
            for run in runs
        )
        snapshot = snapshot_counts.get(target_id, {})
        snapshot_count = int(snapshot.get("snapshot_count") or target.get("snapshot_count") or 0)
        latest_status = str(latest_run.get("status") or "").lower()
        measured_success_runs = [
            run for run in runs
            if str(run.get("status") or "").lower() == "success"
            and not any(token in str(run.get("provider") or "").lower() for token in ("chatgpt", "assisted"))
        ]
        latest_measured_success = measured_success_runs[0] if measured_success_runs else {}
        last_measured_success_at = str(
            latest_measured_success.get("finished_at") or latest_measured_success.get("started_at") or ""
        )
        last_snapshot_at = str(
            snapshot.get("last_snapshot_at")
            or target.get("last_checked_at")
            or latest_run.get("finished_at")
            or latest_run.get("started_at")
            or ""
        )
        latest_provider = str(latest_run.get("provider") or "")
        if latest_run:
            collection_status = (
                "assisted_only" if assisted_only else
                "success" if latest_status == "success" else
                "partial" if latest_status == "partial" else
                "error" if latest_status == "error" else "unknown"
            )
        elif snapshot_count:
            collection_status = "history_without_run_journal"
        else:
            collection_status = "not_checked"

        if active and not counterpart_active:
            issues.append({
                "severity": "warning",
                "code": "missing_active_engine_counterpart",
                "business": target.get("business_name") or target.get("business_slug"),
                "target_id": target_id,
                "description": f"Для активной цели {engine.upper()} нет активной парной цели другого поисковика.",
            })
        if active and assignment_table_exists and not valid_active_assignments:
            issues.append({
                "severity": "warning",
                "code": "active_target_without_active_site",
                "business": target.get("business_name") or target.get("business_slug"),
                "target_id": target_id,
                "description": "Активная поисковая цель не привязана ни к одному активному собственному сайту проекта.",
            })
        if not active and valid_active_assignments:
            issues.append({
                "severity": "warning",
                "code": "inactive_target_still_assigned",
                "business": target.get("business_name") or target.get("business_slug"),
                "target_id": target_id,
                "description": "Неактивная цель остаётся назначенной активному сайту.",
            })
        if cross_assignments:
            issues.append({
                "severity": "critical",
                "code": "cross_project_assignment",
                "business": target.get("business_name") or target.get("business_slug"),
                "target_id": target_id,
                "description": "Найдена привязка цели к сайту другого бизнес-проекта.",
            })
        stale_cutoff = datetime.now(timezone.utc) - timedelta(hours=max(1, int(stale_after_hours)))
        measured_time = _parse_timestamp(last_measured_success_at)
        if active and measured_time and measured_time < stale_cutoff:
            issues.append({
                "severity": "warning",
                "code": "stale_measured_collection",
                "business": target.get("business_name") or target.get("business_slug"),
                "target_id": target_id,
                "description": (
                    f"Последний успешный измеренный сбор старше {max(1, int(stale_after_hours))} ч: "
                    f"{last_measured_success_at}."
                ),
            })
        if active and collection_status == "not_checked":
            issues.append({
                "severity": "info",
                "code": "active_target_not_checked",
                "business": target.get("business_name") or target.get("business_slug"),
                "target_id": target_id,
                "description": "Цель активна, но история проверок не найдена.",
            })
        elif active and collection_status == "assisted_only":
            issues.append({
                "severity": "info",
                "code": "assisted_observation_only",
                "business": target.get("business_name") or target.get("business_slug"),
                "target_id": target_id,
                "description": "Есть только вспомогательные наблюдения; они не заменяют измеренную позицию провайдера.",
            })
        elif active and collection_status in {"partial", "error"}:
            issues.append({
                "severity": "warning",
                "code": f"latest_collection_{collection_status}",
                "business": target.get("business_name") or target.get("business_slug"),
                "target_id": target_id,
                "description": f"Последний запуск по цели завершился со статусом {collection_status}.",
            })

        report = {
            "target_id": target_id,
            "business_id": business_id,
            "business": target.get("business_name") or target.get("business_slug") or "",
            "business_slug": target.get("business_slug") or "",
            "keyword": target.get("keyword") or "",
            "region": target.get("location_name") or "",
            "country": target.get("country_code") or "",
            "provider_region_id": target.get("provider_region_id") or "",
            "engine": engine,
            "language": target.get("language") or "ru",
            "active": active,
            "counterpart_active": counterpart_active,
            "assigned_sites": len(assignments),
            "active_assigned_sites": len(valid_active_assignments),
            "snapshot_count": snapshot_count,
            "last_checked_at": last_snapshot_at,
            "last_measured_success_at": last_measured_success_at,
            "latest_provider": latest_provider,
            "latest_run_status": latest_status,
            "collection_status": collection_status,
            "measured_success_exists": measured_success,
        }
        target_reports.append(report)

        summary = business_reports.setdefault(business_id, {
            "business_id": business_id,
            "business": report["business"],
            "business_slug": report["business_slug"],
            "total_targets": 0,
            "active_targets": 0,
            "inactive_targets": 0,
            "active_google": 0,
            "active_yandex": 0,
            "active_without_counterpart": 0,
            "active_without_site": 0,
            "active_without_measured_success": 0,
            "latest_partial_or_error": 0,
            "stale_active_targets": 0,
        })
        summary["total_targets"] += 1
        if active:
            summary["active_targets"] += 1
            summary[f"active_{engine}"] += 1
            if not counterpart_active:
                summary["active_without_counterpart"] += 1
            if not valid_active_assignments:
                summary["active_without_site"] += 1
            if not measured_success:
                summary["active_without_measured_success"] += 1
            if collection_status in {"partial", "error"}:
                summary["latest_partial_or_error"] += 1
            if measured_time and measured_time < stale_cutoff:
                summary["stale_active_targets"] += 1
        else:
            summary["inactive_targets"] += 1

    for key, ids in normalized_keys.items():
        if len(ids) > 1:
            issues.append({
                "severity": "warning",
                "code": "normalized_duplicate_target",
                "business": target_by_id[ids[0]].get("business_name") or "",
                "target_id": ids[0],
                "description": f"Есть цели с одинаковым нормализованным ключом: {', '.join(map(str, ids))}.",
            })

    issues.sort(key=lambda item: (
        {"critical": 0, "warning": 1, "info": 2}.get(item.get("severity"), 3),
        str(item.get("business") or ""),
        int(item.get("target_id") or 0),
    ))
    summary = {
        "businesses": len(business_reports),
        "targets": len(target_reports),
        "active_targets": sum(1 for item in target_reports if item["active"]),
        "inactive_targets": sum(1 for item in target_reports if not item["active"]),
        "critical_issues": sum(1 for item in issues if item["severity"] == "critical"),
        "warnings": sum(1 for item in issues if item["severity"] == "warning"),
        "stale_active_targets": sum(
            1 for item in target_reports
            if item["active"] and _parse_timestamp(item.get("last_measured_success_at"))
            and _parse_timestamp(item.get("last_measured_success_at"))
            < datetime.now(timezone.utc) - timedelta(hours=max(1, int(stale_after_hours)))
        ),
        "information": sum(1 for item in issues if item["severity"] == "info"),
        "active_without_measured_success": sum(
            1 for item in target_reports if item["active"] and not item["measured_success_exists"]
        ),
    }
    return {
        "summary": summary,
        "businesses": sorted(business_reports.values(), key=lambda item: item["business_slug"]),
        "targets": target_reports,
        "issues": issues,
    }


 
def render_query_registry_audit(st: Any, db_path: str | Path) -> dict[str, Any]:
    """Show the read-only search-goal audit inside the existing registry screen."""
    report = audit_query_registry(db_path)
    summary = report["summary"]
    st.markdown("#### Полная проверка поисковых целей")
    columns = st.columns(5)
    columns[0].metric("Всего целей", summary["targets"])
    columns[1].metric("Активных", summary["active_targets"])
    columns[2].metric("Предупреждений", summary["warnings"])
    columns[3].metric("Устаревших замеров", summary["stale_active_targets"])
    columns[4].metric("Критических ошибок", summary["critical_issues"])

    if report["businesses"]:
        st.dataframe(
            [
                {
                    "Проект": row["business"],
                    "Всего": row["total_targets"],
                    "Активно": row["active_targets"],
                    "Яндекс": row["active_yandex"],
                    "Google": row["active_google"],
                    "Без пары": row["active_without_counterpart"],
                    "Без активного сайта": row["active_without_site"],
                    "Без успешного замера": row["active_without_measured_success"],
                    "Последний частичный/ошибочный запуск": row["latest_partial_or_error"],
                    "Устаревшие замеры": row["stale_active_targets"],
                }
                for row in report["businesses"]
            ],
            use_container_width=True,
            hide_index=True,
        )

    if report["issues"]:
        st.markdown("**Что требует внимания**")
        st.dataframe(
            [
                {
                    "Уровень": item["severity"],
                    "Проект": item.get("business") or "—",
                    "Цель": item.get("target_id") or "—",
                    "Проверка": item["code"],
                    "Описание": item["description"],
                }
                for item in report["issues"]
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.success("Ошибок связности и полноты реестра не обнаружено.")

    with st.expander("Подробный статус каждой поисковой цели", expanded=False):
        st.dataframe(
            [
                {
                    "ID": row["target_id"],
                    "Проект": row["business"],
                    "Запрос": row["keyword"],
                    "Регион": row["region"],
                    "Страна": row["country"] or "—",
                    "Поисковик": row["engine"].title(),
                    "Активна": "Да" if row["active"] else "Нет",
                    "Парная цель": "Активна" if row["counterpart_active"] else "Нет",
                    "Активных сайтов": row["active_assigned_sites"],
                    "Снимков": row["snapshot_count"],
                    "Последняя проверка": row["last_checked_at"] or "—",
                    "Последний успешный замер": row["last_measured_success_at"] or "—",
                    "Провайдер": row["latest_provider"] or "—",
                    "Последний статус": row["collection_status"],
                    "Есть успешный измеренный сбор": "Да" if row["measured_success_exists"] else "Нет",
                }
                for row in report["targets"]
            ],
            use_container_width=True,
            hide_index=True,
        )
    return report
