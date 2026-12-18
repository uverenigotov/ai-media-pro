"""Explicit Telegram delivery worker for the Publishing queue.

Run this only from a separately configured persistent worker/scheduler.
It is never started by importing the Streamlit application.
"""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from publishing.media_store import StorageAdapterError, materialize_media
from publishing.queue import claim_due_jobs, mark_failed, mark_published
from publishing.store import list_media
from publishing.telegram import TelegramAdapterError, is_telegram_configured, publish_job


def run_telegram_worker(
    db_path: str | Path,
    media_dir: str | Path,
    *,
    worker_id: str | None = None,
    now: datetime | str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Deliver due Telegram jobs only; other platforms remain untouched.

    Automatic retries are intentionally disabled because Telegram send methods
    do not provide a general idempotency key and retrying an uncertain response
    could create duplicate posts.
    """
    if not is_telegram_configured():
        raise TelegramAdapterError(
            "Telegram Publishing не настроен: задайте отдельные секреты Publishing."
        )

    owner = worker_id or f"telegram-{uuid4().hex[:12]}"
    claimed = claim_due_jobs(
        db_path,
        owner,
        now=now,
        limit=limit,
        platforms=("telegram",),
    )
    media_by_key = {item["media_key"]: item for item in list_media(db_path)}
    results: list[dict[str, Any]] = []

    for job in claimed:
        try:
            media_context = nullcontext(None)
            media_key = job.get("media_key")
            if media_key:
                media = media_by_key.get(media_key)
                if not media:
                    raise TelegramAdapterError(
                        "Файл публикации не зарегистрирован в приватном хранилище."
                    )
                media_context = materialize_media(media_dir, media)

            # Remote media is downloaded to a temporary file only for this
            # delivery attempt and removed when the context exits.
            with media_context as media_path:
                remote = publish_job(job, media_path)
            if not isinstance(remote, dict) or not remote.get("message_id"):
                raise TelegramAdapterError(
                    "Telegram не вернул ID подтверждённого сообщения. Проверьте канал перед повторной отправкой."
                )
        except (TelegramAdapterError, StorageAdapterError, OSError, ValueError) as exc:
            safe_message = (
                str(exc) if isinstance(exc, (TelegramAdapterError, StorageAdapterError))
                else "Не удалось прочитать файл публикации из приватного хранилища."
            )
            mark_failed(
                db_path,
                job["job_id"],
                worker_id=owner,
                error_code="TELEGRAM_DELIVERY_ERROR",
                safe_error_message=safe_message,
                retryable=False,
                now=now,
            )
            results.append({
                "job_id": job["job_id"],
                "status": "failed",
                "error": safe_message,
            })
            continue

        message_id = str(remote.get("message_id") or "")
        try:
            mark_published(
                db_path,
                job["job_id"],
                worker_id=owner,
                remote_post_id=message_id,
                now=now,
            )
        except Exception as exc:
            safe_message = (
                f"Telegram подтвердил отправку сообщения {message_id or '(ID не вернулся)'}, "
                "но Publisher не смог сохранить подтверждение в очереди. "
                "Не отправляйте сообщение повторно; проверьте Telegram и запись задания."
            )
            try:
                mark_failed(
                    db_path,
                    job["job_id"],
                    worker_id=owner,
                    error_code="TELEGRAM_PUBLISHED_STATE_SAVE_FAILED",
                    safe_error_message=safe_message,
                    retryable=False,
                    now=now,
                )
            except Exception:
                pass
            results.append({
                "job_id": job["job_id"],
                "status": "published_state_unrecorded",
                "remote_post_id": message_id or None,
                "error": safe_message,
            })
            continue

        results.append({
            "job_id": job["job_id"],
            "status": "published",
            "remote_post_id": remote.get("message_id"),
        })

    return results
