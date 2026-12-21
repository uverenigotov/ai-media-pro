"""Long-running Publishing scheduler for Telegram and VK delivery.

Run as a separate process, never inside the Streamlit request lifecycle:
    python -m publishing.scheduler
"""
from __future__ import annotations

import argparse
import logging
import os
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from publishing.media_store import StorageAdapterError, materialize_media
from publishing.queue import claim_due_jobs, initialize_queue, mark_failed, mark_published
from publishing.store import ensure_publishing_hashtags, get_database_provider, list_media
from publishing.telegram import is_telegram_configured
from publishing.worker import run_telegram_worker
from social_connector.vk import (
    VkAdapterError,
    is_vk_community_configured,
    publish_vk_community_post,
    refresh_vk_id_tokens,
)
from social_connector.vk_media import upload_vk_wall_photo, upload_vk_wall_video
from social_connector.vk_token_store import load_vk_tokens, save_vk_tokens

LOGGER = logging.getLogger("publishing.scheduler")


def _safe_vk_text(job: dict[str, Any]) -> str:
    title = str(job.get("title") or "").strip()
    caption = ensure_publishing_hashtags(str(job.get("caption") or "").strip())
    return "\n\n".join(part for part in (title, caption) if part).strip()


def _vk_media_access_token() -> str:
    account_id = os.getenv("SOCIAL_CONNECTOR_VK_EXPECTED_USER_ID", "69001940").strip()
    stored = load_vk_tokens(account_id)
    if not stored:
        raise VkAdapterError(
            "Для запланированной публикации VK с медиа требуется сохранённая зашифрованная авторизация VK ID."
        )
    tokens, profile = stored
    if str(profile.get("account_id") or "") != account_id:
        raise VkAdapterError("Сохранённая авторизация VK ID принадлежит другому профилю.")
    expires_at = float(tokens.get("expires_at") or 0)
    if expires_at <= time.time() + 120:
        previous_scope = str(tokens.get("requested_scope") or tokens.get("scope") or "")
        tokens = refresh_vk_id_tokens(
            refresh_token=str(tokens.get("refresh_token") or ""),
            device_id=str(tokens.get("device_id") or ""),
            client_id=str(tokens.get("client_id") or ""),
            redirect_uri=str(tokens.get("redirect_uri") or ""),
        )
        tokens["requested_scope"] = previous_scope
        save_vk_tokens(account_id, tokens, profile)
    access_token = str(tokens.get("access_token") or "")
    if not access_token:
        raise VkAdapterError("VK ID не вернул действующий токен для загрузки медиа.")
    return access_token


def run_vk_worker(
    db_path: str | Path,
    media_dir: str | Path,
    *,
    worker_id: str | None = None,
    now: Any = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Publish due VK jobs; never retry uncertain remote delivery automatically."""
    if not is_vk_community_configured():
        raise VkAdapterError("Не настроен токен сообщества VK для Publishing.")
    owner = worker_id or f"vk-{uuid4().hex[:12]}"
    claimed = claim_due_jobs(db_path, owner, now=now, limit=limit, platforms=("vk",))
    media_by_key = {item["media_key"]: item for item in list_media(db_path)}
    group_id = os.getenv("SOCIAL_CONNECTOR_VK_COMMUNITY_ID", "").strip()
    results: list[dict[str, Any]] = []

    for job in claimed:
        posting_started = False
        try:
            message = _safe_vk_text(job)
            if not message:
                raise VkAdapterError("Публикация VK не содержит текста.")
            attachments: list[str] = []
            media_key = str(job.get("media_key") or "")
            if media_key:
                if not group_id:
                    raise VkAdapterError(
                        "Для автоматической загрузки медиа VK задайте SOCIAL_CONNECTOR_VK_COMMUNITY_ID."
                    )
                media = media_by_key.get(media_key)
                if not media:
                    raise StorageAdapterError("Вложение задания не найдено в приватной медиатеке Publishing.")
                user_token = _vk_media_access_token()
                with materialize_media(media_dir, media) as media_path:
                    media_bytes = media_path.read_bytes()
                mime_type = str(media.get("mime_type") or "").lower()
                filename = str(media.get("original_name") or "media")
                if mime_type.startswith("image/"):
                    uploaded = upload_vk_wall_photo(
                        group_id=group_id, filename=filename, media_bytes=media_bytes,
                        mime_type=mime_type, user_token=user_token,
                    )
                elif mime_type.startswith("video/"):
                    uploaded = upload_vk_wall_video(
                        group_id=group_id, filename=filename, media_bytes=media_bytes,
                        mime_type=mime_type, user_token=user_token,
                        title=str(job.get("title") or filename),
                        description=str(job.get("description") or ""),
                    )
                else:
                    raise VkAdapterError("Для автоматической публикации VK подходят только фото и видео.")
                attachments.append(str(uploaded["attachment"]))

            # A stable per-job GUID is an additional duplicate safeguard.
            posting_started = True
            remote = publish_vk_community_post(
                message=message, guid=str(job["job_id"]),
                attachments=attachments or None, group_id=group_id or None,
            )
            if not isinstance(remote, dict) or not remote.get("post_id") or not remote.get("url"):
                raise VkAdapterError("VK не вернул подтверждённый ID и ссылку публикации.")
        except Exception as exc:
            if posting_started:
                error_code = "VK_DELIVERY_UNCONFIRMED"
                safe_message = (
                    "VK не подтвердил результат отправки. Проверьте стену сообщества "
                    "перед любыми повторными действиями."
                )
                state = "unknown"
            else:
                error_code = "VK_PREPARATION_FAILED"
                safe_message = (
                    str(exc)
                    if isinstance(exc, (VkAdapterError, StorageAdapterError, ValueError))
                    else "Не удалось подготовить публикацию VK или её вложение."
                )
                state = "failed"
            try:
                mark_failed(
                    db_path, str(job["job_id"]), worker_id=owner,
                    error_code=error_code, safe_error_message=safe_message,
                    retryable=False, now=now,
                )
            except Exception:
                LOGGER.exception("Не удалось сохранить статус ошибки VK для job_id=%s", job["job_id"])
            results.append({"job_id": str(job["job_id"]), "status": state, "error": safe_message})
            continue

        post_id = str(remote["post_id"])
        remote_url = str(remote["url"])
        try:
            mark_published(
                db_path, str(job["job_id"]), worker_id=owner,
                remote_post_id=post_id, remote_url=remote_url, now=now,
            )
        except Exception:
            safe_message = (
                f"VK подтвердил публикацию {remote_url}, но Publisher не сохранил подтверждение. "
                "Не отправляйте этот пост повторно; сначала проверьте стену VK."
            )
            try:
                mark_failed(
                    db_path, str(job["job_id"]), worker_id=owner,
                    error_code="VK_PUBLISHED_STATE_SAVE_FAILED",
                    safe_error_message=safe_message, retryable=False, now=now,
                )
            except Exception:
                LOGGER.exception("Не удалось сохранить подтверждение VK для job_id=%s", job["job_id"])
            results.append({
                "job_id": str(job["job_id"]), "status": "published_state_unrecorded",
                "remote_post_id": post_id, "remote_url": remote_url, "error": safe_message,
            })
            continue

        results.append({
            "job_id": str(job["job_id"]), "status": "published",
            "remote_post_id": post_id, "remote_url": remote_url,
        })
    return results


def run_scheduler_once(
    db_path: str | Path,
    media_dir: str | Path,
    *,
    now: Any = None,
    limit: int = 5,
) -> dict[str, list[dict[str, Any]]]:
    """Synchronize planned jobs, then run each configured internal delivery adapter."""
    initialize_queue(db_path)
    output: dict[str, list[dict[str, Any]]] = {"telegram": [], "vk": []}
    if is_telegram_configured():
        try:
            output["telegram"] = run_telegram_worker(db_path, media_dir, now=now, limit=limit)
        except Exception:
            LOGGER.exception("Цикл Telegram worker завершился ошибкой")
    if is_vk_community_configured():
        try:
            output["vk"] = run_vk_worker(db_path, media_dir, now=now, limit=limit)
        except Exception:
            LOGGER.exception("Цикл VK worker завершился ошибкой")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="AI MEDIA PRO Publishing scheduler")
    parser.add_argument("--once", action="store_true", help="Выполнить один цикл и завершиться")
    parser.add_argument("--interval", type=int, default=int(os.getenv("PUBLISHING_WORKER_INTERVAL_SECONDS", "30")))
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    if args.interval < 5:
        parser.error("--interval не может быть меньше 5 секунд")
    if args.limit < 1 or args.limit > 100:
        parser.error("--limit должен быть от 1 до 100")
    if get_database_provider() != "neon_postgresql":
        raise SystemExit(
            "Планировщик требует общую постоянную Neon PostgreSQL: задайте DATABASE_URL в окружении worker."
        )

    db_path = Path(os.getenv("PUBLISHING_DB_PATH", "publishing.sqlite3"))
    media_dir = Path(os.getenv("PUBLISHING_MEDIA_DIR", "publishing_media"))
    logging.basicConfig(
        level=os.getenv("PUBLISHING_WORKER_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    LOGGER.info("Publishing scheduler запущен; интервал=%s сек.", args.interval)
    while True:
        try:
            result = run_scheduler_once(db_path, media_dir, limit=args.limit)
            for platform, items in result.items():
                counts: dict[str, int] = {}
                for item in items:
                    status = str(item.get("status") or "unknown")
                    counts[status] = counts.get(status, 0) + 1
                if counts:
                    LOGGER.info("%s: %s", platform, counts)
        except Exception:
            LOGGER.exception("Цикл Publishing scheduler завершился ошибкой")
        if args.once:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
