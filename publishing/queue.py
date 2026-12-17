"""Persistent, platform-agnostic delivery queue.

This module schedules and leases jobs but never performs network publishing.
A platform adapter must be supplied explicitly to the worker.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from uuid import uuid4

from publishing.store import connect, migrate_sqlite_to_postgres, utc_now


def _iso(value: datetime | str | None) -> str:
    if value is None:
        return utc_now()
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
    else:
        parsed = value
    if parsed.tzinfo is None:
        raise ValueError("Время очереди должно содержать часовой пояс.")
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def initialize_queue(db_path: str | Path) -> None:
    """Create delivery state and safely enqueue existing planned jobs."""
    with connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS publication_delivery (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL CHECK(status IN
                    ('pending','processing','published','failed','cancelled')),
                attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
                available_at_utc TEXT NOT NULL,
                lease_until_utc TEXT,
                worker_id TEXT,
                last_error_code TEXT,
                safe_error_message TEXT,
                remote_post_id TEXT,
                remote_url TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                published_at TEXT,
                FOREIGN KEY(job_id) REFERENCES publication_jobs(job_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_publication_delivery_due
                ON publication_delivery(status, available_at_utc);
            """
        )
        conn.execute(
            """INSERT INTO publication_delivery
               (job_id,status,available_at_utc,created_at,updated_at)
               SELECT job_id,'pending',COALESCE(scheduled_at_utc,created_at),created_at,updated_at
               FROM publication_jobs WHERE status='planned'
               ON CONFLICT (job_id) DO NOTHING"""
        )

    # When Neon is configured, preserve the old SQLite data by copying it once.
    # The source database remains untouched and the migration is idempotent.
    migrate_sqlite_to_postgres(db_path)


def enqueue_job(db_path: str | Path, job_id: str, available_at_utc: str | None = None) -> None:
    now = utc_now()
    with connect(db_path) as conn:
        job = conn.execute(
            "SELECT status, scheduled_at_utc FROM publication_jobs WHERE job_id=?",
            (job_id,),
        ).fetchone()
        if job is None:
            raise ValueError("Задача публикации не найдена.")
        if job["status"] != "planned":
            raise ValueError("В очередь можно добавить только запланированную задачу.")
        available = _iso(available_at_utc or job["scheduled_at_utc"] or now)
        conn.execute(
            """INSERT INTO publication_delivery
               (job_id,status,available_at_utc,created_at,updated_at)
               VALUES(?, 'pending', ?, ?, ?)
               ON CONFLICT(job_id) DO NOTHING""",
            (job_id, available, now, now),
        )


def delivery_status_label(
    platform: str,
    status: str,
    *,
    metricool_status: str | None = None,
) -> str:
    """Describe the real delivery mechanism instead of implying every platform has a worker."""
    normalized_platform = str(platform or "").strip().lower()
    normalized_status = str(status or "").strip().lower()
    if normalized_status == "pending":
        if normalized_platform == "vk":
            return "Ожидает ручной отправки"
        if normalized_platform == "telegram":
            return "Ожидает внешнего Telegram worker"
        if normalized_platform == "google_business_profile":
            external = str(metricool_status or "").strip().lower()
            if external == "scheduled":
                return "Запланировано в Metricool"
            if external == "unknown":
                return "Результат не подтверждён — проверьте календарь Metricool"
            if external == "submitting":
                return "Ожидает подтверждения Metricool"
            return "Ожидает отправки через Metricool"
        return "Обработчик публикации для этой площадки не подключён"
    labels = {
        "processing": "Обрабатывается",
        "published": "Опубликовано",
        "failed": "Ошибка — нужна проверка",
        "cancelled": "Отменено",
    }
    return labels.get(normalized_status, normalized_status or "Статус не определён")


def list_due_jobs(db_path: str | Path, now: datetime | str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    cutoff = _iso(now)
    with connect(db_path) as conn:
        rows = conn.execute(
            """SELECT j.*, d.status AS delivery_status, d.attempts,
                      d.available_at_utc, d.last_error_code, d.safe_error_message
               FROM publication_delivery d
               JOIN publication_jobs j ON j.job_id=d.job_id
               WHERE d.status='pending' AND d.available_at_utc<=?
               ORDER BY d.available_at_utc, d.created_at LIMIT ?""",
            (cutoff, max(1, min(int(limit), 500))),
        ).fetchall()
    return [dict(row) for row in rows]


def claim_due_jobs(
    db_path: str | Path,
    worker_id: str | None = None,
    *,
    now: datetime | str | None = None,
    lease_seconds: int = 300,
    limit: int = 10,
    platforms: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    if lease_seconds < 1:
        raise ValueError("Срок аренды задачи должен быть положительным.")
    selected_platforms = tuple(dict.fromkeys(platforms or ()))
    if selected_platforms:
        from publishing.store import PLATFORMS
        invalid = sorted(set(selected_platforms) - set(PLATFORMS))
        if invalid:
            raise ValueError("Неподдерживаемые площадки worker: " + ", ".join(invalid))
    current = datetime.fromisoformat(_iso(now))
    cutoff = current.isoformat(timespec="seconds")
    lease_until = (current + timedelta(seconds=lease_seconds)).isoformat(timespec="seconds")
    owner = worker_id or uuid4().hex
    claimed: list[dict[str, Any]] = []
    with connect(db_path) as conn:
        conn.execute("BEGIN")
        # A crashed worker cannot hold a task forever. Expired leases return to pending.
        # When a worker is platform-specific, do not release another platform's leases.
        lease_filter = ""
        lease_params: list[Any] = [cutoff, cutoff, cutoff]
        if selected_platforms:
            lease_placeholders = ",".join("?" for _ in selected_platforms)
            lease_filter = (
                f" AND job_id IN (SELECT job_id FROM publication_jobs "
                f"WHERE platform IN ({lease_placeholders}))"
            )
            lease_params.extend(selected_platforms)
        conn.execute(
            f"""UPDATE publication_delivery
                SET status='pending', worker_id=NULL, lease_until_utc=NULL,
                    available_at_utc=?, updated_at=?
                WHERE status='processing' AND lease_until_utc<=?{lease_filter}""",
            lease_params,
        )
        platform_filter = ""
        query_params: list[Any] = [cutoff]
        if selected_platforms:
            placeholders = ",".join("?" for _ in selected_platforms)
            platform_filter = (
                f" AND job_id IN (SELECT job_id FROM publication_jobs "
                f"WHERE platform IN ({placeholders}))"
            )
            query_params.extend(selected_platforms)
        query_params.append(max(1, min(int(limit), 100)))
        rows = conn.execute(
            f"""SELECT job_id FROM publication_delivery
                WHERE status='pending' AND available_at_utc<=?{platform_filter}
                ORDER BY available_at_utc, created_at LIMIT ?""",
            query_params,
        ).fetchall()
        for row in rows:
            job_id = str(row["job_id"])
            changed = conn.execute(
                """UPDATE publication_delivery
                   SET status='processing', attempts=attempts+1, worker_id=?,
                       lease_until_utc=?, updated_at=?
                   WHERE job_id=? AND status='pending'""",
                (owner, lease_until, cutoff, job_id),
            ).rowcount
            if changed:
                job = conn.execute(
                    """SELECT j.*, d.status AS delivery_status, d.attempts,
                              d.worker_id, d.lease_until_utc
                       FROM publication_jobs j JOIN publication_delivery d USING(job_id)
                       WHERE j.job_id=?""",
                    (job_id,),
                ).fetchone()
                claimed.append(dict(job))
                conn.execute(
                    """INSERT INTO publication_events
                       (job_id,event_type,timestamp_utc,safe_details) VALUES(?,?,?,?)""",
                    (job_id, "claimed", cutoff, json.dumps({"worker_id": owner}, ensure_ascii=False)),
                )
    return claimed


def claim_draft_job_for_manual_delivery(
    db_path: str | Path,
    job_id: str,
    *,
    worker_id: str,
    lease_seconds: int = 180,
    now: datetime | str | None = None,
) -> dict[str, Any]:
    """Atomically claim one supported draft for a user-confirmed immediate send."""
    if not worker_id or not str(worker_id).strip():
        raise ValueError("Для ручной отправки требуется идентификатор операции.")
    current = datetime.fromisoformat(_iso(now))
    timestamp = current.isoformat(timespec="seconds")
    lease_until = (current + timedelta(seconds=max(30, min(int(lease_seconds), 600)))).isoformat(timespec="seconds")
    with connect(db_path) as conn:
        conn.execute("BEGIN")
        job = conn.execute(
            "SELECT * FROM publication_jobs WHERE job_id=?",
            (job_id,),
        ).fetchone()
        if job is None:
            raise ValueError("Черновик публикации не найден.")
        platform = str(job["platform"])
        if platform not in {"vk", "telegram"}:
            raise ValueError("Ручная отправка пока доступна только для VK и Telegram.")
        existing = conn.execute(
            "SELECT status FROM publication_delivery WHERE job_id=?",
            (job_id,),
        ).fetchone()
        existing_status = str(existing["status"]) if existing is not None else None
        is_explicit_retry = existing_status == "failed"
        is_planned_manual_send = (
            str(job["status"]) == "planned"
            and existing_status in {None, "pending"}
        )
        if str(job["status"]) != "draft" and not (
            is_explicit_retry and str(job["status"]) == "planned"
        ) and not is_planned_manual_send:
            raise ValueError("Вручную отправлять можно только черновик или запланированное задание, ожидающее отправки.")
        allowed_existing_statuses = {None, "failed"}
        if is_planned_manual_send:
            allowed_existing_statuses.add("pending")
        if existing_status not in allowed_existing_statuses:
            raise ValueError("Повтор недоступен: задание уже выполняется, ожидает отправки или опубликовано.")
        if existing is None:
            conn.execute(
                """INSERT INTO publication_delivery
                   (job_id,status,attempts,available_at_utc,worker_id,lease_until_utc,created_at,updated_at)
                   VALUES(?, 'pending', 0, ?, NULL, NULL, ?, ?)""",
                (job_id, timestamp, timestamp, timestamp),
            )
        changed = conn.execute(
            """UPDATE publication_delivery
               SET status='processing', attempts=attempts+1, worker_id=?,
                   lease_until_utc=?, updated_at=?
               WHERE job_id=? AND status IN ('pending','failed')""",
            (worker_id, lease_until, timestamp, job_id),
        ).rowcount
        if not changed:
            raise ValueError("Не удалось зарезервировать черновик для отправки.")
        conn.execute(
            """INSERT INTO publication_events
               (job_id,event_type,timestamp_utc,safe_details) VALUES(?,?,?,?)""",
            (job_id, "manual_retry_confirmed" if is_explicit_retry else "manual_publish_confirmed", timestamp,
             json.dumps({"platform": platform, "retry": is_explicit_retry}, ensure_ascii=False)),
        )
        result = dict(job)
        result["delivery_status"] = "processing"
        result["worker_id"] = worker_id
        return result


def mark_published(
    db_path: str | Path,
    job_id: str,
    *,
    worker_id: str,
    remote_post_id: str | None = None,
    remote_url: str | None = None,
    now: datetime | str | None = None,
) -> None:
    timestamp = _iso(now)
    with connect(db_path) as conn:
        changed = conn.execute(
            """UPDATE publication_delivery
               SET status='published', worker_id=NULL, lease_until_utc=NULL,
                   remote_post_id=?, remote_url=?, published_at=?, updated_at=?
               WHERE job_id=? AND status='processing' AND worker_id=?""",
            (remote_post_id, remote_url, timestamp, timestamp, job_id, worker_id),
        ).rowcount
        if not changed:
            raise ValueError("Задача не принадлежит этому worker или уже не выполняется.")
        conn.execute(
            """INSERT INTO publication_events
               (job_id,event_type,timestamp_utc,safe_details) VALUES(?,?,?,?)""",
            (job_id, "published", timestamp, json.dumps({"remote_post_id": remote_post_id}, ensure_ascii=False)),
        )


def mark_failed(
    db_path: str | Path,
    job_id: str,
    *,
    worker_id: str,
    error_code: str,
    safe_error_message: str,
    retryable: bool = False,
    max_attempts: int = 5,
    retry_delay_seconds: int = 60,
    now: datetime | str | None = None,
) -> str:
    timestamp = datetime.fromisoformat(_iso(now))
    current = timestamp.isoformat(timespec="seconds")
    with connect(db_path) as conn:
        row = conn.execute(
            """SELECT attempts FROM publication_delivery
               WHERE job_id=? AND status='processing' AND worker_id=?""",
            (job_id, worker_id),
        ).fetchone()
        if row is None:
            raise ValueError("Задача не принадлежит этому worker или уже не выполняется.")
        retry = bool(retryable and int(row["attempts"]) < max_attempts)
        next_status = "pending" if retry else "failed"
        available = (timestamp + timedelta(seconds=max(1, retry_delay_seconds))).isoformat(timespec="seconds") if retry else current
        conn.execute(
            """UPDATE publication_delivery
               SET status=?, available_at_utc=?, worker_id=NULL, lease_until_utc=NULL,
                   last_error_code=?, safe_error_message=?, updated_at=?
               WHERE job_id=?""",
            (next_status, available, error_code[:80], safe_error_message[:500], current, job_id),
        )
        conn.execute(
            """INSERT INTO publication_events
               (job_id,event_type,timestamp_utc,safe_details) VALUES(?,?,?,?)""",
            (job_id, "retry_scheduled" if retry else "failed", current,
             json.dumps({"error_code": error_code[:80], "message": safe_error_message[:500]}, ensure_ascii=False)),
        )
    return next_status


def cancel_planned_job(db_path: str | Path, job_id: str) -> None:
    """Cancel a planned publication and remove it from automatic delivery."""
    timestamp = _iso(None)
    with connect(db_path) as conn:
        conn.execute("BEGIN")
        job = conn.execute(
            "SELECT status FROM publication_jobs WHERE job_id=?",
            (job_id,),
        ).fetchone()
        if job is None:
            raise ValueError("Запланированная публикация не найдена.")
        if str(job["status"]) != "planned":
            raise ValueError("Отменить можно только запланированную публикацию.")
        delivery = conn.execute(
            "SELECT status FROM publication_delivery WHERE job_id=?",
            (job_id,),
        ).fetchone()
        if delivery is not None and str(delivery["status"]) == "processing":
            raise ValueError("Публикация уже отправляется. Дождитесь завершения операции.")
        conn.execute(
            "UPDATE publication_jobs SET status='cancelled', updated_at=? WHERE job_id=?",
            (timestamp, job_id),
        )
        if delivery is not None and str(delivery["status"]) in {"pending", "failed"}:
            conn.execute(
                "UPDATE publication_delivery SET status='cancelled', worker_id=NULL, lease_until_utc=NULL, updated_at=? WHERE job_id=?",
                (timestamp, job_id),
            )
        conn.execute(
            """INSERT INTO publication_events
               (job_id,event_type,timestamp_utc,safe_details) VALUES(?,?,?,?)""",
            (job_id, "cancelled_by_user", timestamp, json.dumps({}, ensure_ascii=False)),
        )


def get_delivery(db_path: str | Path, job_id: str) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM publication_delivery WHERE job_id=?", (job_id,)
        ).fetchone()
    return dict(row) if row else None
