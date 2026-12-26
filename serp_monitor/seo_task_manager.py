"""Persistent, idempotent SEO tasks and measured follow-up for Zmeelov."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit


TASK_STATUSES = ("open", "in_progress", "done", "rejected")
PRIORITIES = ("P1", "P2", "P3")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, sort_keys=True, default=str)


def _page_key(value: Any) -> str:
    raw = str(value or "").strip()
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower().rstrip(".")
        port = f":{parts.port}" if parts.port else ""
        path = (parts.path or "/").rstrip("/") or "/"
        return f"{parts.scheme.lower()}://{host}{port}{path}"
    except (TypeError, ValueError):
        return raw.rstrip("/").casefold()


def _parse_time(value: Any) -> datetime | None:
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


def _measured_history(rows: list[Mapping[str, Any]], page_url: str) -> list[dict[str, Any]]:
    wanted = _page_key(page_url)
    result: list[dict[str, Any]] = []
    for raw in rows or []:
        row = dict(raw)
        source = str(row.get("source") or row.get("provider") or "").lower()
        reliability = str(row.get("rank_reliability") or row.get("reliability") or "").lower()
        metadata = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
        reliability = reliability or str(metadata.get("rank_reliability") or metadata.get("reliability") or "").lower()
        if any(token in source or token in reliability for token in ("chatgpt", "assisted", "unverified")):
            continue
        row_url = row.get("result_url") or row.get("page_url") or row.get("url") or ""
        if wanted and _page_key(row_url) != wanted:
            continue
        try:
            position = int(row.get("position"))
        except (TypeError, ValueError):
            continue
        if position < 1:
            continue
        checked_at = str(row.get("checked_at") or row.get("captured_at") or "")
        if not checked_at:
            continue
        result.append({
            "position": position,
            "checked_at": checked_at,
            "source": source,
            "url": str(row_url),
        })
    result.sort(key=lambda item: _parse_time(item["checked_at"]) or datetime.min.replace(tzinfo=timezone.utc))
    return result


def ensure_seo_task_schema(db_path: str | Path) -> None:
    """Create additive task tables; never alters or deletes existing Zmeelov data."""
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS serp_seo_tasks (
                task_id TEXT PRIMARY KEY,
                task_key TEXT NOT NULL UNIQUE,
                business_id INTEGER NOT NULL,
                site_id INTEGER,
                target_id INTEGER,
                business_slug TEXT NOT NULL DEFAULT '',
                business_name TEXT NOT NULL DEFAULT '',
                site_url TEXT NOT NULL DEFAULT '',
                page_url TEXT NOT NULL,
                keyword TEXT NOT NULL DEFAULT '',
                task_type TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'P2',
                title TEXT NOT NULL,
                problem TEXT NOT NULL DEFAULT '',
                recommended_action TEXT NOT NULL DEFAULT '',
                evidence_json TEXT NOT NULL DEFAULT '{}',
                expected_effect TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'seo_specialist',
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                started_at TEXT NOT NULL DEFAULT '',
                completed_at TEXT NOT NULL DEFAULT '',
                baseline_position INTEGER,
                baseline_checked_at TEXT NOT NULL DEFAULT '',
                after_position INTEGER,
                after_checked_at TEXT NOT NULL DEFAULT '',
                outcome_status TEXT NOT NULL DEFAULT 'not_started',
                outcome_json TEXT NOT NULL DEFAULT '{}',
                notes TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_serp_seo_tasks_project_status
                ON serp_seo_tasks(business_id, status, priority, updated_at);
            CREATE INDEX IF NOT EXISTS idx_serp_seo_tasks_target_page
                ON serp_seo_tasks(target_id, page_url);
            """
        )


def _task_candidates(
    brief: Mapping[str, Any],
    content_plan: Mapping[str, Any] | None,
    action_plan: list[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    page_url = str(brief.get("page_url") or "").strip()
    if not page_url:
        return []
    candidates: list[dict[str, Any]] = []
    for issue in brief.get("issues") or []:
        item = dict(issue) if isinstance(issue, Mapping) else {}
        field = str(item.get("field") or "SEO-проверка").strip()
        problem = str(item.get("problem") or "").strip()
        action = str(item.get("recommendation") or "").strip()
        if not problem and not action:
            continue
        priority = str(item.get("priority") or "P2").upper()
        if priority not in PRIORITIES:
            priority = "P2"
        candidates.append({
            "task_type": "on_page_issue",
            "priority": priority,
            "title": f"{field}: {problem or action}"[:180],
            "problem": problem,
            "recommended_action": action,
            "evidence": {"issue": item, "audit_checked_at": brief.get("checked_at")},
            "source": "seo_brief_issue",
        })

    for change in brief.get("changes") or []:
        item = dict(change) if isinstance(change, Mapping) else {}
        field = str(item.get("field") or "SEO-элемент").strip()
        before = str(item.get("before") or "")
        after = str(item.get("after") or "")
        if not after or before == after:
            continue
        candidates.append({
            "task_type": "seo_field_change",
            "priority": "P2",
            "title": f"Проверить и согласовать изменение {field}"[:180],
            "problem": f"Текущее значение: {before or 'не указано'}",
            "recommended_action": f"Предлагаемое значение: {after}\nПричина: {str(item.get('reason') or '').strip()}",
            "evidence": {"change": item, "audit_checked_at": brief.get("checked_at")},
            "source": "seo_brief_change",
        })

    for action in action_plan or []:
        item = dict(action) if isinstance(action, Mapping) else {}
        action_text = str(item.get("task") or "").strip()
        if not action_text:
            continue
        priority = str(item.get("priority") or "P2").upper()
        if priority not in PRIORITIES:
            priority = "P2"
        reason = str(item.get("reason") or "Рекомендация AI Dispatcher").strip()
        candidates.append({
            "task_type": "ai_dispatcher_action",
            "priority": priority,
            "title": reason[:180],
            "problem": str(item.get("evidence") or "").strip(),
            "recommended_action": action_text,
            "evidence": {
                "reason": reason,
                "evidence": str(item.get("evidence") or ""),
                "requires_user_approval": bool(item.get("requires_user_approval", True)),
                "source": "deterministic_local_ai_dispatcher",
            },
            "source": "ai_dispatcher_action_plan",
        })

    plan = dict(content_plan or {})
    gaps = [dict(item) for item in (plan.get("content_gaps") or []) if isinstance(item, Mapping)]
    competitor_urls = [
        str(item.get("url") or "").strip()
        for item in (plan.get("competitor_comparison") or [])
        if isinstance(item, Mapping) and item.get("url")
    ]
    if int(plan.get("competitor_count") or 0) > 0 and (gaps or plan.get("recommended_sections")):
        gap_text = ", ".join(str(item.get("term") or "") for item in gaps[:12] if item.get("term"))
        sections = [
            str(item.get("heading") or "").strip()
            for item in (plan.get("recommended_sections") or [])
            if isinstance(item, Mapping) and item.get("heading")
        ]
        candidates.append({
            "task_type": "competitor_content_review",
            "priority": "P3",
            "title": "Проверить тематические пробелы и структуру страницы по конкурентам",
            "problem": (
                f"Проверено страниц конкурентов: {int(plan.get('competitor_count') or 0)}. "
                f"Кандидаты тем: {gap_text or 'структурные разделы'}."
            ),
            "recommended_action": (
                "Проверить, действительно ли эти темы важны для клиента, и добавить только "
                "подтверждённую полезную информацию. Не копировать тексты и не добавлять ключи механически.\n"
                "Возможные разделы: " + "; ".join(sections[:8])
            ),
            "evidence": {
                "content_gaps": gaps,
                "competitor_count": int(plan.get("competitor_count") or 0),
                "competitor_urls": competitor_urls[:10],
                "limitations": list(plan.get("limitations") or []),
            },
            "source": "competitor_page_analysis",
        })
    return candidates


def prepare_seo_tasks(
    db_path: str | Path,
    *,
    business: Mapping[str, Any],
    site: Mapping[str, Any],
    target: Mapping[str, Any] | None,
    brief: Mapping[str, Any],
    content_plan: Mapping[str, Any] | None = None,
    action_plan: list[Mapping[str, Any]] | None = None,
) -> dict[str, int]:
    """Persist page-specific tasks idempotently from the current SEO evidence."""
    ensure_seo_task_schema(db_path)
    page_url = str(brief.get("page_url") or "").strip()
    if not page_url:
        return {"created": 0, "refreshed": 0, "total_candidates": 0}
    candidates = _task_candidates(brief, content_plan, action_plan)
    history = _measured_history(list(brief.get("position_history") or []), page_url)
    baseline = history[-1] if history else {}
    business_id = int(business["business_id"])
    site_id = int(site["site_id"])
    target_id = int(target["target_id"]) if target and target.get("target_id") is not None else None
    business_slug = str(business.get("slug") or "")
    keyword = str((target or {}).get("keyword") or brief.get("keyword") or "")
    created = refreshed = 0

    with _connect(db_path) as conn:
        for item in candidates:
            stable = "|".join((
                business_slug, str(site_id), str(target_id or ""),
                _page_key(page_url), str(item["task_type"]), str(item["title"]).casefold(),
            ))
            task_key = hashlib.sha256(stable.encode("utf-8")).hexdigest()
            existing = conn.execute(
                "SELECT task_id, status FROM serp_seo_tasks WHERE task_key=?",
                (task_key,),
            ).fetchone()
            now = _now()
            values = (
                business_id, site_id, target_id, business_slug,
                str(business.get("name") or ""), str(site.get("url") or ""),
                page_url, keyword, item["task_type"], item["priority"],
                item["title"], item["problem"], item["recommended_action"],
                _json(item.get("evidence") or {}), str(brief.get("expected_effect") or ""),
                item["source"],
            )
            if existing:
                if existing["status"] in {"open", "in_progress"}:
                    conn.execute(
                        """
                        UPDATE serp_seo_tasks SET
                            problem=?, recommended_action=?, evidence_json=?,
                            expected_effect=?, updated_at=?
                        WHERE task_id=?
                        """,
                        (
                            item["problem"], item["recommended_action"],
                            _json(item.get("evidence") or {}),
                            str(brief.get("expected_effect") or ""), now,
                            str(existing["task_id"]),
                        ),
                    )
                    refreshed += 1
                continue
            conn.execute(
                """
                INSERT INTO serp_seo_tasks (
                    task_id, task_key, business_id, site_id, target_id,
                    business_slug, business_name, site_url, page_url, keyword,
                    task_type, priority, title, problem, recommended_action,
                    evidence_json, expected_effect, source, status, created_at,
                    updated_at, baseline_position, baseline_checked_at, outcome_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, 'not_started')
                """,
                (
                    uuid.uuid4().hex, task_key, *values, now, now,
                    baseline.get("position"), baseline.get("checked_at") or "",
                ),
            )
            created += 1
    return {"created": created, "refreshed": refreshed, "total_candidates": len(candidates)}


def list_seo_tasks(
    db_path: str | Path,
    *,
    business_id: int | None = None,
    site_id: int | None = None,
    include_rejected: bool = True,
    limit: int = 100,
) -> list[dict[str, Any]]:
    ensure_seo_task_schema(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if business_id is not None:
        clauses.append("business_id=?")
        params.append(int(business_id))
    if site_id is not None:
        clauses.append("site_id=?")
        params.append(int(site_id))
    if not include_rejected:
        clauses.append("status!='rejected'")
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM serp_seo_tasks {where}
            ORDER BY CASE priority WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 ELSE 3 END,
                     CASE status WHEN 'open' THEN 1 WHEN 'in_progress' THEN 2
                                 WHEN 'done' THEN 3 ELSE 4 END,
                     updated_at DESC
            LIMIT ?
            """,
            params + [max(1, min(int(limit), 500))],
        ).fetchall()
    result = []
    for raw in rows:
        item = dict(raw)
        for key in ("evidence_json", "outcome_json"):
            try:
                item[key.removesuffix("_json")] = json.loads(item.pop(key) or "{}")
            except (TypeError, ValueError):
                item[key.removesuffix("_json")] = {}
        result.append(item)
    return result


def update_seo_task_status(
    db_path: str | Path,
    task_id: str,
    status: str,
    *,
    notes: str = "",
) -> None:
    desired = str(status or "").strip().lower()
    if desired not in TASK_STATUSES:
        raise ValueError("Недопустимый статус SEO-задачи.")
    ensure_seo_task_schema(db_path)
    now = _now()
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM serp_seo_tasks WHERE task_id=?",
            (str(task_id),),
        ).fetchone()
        if not row:
            raise ValueError("SEO-задача не найдена.")
        started_at = now if desired == "in_progress" else ""
        completed_at = now if desired == "done" else ""
        outcome_status = (
            "awaiting_measurement" if desired == "done"
            else "not_applicable" if desired == "rejected"
            else "not_started"
        )
        conn.execute(
            """
            UPDATE serp_seo_tasks
            SET status=?, updated_at=?,
                started_at=CASE WHEN ?!='' THEN ? ELSE started_at END,
                completed_at=CASE WHEN ?='done' THEN ? WHEN ? IN ('open','in_progress') THEN '' ELSE completed_at END,
                outcome_status=CASE WHEN ? IN ('done','rejected') THEN ? WHEN ? IN ('open','in_progress') THEN 'not_started' ELSE outcome_status END,
                notes=CASE WHEN ?!='' THEN ? ELSE notes END
            WHERE task_id=?
            """,
            (
                desired, now, started_at, started_at,
                desired, completed_at, desired,
                desired, outcome_status, desired, str(notes or "").strip(), str(notes or "").strip(),
                str(task_id),
            ),
        )


def refresh_seo_task_outcome(
    db_path: str | Path,
    task_id: str,
    position_history: list[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Compare the first/latest measured position after task completion to its baseline."""
    ensure_seo_task_schema(db_path)
    with _connect(db_path) as conn:
        raw = conn.execute(
            "SELECT * FROM serp_seo_tasks WHERE task_id=?",
            (str(task_id),),
        ).fetchone()
        if not raw:
            return None
        task = dict(raw)
        if task["status"] != "done" or not task.get("completed_at"):
            return task
        history = _measured_history(list(position_history or []), task["page_url"])
        completed = _parse_time(task["completed_at"])
        later = [
            row for row in history
            if completed and (_parse_time(row["checked_at"]) or completed) > completed
        ]
        if not later:
            return task
        after = later[-1]
        before_position = task.get("baseline_position")
        after_position = int(after["position"])
        if before_position is None:
            outcome_status = "measured_after_without_baseline"
            delta = None
            interpretation = "Есть новый замер, но исходная позиция не была зафиксирована."
        else:
            delta = int(before_position) - after_position
            outcome_status = (
                "observed_improvement" if delta > 0
                else "observed_decline" if delta < 0
                else "no_change"
            )
            interpretation = (
                "Позиция улучшилась после выполнения задачи; причинная связь не доказана."
                if delta > 0 else
                "Позиция ухудшилась после выполнения задачи; нужно проверить другие факторы."
                if delta < 0 else
                "Измеренная позиция не изменилась."
            )
        outcome = {
            "baseline_position": before_position,
            "after_position": after_position,
            "delta_positions": delta,
            "interpretation": interpretation,
            "causal_attribution": False,
        }
        conn.execute(
            """
            UPDATE serp_seo_tasks
            SET after_position=?, after_checked_at=?, outcome_status=?,
                outcome_json=?, updated_at=?
            WHERE task_id=?
            """,
            (after_position, after["checked_at"], outcome_status, _json(outcome), _now(), str(task_id)),
        )
        task.update({
            "after_position": after_position,
            "after_checked_at": after["checked_at"],
            "outcome_status": outcome_status,
            "outcome_json": _json(outcome),
            "outcome": outcome,
        })
        return task


def refresh_seo_task_outcomes(
    db_path: str | Path,
    *,
    business_id: int,
    site_id: int,
    position_history: list[Mapping[str, Any]],
    target_id: int | None = None,
) -> dict[str, int]:
    """Refresh completed tasks from the latest measured history loaded by analytics."""
    tasks = list_seo_tasks(db_path, business_id=business_id, site_id=site_id, limit=500)
    checked = updated = 0
    for task in tasks:
        if task.get("status") != "done":
            continue
        if target_id is not None and task.get("target_id") != int(target_id):
            continue
        checked += 1
        previous = (task.get("after_checked_at"), task.get("outcome_status"))
        refreshed = refresh_seo_task_outcome(db_path, str(task["task_id"]), position_history)
        if refreshed and (refreshed.get("after_checked_at"), refreshed.get("outcome_status")) != previous:
            updated += 1
    return {"checked": checked, "updated": updated}


def render_seo_task_manager(
    st: Any,
    db_path: str | Path,
    *,
    business: Mapping[str, Any],
    site: Mapping[str, Any],
    target: Mapping[str, Any] | None,
    brief: Mapping[str, Any],
    content_plan: Mapping[str, Any] | None = None,
) -> None:
    """Prepare tasks automatically and expose a small status/outcome control."""
    summary = prepare_seo_tasks(
        db_path, business=business, site=site, target=target,
        brief=brief, content_plan=content_plan,
    )
    tasks = list_seo_tasks(
        db_path, business_id=int(business["business_id"]),
        site_id=int(site["site_id"]), limit=100,
    )
    history = list(brief.get("position_history") or [])
    for task in tasks:
        if task.get("status") == "done" and task.get("target_id") == (target or {}).get("target_id"):
            refresh_seo_task_outcome(db_path, str(task["task_id"]), history)
    tasks = list_seo_tasks(
        db_path, business_id=int(business["business_id"]),
        site_id=int(site["site_id"]), limit=100,
    )

    st.markdown("#### Практические SEO-задачи")
    st.caption(
        "Задачи создаются из подтверждённых проблем аудита и сохранённого анализа конкурентов. "
        "Создание задач не меняет сайт и не запускает платные запросы."
    )
    columns = st.columns(3)
    columns[0].metric("Новых задач", summary["created"])
    columns[1].metric("Открытых", sum(1 for item in tasks if item["status"] == "open"))
    columns[2].metric("На контроле результата", sum(1 for item in tasks if item["status"] == "done"))

    if not tasks:
        st.info("По выбранной странице пока нет конкретных SEO-задач.")
        return
    st.dataframe(
        [
            {
                "Приоритет": item["priority"],
                "Задача": item["title"],
                "Статус": item["status"],
                "Исходная позиция": item.get("baseline_position") or "—",
                "После выполнения": item.get("after_position") or "—",
                "Результат": item.get("outcome_status") or "—",
            }
            for item in tasks
        ],
        use_container_width=True,
        hide_index=True,
    )
    task_map = {
        f"{item['priority']} · {item['status']} · {item['title'][:100]} · #{item['task_id'][:6]}": item
        for item in tasks
    }
    selected_label = st.selectbox(
        "Задача для обновления",
        list(task_map),
        key=f"zmeelov_task_selected_{business['business_id']}_{site['site_id']}",
    )
    selected = task_map[selected_label]
    current_status = str(selected.get("status") or "open")
    new_status = st.selectbox(
        "Статус задачи",
        TASK_STATUSES,
        index=TASK_STATUSES.index(current_status) if current_status in TASK_STATUSES else 0,
        format_func=lambda value: {
            "open": "Открыта",
            "in_progress": "В работе",
            "done": "Выполнена — ожидать замер",
            "rejected": "Отклонена",
        }[value],
        key=f"zmeelov_task_status_{selected['task_id']}",
    )
    note = st.text_input(
        "Комментарий к выполнению (необязательно)",
        value=str(selected.get("notes") or ""),
        key=f"zmeelov_task_note_{selected['task_id']}",
    )
    if st.button("Сохранить статус задачи", key=f"zmeelov_task_save_{selected['task_id']}"):
        update_seo_task_status(db_path, str(selected["task_id"]), new_status, notes=note)
        st.success("Статус SEO-задачи сохранён. Позиции будут проверяться по следующим измеренным опросам.")
        st.rerun()
    if selected.get("outcome_status") in {
        "observed_improvement", "observed_decline", "no_change",
        "measured_after_without_baseline",
    }:
        outcome = selected.get("outcome") or {}
        st.caption(
            f"Контрольный замер: {selected.get('after_checked_at') or '—'}. "
            f"{outcome.get('interpretation') or ''}"
        )
