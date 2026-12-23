"""Position-change notifications and periodic SERP report helpers."""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Any

from .neon_history import _target_key


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compare_snapshot_rows(
    old_owned: list[dict[str, Any]],
    new_owned: list[dict[str, Any]],
    old_competitors: list[dict[str, Any]],
    new_competitors: list[dict[str, Any]],
    *,
    competitor_shift_threshold: int = 3,
) -> list[dict[str, Any]]:
    """Compare two snapshots and describe owned-site and competitor movements."""
    events: list[dict[str, Any]] = []
    def best_positions(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
        positions: dict[str, int] = {}
        valid_rows = [row for row in rows if row.get("position") is not None and row.get(key)]
        for row in sorted(valid_rows, key=lambda item: int(item["position"])):
            entity = str(row.get(key) or "")
            positions.setdefault(entity, int(row["position"]))
        return positions

    old_sites = best_positions(old_owned, "site_url")
    new_sites = best_positions(new_owned, "site_url")

    for site_url in sorted(set(old_sites) | set(new_sites)):
        old_pos, new_pos = old_sites.get(site_url), new_sites.get(site_url)
        if old_pos == new_pos:
            continue
        if old_pos is None:
            event_type, severity = "site_entered_top10", "positive"
            message = f"Сайт {site_url} вошёл в ТОП-10 на позицию #{new_pos}."
        elif new_pos is None:
            event_type, severity = "site_left_top10", "warning"
            message = f"Сайт {site_url} вышел из ТОП-10 (последняя позиция #{old_pos})."
        elif new_pos < old_pos:
            event_type, severity = "site_position_up", "positive"
            message = f"Сайт {site_url} поднялся с #{old_pos} на #{new_pos}."
        else:
            event_type, severity = "site_position_down", "warning"
            message = f"Сайт {site_url} опустился с #{old_pos} на #{new_pos}."
        events.append({
            "event_type": event_type, "severity": severity, "entity": site_url,
            "old_position": old_pos, "new_position": new_pos, "message": message,
        })

    old_domains = best_positions(old_competitors, "domain")
    new_domains = best_positions(new_competitors, "domain")
    threshold = max(1, int(competitor_shift_threshold))
    for domain in sorted(set(old_domains) | set(new_domains)):
        old_pos, new_pos = old_domains.get(domain), new_domains.get(domain)
        if old_pos is None:
            events.append({
                "event_type": "competitor_entered_top10", "severity": "info",
                "entity": domain, "old_position": None, "new_position": new_pos,
                "message": f"Конкурент {domain} появился в ТОП-10 на позиции #{new_pos}.",
            })
        elif new_pos is None:
            events.append({
                "event_type": "competitor_left_top10", "severity": "info",
                "entity": domain, "old_position": old_pos, "new_position": None,
                "message": f"Конкурент {domain} вышел из ТОП-10 (был на позиции #{old_pos}).",
            })
        elif abs(new_pos - old_pos) >= threshold:
            events.append({
                "event_type": "competitor_position_changed", "severity": "info",
                "entity": domain, "old_position": old_pos, "new_position": new_pos,
                "message": f"Позиция конкурента {domain} изменилась: #{old_pos} → #{new_pos}.",
            })
    return events


def ensure_notification_schema(db_path: str) -> None:
    from publishing.store import connect

    with connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS zmeelov_serp_notifications (
                event_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                target_key TEXT NOT NULL,
                created_at TEXT NOT NULL,
                event_type TEXT NOT NULL,
                severity TEXT NOT NULL,
                entity TEXT NOT NULL DEFAULT '',
                message TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                delivery_status TEXT NOT NULL DEFAULT 'pending',
                delivered_at TEXT,
                delivery_error TEXT NOT NULL DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_zmeelov_serp_notifications_run
            ON zmeelov_serp_notifications(run_id, created_at DESC)
        """)


def record_scheduler_notification(
    db_path: str,
    *,
    run_id: str,
    event_type: str,
    severity: str,
    message: str,
    payload: dict[str, Any] | None = None,
) -> str:
    """Best-effort notification persistence; alert storage must not block SERP scans."""
    data = dict(payload or {})
    target_key = str(data.get("target_key") or "system")
    entity = str(data.get("entity") or event_type)
    dedupe_key = str(data.get("dedupe_key") or "")
    event_id_source = dedupe_key or "|".join((run_id, event_type, entity, message))
    event_id = hashlib.sha256(event_id_source.encode("utf-8")).hexdigest()
    try:
        ensure_notification_schema(db_path)
        from publishing.store import connect

        with connect(db_path) as conn:
            cursor = conn.execute("""
                INSERT INTO zmeelov_serp_notifications
                    (event_id, run_id, target_key, created_at, event_type, severity,
                     entity, message, payload_json, delivery_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                ON CONFLICT(event_id) DO NOTHING
            """, (
                event_id, run_id, target_key, _now_iso(), event_type, severity,
                entity, message, json.dumps(data, ensure_ascii=False, default=str),
            ))
        return event_id if int(cursor.rowcount or 0) == 1 else ""
    except Exception:
        return ""


def _read_snapshot(db_path: str, snapshot_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from publishing.store import connect

    with connect(db_path) as conn:
        owned = conn.execute("""
            SELECT site_url, position
            FROM zmeelov_serp_owned_site_positions
            WHERE snapshot_id=? ORDER BY site_url
        """, (snapshot_id,)).fetchall()
        competitors = conn.execute("""
            SELECT domain, position
            FROM zmeelov_serp_snapshot_results
            WHERE snapshot_id=? AND result_type='organic' AND is_owned=FALSE AND domain<>''
            ORDER BY position LIMIT 10
        """, (snapshot_id,)).fetchall()
    return [dict(row) for row in owned], [dict(row) for row in competitors]


def latest_snapshot_id(db_path: str, target: dict[str, Any]) -> str | None:
    from publishing.store import connect

    target_key = _target_key(target)
    with connect(db_path) as conn:
        row = conn.execute("""
            SELECT snapshot_id FROM zmeelov_serp_snapshots
            WHERE target_key=? ORDER BY captured_at DESC LIMIT 1
        """, (target_key,)).fetchone()
    return str(row["snapshot_id"]) if row else None


def collect_snapshot_notifications(
    db_path: str,
    *,
    run_id: str,
    target: dict[str, Any],
    previous_snapshot_id: str | None,
    current_snapshot_id: str | None,
    competitor_shift_threshold: int = 3,
) -> list[dict[str, Any]]:
    if not previous_snapshot_id or not current_snapshot_id or previous_snapshot_id == current_snapshot_id:
        return []
    ensure_notification_schema(db_path)
    old_owned, old_competitors = _read_snapshot(db_path, previous_snapshot_id)
    new_owned, new_competitors = _read_snapshot(db_path, current_snapshot_id)
    events = compare_snapshot_rows(
        old_owned, new_owned, old_competitors, new_competitors,
        competitor_shift_threshold=competitor_shift_threshold,
    )
    target_key = _target_key(target)
    inserted: list[dict[str, Any]] = []
    from publishing.store import connect

    with connect(db_path) as conn:
        for event in events:
            event_payload = {
                **event,
                "keyword": str(target.get("keyword") or ""),
                "region": str(target.get("location_name") or ""),
                "search_engine": str(target.get("search_engine") or ""),
                "business_slug": str(target.get("business_slug") or ""),
                "previous_snapshot_id": previous_snapshot_id,
                "current_snapshot_id": current_snapshot_id,
            }
            event_key_source = "|".join((
                run_id, target_key, event["event_type"], event["entity"],
                str(event.get("old_position")), str(event.get("new_position")),
            ))
            event_id = hashlib.sha256(event_key_source.encode("utf-8")).hexdigest()
            cursor = conn.execute("""
                INSERT INTO zmeelov_serp_notifications
                    (event_id, run_id, target_key, created_at, event_type, severity,
                     entity, message, payload_json, delivery_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                ON CONFLICT(event_id) DO NOTHING
            """, (
                event_id, run_id, target_key, _now_iso(), event["event_type"],
                event["severity"], event["entity"], event["message"],
                json.dumps(event_payload, ensure_ascii=False, default=str),
            ))
            if int(cursor.rowcount or 0) == 1:
                inserted.append({"event_id": event_id, **event_payload})
    return inserted


def _telegram_credentials(env: Any) -> tuple[str, str]:
    getter = env.get
    token = str(getter("ZMELOV_TELEGRAM_BOT_TOKEN") or getter("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = str(getter("ZMELOV_TELEGRAM_CHAT_ID") or getter("TELEGRAM_CHAT_ID") or "").strip()
    return token, chat_id


def send_telegram_digest(
    db_path: str,
    *,
    env: Any,
    extra_lines: list[str] | None = None,
) -> dict[str, Any]:
    """Send pending alerts using the user's existing bot; never create a new bot."""
    token, chat_id = _telegram_credentials(env)
    if not token or not chat_id:
        return {"status": "not_configured", "sent_events": 0}

    ensure_notification_schema(db_path)
    from publishing.store import connect

    with connect(db_path) as conn:
        rows = conn.execute("""
            SELECT event_id, message, payload_json, severity
            FROM zmeelov_serp_notifications
            WHERE delivery_status IN ('pending','error')
            ORDER BY created_at LIMIT 30
        """).fetchall()
    events = [dict(row) for row in rows]
    if not events and not extra_lines:
        return {"status": "nothing_to_send", "sent_events": 0}

    lines = ["Змеелов — изменения в поисковой выдаче"]
    for row in events:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        context = " · ".join(
            value for value in (
                str(payload.get("search_engine") or "").upper(),
                str(payload.get("keyword") or ""),
                str(payload.get("region") or ""),
            ) if value
        )
        lines.append(f"• {row['message']}" + (f" ({context})" if context else ""))
    if extra_lines:
        lines.extend(["", *extra_lines])

    chunks: list[str] = []
    current = ""
    for line in lines:
        candidate = (current + "\n" + line).strip()
        if len(candidate) > 3500 and current:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)

    event_ids = [str(row["event_id"]) for row in events]
    placeholders = ",".join("?" for _ in event_ids)
    try:
        for chunk in chunks:
            body = json.dumps({"chat_id": chat_id, "text": chunk}, ensure_ascii=False).encode("utf-8")
            request = urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=15) as response:
                response_payload = json.loads(response.read().decode("utf-8") or "{}")
                if not response_payload.get("ok"):
                    raise ValueError("Telegram API rejected the notification")
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        if event_ids:
            with connect(db_path) as conn:
                conn.execute(
                    f"UPDATE zmeelov_serp_notifications SET delivery_status='error', delivery_error=? WHERE event_id IN ({placeholders})",
                    (type(exc).__name__, *event_ids),
                )
        return {"status": "error", "sent_events": 0, "error_type": type(exc).__name__}

    if event_ids:
        with connect(db_path) as conn:
            conn.execute(
                f"UPDATE zmeelov_serp_notifications SET delivery_status='sent', delivered_at=?, delivery_error='' WHERE event_id IN ({placeholders})",
                (_now_iso(), *event_ids),
            )
    return {"status": "sent", "sent_events": len(events), "messages": len(chunks)}


def build_periodic_report(
    db_path: str,
    *,
    period_type: str,
    end_date: str,
) -> dict[str, Any] | None:
    """Create a daily or weekly digest from persisted scheduler runs and alerts."""
    from datetime import date
    from publishing.store import connect

    end = date.fromisoformat(end_date)
    if period_type == "daily":
        start = end
        report_id = f"daily-{end.isoformat()}"
    elif period_type == "weekly":
        from datetime import timedelta
        start = end - timedelta(days=6)
        report_id = f"weekly-{end.isocalendar().year}-W{end.isocalendar().week:02d}"
    else:
        raise ValueError("period_type должен быть daily или weekly")

    with connect(db_path) as conn:
        runs = conn.execute("""
            SELECT run_id, status, requests_total, xmlstock_requests, estimated_cost_rub, report_json
            FROM zmeelov_serp_scheduler_runs
            WHERE run_date>=? AND run_date<=? ORDER BY run_date, started_at
        """, (start.isoformat(), end.isoformat())).fetchall()
        if not runs:
            return None
        run_ids = [str(row["run_id"]) for row in runs]
        placeholders = ",".join("?" for _ in run_ids)
        events = conn.execute(
            f"""SELECT event_type, severity, message, payload_json, delivery_status
                FROM zmeelov_serp_notifications
                WHERE run_id IN ({placeholders}) ORDER BY created_at""",
            tuple(run_ids),
        ).fetchall()

    statuses = {"success": 0, "partial": 0, "error": 0}
    total_requests = xmlstock_requests = 0
    estimated_cost = 0.0
    google_provider_requests: dict[str, int] = {}
    for row in runs:
        status = str(row["status"] or "error")
        statuses[status] = statuses.get(status, 0) + 1
        total_requests += int(row["requests_total"] or 0)
        xmlstock_requests += int(row["xmlstock_requests"] or 0)
        estimated_cost += float(row["estimated_cost_rub"] or 0)
        try:
            run_payload = json.loads(row["report_json"] or "{}")
        except (TypeError, ValueError):
            run_payload = {}
        for provider, count in (run_payload.get("google_provider_requests") or {}).items():
            google_provider_requests[str(provider)] = (
                google_provider_requests.get(str(provider), 0) + int(count or 0)
            )

    notifications = []
    for row in events:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        notifications.append({
            "event_type": str(row["event_type"]),
            "severity": str(row["severity"]),
            "message": str(row["message"]),
            "delivery_status": str(row["delivery_status"]),
            "payload": payload,
        })

    report = {
        "report_type": period_type,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "status": "summary",
        "runs_count": len(runs),
        "requests_total": total_requests,
        "xmlstock_requests": xmlstock_requests,
        "google_provider_requests": google_provider_requests,
        "estimated_xmlstock_cost_rub": round(estimated_cost, 6),
        "run_statuses": statuses,
        "changes_count": len(notifications),
        "notifications": notifications,
    }
    encoded = json.dumps(report, ensure_ascii=False, default=str)
    created_at = _now_iso()
    with connect(db_path) as conn:
        conn.execute("""
            INSERT INTO zmeelov_serp_scheduler_reports
                (report_id, run_id, report_type, created_at, report_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(report_id) DO UPDATE SET
                run_id=excluded.run_id, report_type=excluded.report_type,
                created_at=excluded.created_at, report_json=excluded.report_json
        """, (report_id, run_ids[-1], period_type, created_at, encoded))
    return {"report_id": report_id, **report}


def periodic_report_lines(report: dict[str, Any]) -> list[str]:
    google_counts = report.get("google_provider_requests") or {}
    google_summary = ", ".join(f"{provider}: {count}" for provider, count in sorted(google_counts.items())) or "нет"
    return [
        f"{'Ежедневный' if report.get('report_type') == 'daily' else 'Недельный'} отчёт Змеелова: "
        f"{report.get('period_start')} — {report.get('period_end')}",
        f"Циклов: {report.get('runs_count', 0)}; запросов: {report.get('requests_total', 0)}; "
        f"XMLstock: {report.get('xmlstock_requests', 0)}.",
        f"Google: {google_summary}.",
        f"Оценка расходов XMLstock: {float(report.get('estimated_xmlstock_cost_rub') or 0):.3f} ₽; "
        f"изменений: {report.get('changes_count', 0)}.",
    ]
