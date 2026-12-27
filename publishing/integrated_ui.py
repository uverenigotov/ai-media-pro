"""Publishing interface for AI MEDIA PRO with confirmed Telegram and VK delivery."""
from __future__ import annotations

import json
import os
import re
import time as _time
from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st

from media_library import get_media_asset, list_media_assets, read_media_asset
from publishing.media_store import (
    StorageAdapterError,
    check_connection,
    discard_media,
    get_storage_provider,
    get_metricool_media_url,
    import_remote_media,
    list_yandex_disk_media_files,
    materialize_media,
    save_upload,
)
from publishing.queue import (
    cancel_planned_job, claim_draft_job_for_manual_delivery, get_delivery, initialize_queue,
    mark_failed, mark_published,
)
from publishing.telegram import (
    TelegramAdapterError, is_telegram_configured,
    publish_job as publish_telegram_job, verify_telegram_connection,
)
from social_connector import VkAdapterError, get_connection_state, verify_connection
from social_connector.vk_token_store import (
    delete_vk_tokens as delete_persisted_vk_tokens,
    is_vk_token_persistence_configured,
    load_vk_tokens as load_persisted_vk_tokens,
    save_vk_tokens as save_persisted_vk_tokens,
    delete_vk_api_user_tokens as delete_persisted_vk_api_user_tokens,
    load_vk_api_user_tokens as load_persisted_vk_api_user_tokens,
    save_vk_api_user_tokens as save_persisted_vk_api_user_tokens,
)
from social_connector.vk import (
    clear_vk_id_tokens,
    consume_vk_id_pending_auth,
    create_vk_id_authorization,
    exchange_vk_id_code,
    get_vk_id_cached_profile,
    get_vk_id_tokens,
    is_vk_community_configured,
    get_vk_community_token_permissions,
    get_vk_community_id,
    poll_vk_community_longpoll_once,
    publish_vk_community_post,
    refresh_vk_id_tokens,
    start_vk_community_longpoll_session,
    store_vk_id_pending_auth,
    store_vk_id_tokens,
    vk_id_user_info,
)
from social_connector.vk_api_oauth import (
    consume_vk_api_pending_auth,
    create_vk_api_authorization,
    exchange_vk_api_code,
    is_vk_api_oauth_configured,
    is_legacy_vk_api_access_token_configured,
    get_legacy_vk_api_access_token,
    store_vk_api_pending_auth,
    verify_vk_api_user_token,
)
from publishing.video_transform import VIDEO_FORMATS, extract_video_thumbnail, transform_video
from publishing.metricool_mcp import MetricoolMCPClient, MetricoolMCPError
from publishing.metricool_gbp import (
    brand_identifier, build_gbp_schedule_arguments, find_gbp_brand,
    find_scheduling_tool, parse_schedule_result, request_fingerprint,
    prepare_gbp_text, validate_gbp_image_bytes, validate_gbp_video_bytes, validate_gbp_text,
    validate_gbp_brand_timezone, MetricoolProviderRejected,
)
from publishing.metricool_tiktok import (
    build_tiktok_schedule_arguments, find_tiktok_brand,
    validate_tiktok_brand_timezone, validate_tiktok_media_set,
    tiktok_request_fingerprint,
)
from publishing.metricool_youtube import (
    build_youtube_schedule_arguments, find_youtube_brand,
    validate_youtube_brand_timezone, validate_youtube_video,
    youtube_request_fingerprint,
)
from publishing.metricool_instagram import (
    build_instagram_schedule_arguments, find_instagram_brand,
    validate_instagram_brand_timezone, validate_instagram_media,
    validate_instagram_media_set,
)
from publishing.metricool_store import (
    MetricoolStoreError, complete_gbp_schedule, get_gbp_schedule,
    is_persistent_token_storage_configured, mark_gbp_schedule_failed, mark_gbp_schedule_unknown,
    reserve_gbp_schedule, save_oauth_pending,
)
from publishing.metricool_store import (
    complete_instagram_schedule, get_instagram_schedule,
    mark_instagram_schedule_failed, mark_instagram_schedule_unknown,
    reserve_instagram_schedule,
)
from publishing.metricool_store import (
    complete_tiktok_schedule, get_tiktok_schedule,
    mark_tiktok_schedule_failed, mark_tiktok_schedule_unknown,
    reserve_tiktok_schedule,
)
from publishing.metricool_store import (
    complete_youtube_schedule, get_youtube_schedule,
    mark_youtube_schedule_failed, mark_youtube_schedule_unknown,
    reserve_youtube_schedule,
)
from publishing.metricool_oauth import (
    MetricoolOAuthError, begin_authorization,
    get_valid_access_token, load_tokens, save_tokens, clear_tokens,
)
from social_connector.vk_media import (
    check_vk_wall_photo_upload_permission,
    upload_vk_wall_photo,
    upload_vk_wall_video,
)
from publishing.store import (
    create_jobs,
    delete_job,
    get_events,
    initialize,
    list_jobs,
    list_media,
    normalize_schedule,
    register_media,
    test_database_connection,
    ensure_publishing_hashtags,
    get_database_provider,
    DatabaseConnectionError,
)

PLATFORM_LABELS = {
    "YouTube": "youtube",
    "TikTok": "tiktok",
    "Instagram": "instagram",
    "Facebook": "facebook",
    "VK": "vk",
    "Telegram": "telegram",
    "MAX": "max",
    "Google Business Profile": "google_business_profile",
    "Яндекс Карты": "yandex_maps",
}
DELIVERY_LABELS = {
    "pending": "В очереди — ожидает worker",
    "processing": "Обрабатывается",
    "published": "Опубликовано",
    "failed": "Ошибка — нужна проверка",
    "cancelled": "Отменено",
}
JOB_LABELS = {"draft": "Черновик", "planned": "Запланировано", "cancelled": "Отменено"}
MEDIA_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
MEDIA_SUFFIX_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
}


def _asset_media_type(asset: dict[str, Any]) -> str:
    """Normalize legacy MIME aliases and fall back to the recorded filename extension."""
    mime_type = _clean_text(asset.get("mime_type")).lower()
    aliases = {
        "image/jpg": "image/jpeg",
        "image/pjpeg": "image/jpeg",
        "image/x-png": "image/png",
    }
    mime_type = aliases.get(mime_type, mime_type)
    if mime_type in MEDIA_EXTENSIONS:
        return mime_type
    original_name = _clean_text(asset.get("original_name"))
    stored_name = _clean_text(asset.get("stored_name"))
    suffix = Path(original_name or stored_name).suffix.lower()
    return MEDIA_SUFFIX_TYPES.get(suffix, "")


def _yandex_media_type(item: dict[str, Any]) -> str:
    """Resolve Yandex Disk media MIME type from Bridge metadata or extension."""
    mime_type = _clean_text(item.get("type") or item.get("mime_type")).lower()
    aliases = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}
    mime_type = aliases.get(mime_type, mime_type)
    if mime_type in {"image/jpeg", "image/png", "image/gif", "video/mp4", "video/quicktime"}:
        return mime_type
    name = _clean_text(item.get("name") or item.get("filename"))
    return MEDIA_SUFFIX_TYPES.get(Path(name).suffix.lower(), "")


def _asset_upload_name(asset: dict[str, Any]) -> str:
    """Use normalized MIME metadata, falling back to the media-library filename."""
    original = Path(_clean_text(asset.get("original_name")) or "media")
    extension = MEDIA_EXTENSIONS.get(_asset_media_type(asset))
    if not extension:
        raise ValueError("Этот тип изображения не поддерживается публикациями.")
    return f"{original.stem or 'media'}{extension}"


def _vk_media_scope_available(tokens: Any) -> bool:
    """Return True only when VK's token response explicitly includes both media scopes.

    Locally remembered requested_scope is deliberately not treated as a grant:
    only the scope field returned by VK can support this informational check.
    Actual method access is verified separately by calling the relevant VK API method.
    """
    if not isinstance(tokens, dict):
        return False
    scope_value = tokens.get("scope")
    if isinstance(scope_value, (list, tuple, set)):
        scopes = {str(item).strip() for item in scope_value if str(item).strip()}
    elif isinstance(scope_value, str):
        scopes = set(scope_value.replace(",", " ").split())
    else:
        return False
    return {"photos", "videos"}.issubset(scopes)


def _vk_media_token_available(tokens: Any) -> bool:
    """A connected user access token is enough to offer a live VK API check."""
    return isinstance(tokens, dict) and bool(str(tokens.get("access_token") or "").strip())


def _current_vk_media_access_token() -> str:
    """Return the separately authorized VK API user token used by photo/video upload."""
    token_key = "social_connector_vk_api_user_tokens"
    profile_key = "social_connector_vk_api_user_profile"
    active_tokens = st.session_state.get(token_key)
    profile = st.session_state.get(profile_key)
    if not isinstance(active_tokens, dict) or not active_tokens.get("access_token"):
        try:
            persisted = load_persisted_vk_api_user_tokens("69001940")
        except Exception as exc:
            raise VkAdapterError(
                "Не удалось загрузить пользовательскую авторизацию VK API из Neon. "
                "Проверьте соединение и ключ шифрования."
            ) from exc
        if persisted:
            active_tokens, profile = persisted
            st.session_state[token_key] = active_tokens
            st.session_state[profile_key] = profile
            st.session_state["social_connector_vk_api_user_persistence_status"] = "loaded"
    if not isinstance(active_tokens, dict) or not active_tokens.get("access_token"):
        return ""
    expires_at = float(active_tokens.get("expires_at") or 0)
    if expires_at and expires_at <= _time.time() + 120:
        raise VkAdapterError(
            "Пользовательская авторизация VK API истекла. Переподключите VK API для загрузки фото и видео."
        )
    return str(active_tokens.get("access_token") or "")


def _vk_media_scope_status(tokens: Any) -> str:
    """Describe only the grant metadata VK actually returned, never requested scopes."""
    if not isinstance(tokens, dict) or not tokens.get("scope"):
        return "VK ID не передал фактический список разрешений; доступ проверяется вызовом VK API."
    if _vk_media_scope_available(tokens):
        return "В ответе VK ID указаны photos/videos; доступ к методу всё равно проверяется отдельно."
    return "В ответе VK ID не подтверждены оба разрешения photos/videos; проверка метода VK API покажет фактический доступ."


def _clean_text(value: Any) -> str:
    """Convert nullable dataframe values to clean display text."""
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in {"nan", "nat", "<na>"}:
        return ""
    return text


def _job_carousel_media_keys(job: dict[str, Any]) -> list[str]:
    """Read the ordered media group saved for Instagram/TikTok, preserving legacy jobs."""
    payload = job.get("platform_payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}
    if not isinstance(payload, dict):
        return []
    keys = payload.get("carousel_media_keys") or []
    if not isinstance(keys, list):
        return []
    return [str(key) for key in keys if str(key or "").strip()]


def _today_in_timezone(timezone_name: str, now: datetime | None = None) -> date:
    """Return today's date in the selected IANA timezone, not the server timezone."""
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Неизвестный часовой пояс: {timezone_name}") from exc
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("Для расчёта даты требуется время с указанием часового пояса.")
    return current.astimezone(zone).date()


def _post_label(post: dict[str, Any]) -> str:
    post_id = _clean_text(post.get("id")) or "?"
    title = _clean_text(post.get("title")) or "Без заголовка"
    pub_date = _clean_text(post.get("pub_date")) or "без даты"
    return f"#{post_id} · {title} · {pub_date}"


def build_publication_preview(
    *,
    title: str,
    caption: str,
    description: str = "",
    platforms: list[str] | None = None,
    media_name: str = "",
    media_type: str = "",
    scheduled_at: str = "",
    timezone_name: str = "",
) -> dict[str, Any]:
    """Build a platform-neutral preview model shared by every social adapter."""
    return {
        "title": _clean_text(title),
        "caption": _clean_text(caption),
        "description": _clean_text(description),
        "platforms": list(platforms or []),
        "media_name": _clean_text(media_name),
        "media_type": _clean_text(media_type),
        "scheduled_at": _clean_text(scheduled_at),
        "timezone_name": _clean_text(timezone_name),
    }


def render_publication_preview(preview: dict[str, Any], media_bytes: bytes | None = None) -> None:
    """Render the common preview; platform-specific renderers can extend this later."""
    with st.container(border=True):
        st.markdown("#### 👁 Предпросмотр публикации")
        if preview.get("title"):
            st.markdown(f"**{preview['title']}**")
        if preview.get("caption"):
            st.write(preview["caption"])
        if preview.get("description"):
            st.caption(preview["description"])
        platforms = preview.get("platforms") or []
        st.caption("Площадки: " + (", ".join(platforms) if platforms else "не выбраны"))
        media_type = str(preview.get("media_type") or "").lower()
        media_name = preview.get("media_name") or "Прикреплённый файл"
        if media_bytes and media_type.startswith("image/"):
            st.image(
                media_bytes,
                caption=media_name,
                use_container_width=True,
            )
        elif media_bytes and media_type.startswith("video/"):
            st.video(media_bytes, format=media_type)
            st.caption(media_name)
        elif preview.get("media_name"):
            st.caption(
                f"Вложение: {media_name} · "
                f"{media_type or 'тип не определён'}. "
                "Для этого типа файла встроенный просмотр не поддерживается."
            )
        if preview.get("scheduled_at"):
            st.caption(
                f"Планируемое время: {preview['scheduled_at']} "
                f"({preview.get('timezone_name') or 'часовой пояс не указан'})"
            )
        st.caption("Это общий предпросмотр содержания. Он не отправляет публикацию.")


def create_draft_from_source_post(
    db_path: str | Path,
    post: dict[str, Any],
    *,
    media_bytes: bytes | None = None,
    media_name: str = "",
    media_type: str = "",
    media_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Create one draft in the unified Publishing queue from a planner post.

    This is a safe handoff only: it never invokes a platform adapter or worker.
    A verified local media-library asset may be copied into the shared Publishing store.
    Repeated clicks for the same source post and platform reuse the existing job.
    """
    platform_map = {
        "VK": "vk",
        "Telegram": "telegram",
        "Instagram": "instagram",
        "Facebook": "facebook",
        "YouTube": "youtube",
        "TikTok": "tiktok",
        "MAX": "max",
        "Google Business Profile": "google_business_profile",
        "Яндекс Карты": "yandex_maps",
    }
    channel = _clean_text(post.get("channel"))
    platform = platform_map.get(channel)
    if not platform:
        raise ValueError(f"Для площадки «{channel or 'не указана'}» нет соответствия в Publishing.")

    initialize(db_path)
    initialize_queue(db_path)
    source_id = _clean_text(post.get("id"))
    existing = [
        job for job in list_jobs(db_path)
        if source_id
        and _clean_text(job.get("source_post_id")) == source_id
        and job.get("platform") == platform
        and job.get("status") != "cancelled"
    ]
    if existing:
        return {"created": False, "job_id": str(existing[0]["job_id"])}

    caption = "\n\n".join(
        part for part in (
            _clean_text(post.get("content")),
            _clean_text(post.get("hashtags")),
        ) if part
    )
    media_key = None
    if media_bytes:
        if not media_dir or not media_name:
            raise ValueError("Для передачи вложения не задано хранилище или имя файла.")
        saved_media = save_upload(BytesIO(media_bytes), media_name, media_dir)
        try:
            media_key = register_media(db_path, saved_media)
            if media_key != saved_media["media_key"]:
                discard_media(saved_media)
        except Exception:
            discard_media(saved_media)
            raise
        expected_type = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}.get(str(media_type or "").lower(), str(media_type or "").lower())
        if expected_type and expected_type != str(saved_media.get("mime_type") or ""):
            raise ValueError("Тип переданного файла не совпал с проверенной сигнатурой.")
    job_ids = create_jobs(
        db_path,
        platforms=[platform],
        title=_clean_text(post.get("title")),
        caption=caption,
        media_key=media_key,
        source_post_id=source_id or None,
        status="draft",
    )
    return {"created": True, "job_id": job_ids[0], "media_attached": bool(media_key)}


def publish_vk_draft_job(
    db_path: str | Path,
    job: dict[str, Any],
    *,
    media_dir: str | Path | None = None,
    user_token: str | None = None,
) -> dict[str, Any]:
    """Publish a confirmed VK draft; distinguish API delivery from queue persistence."""
    if str(job.get("platform") or "") != "vk":
        raise ValueError("Эта операция предназначена только для публикаций VK.")
    if job.get("media_key") and not user_token:
        raise ValueError("Для загрузки фото или видео подключите отдельную авторизацию VK с правами photos/video.")
    message = "\n\n".join(
        part for part in (
            _clean_text(job.get("title")),
            ensure_publishing_hashtags(_clean_text(job.get("caption"))),
        ) if part
    )
    if not message:
        raise ValueError("Добавьте заголовок или текст публикации.")
    worker_id = "manual-vk-" + uuid4().hex
    claim_draft_job_for_manual_delivery(
        db_path, str(job["job_id"]), worker_id=worker_id
    )
    posting_started = False
    try:
        attachments: list[str] = []
        if job.get("media_key"):
            if media_dir is None:
                raise ValueError("Не задано хранилище медиа для загрузки в VK.")
            media_record = next(
                (item for item in list_media(db_path) if str(item.get("media_key")) == str(job["media_key"])),
                None,
            )
            if not media_record:
                raise ValueError("Вложение задания не найдено в медиатеке Publishing.")
            with materialize_media(media_dir, media_record) as media_path:
                media_bytes = media_path.read_bytes()
            group_id = get_vk_community_id()
            mime_type = str(media_record.get("mime_type") or "").lower()
            filename = str(media_record.get("original_name") or "media")
            if mime_type.startswith("image/"):
                uploaded = upload_vk_wall_photo(
                    group_id=group_id, filename=filename, media_bytes=media_bytes,
                    mime_type=mime_type, user_token=user_token or "",
                )
            elif mime_type.startswith("video/"):
                uploaded = upload_vk_wall_video(
                    group_id=group_id, filename=filename, media_bytes=media_bytes,
                    mime_type=mime_type, user_token=user_token or "",
                    title=str(job.get("title") or filename),
                    description=str(job.get("description") or ""),
                )
            else:
                raise ValueError("VK принимает в этой публикации только фото или видео.")
            attachments.append(str(uploaded["attachment"]))
        post_args = {
            "message": message,
            "guid": str(job["job_id"]),
        }
        if attachments:
            post_args["attachments"] = attachments
        posting_started = True
        result = publish_vk_community_post(**post_args)
        if not isinstance(result, dict) or not result.get("post_id") or not result.get("url"):
            raise VkAdapterError("VK не вернул полный идентификатор и ссылку подтверждённой публикации.")
    except Exception as exc:
        if posting_started:
            error_code = "VK_DELIVERY_UNCONFIRMED"
            safe_message = (
                "VK не подтвердил результат отправки. Проверьте стену сообщества "
                "перед любыми повторными действиями."
            )
        else:
            error_code = "VK_PREPARATION_FAILED"
            safe_message = (
                str(exc) if isinstance(exc, (VkAdapterError, StorageAdapterError, ValueError))
                else "Не удалось подготовить вложение или параметры публикации VK."
            )
        try:
            mark_failed(
                db_path,
                str(job["job_id"]),
                worker_id=worker_id,
                error_code=error_code,
                safe_error_message=safe_message,
                retryable=False,
            )
        except Exception:
            # Keep the original delivery/preparation diagnostic. The job remains
            # claimed if the database is unavailable; never trigger a blind resend.
            pass
        if isinstance(exc, (VkAdapterError, ValueError)) and not posting_started:
            raise
        raise VkAdapterError(safe_message) from exc

    remote_url = str(result["url"])
    remote_post_id = str(result["post_id"])
    try:
        mark_published(
            db_path,
            str(job["job_id"]),
            worker_id=worker_id,
            remote_post_id=remote_post_id,
            remote_url=remote_url,
        )
    except Exception as exc:
        safe_message = (
            f"VK подтвердил публикацию №{remote_post_id} ({remote_url}), "
            "но Publisher не смог сохранить подтверждение в очереди. "
            "Не отправляйте этот пост повторно; проверьте стену VK и запись задания."
        )
        try:
            mark_failed(
                db_path,
                str(job["job_id"]),
                worker_id=worker_id,
                error_code="VK_PUBLISHED_STATE_SAVE_FAILED",
                safe_error_message=safe_message,
                retryable=False,
            )
        except Exception:
            pass
        raise VkAdapterError(safe_message) from exc
    return result


def publish_telegram_draft_job(
    db_path: str | Path,
    job: dict[str, Any],
    *,
    media_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Publish a confirmed Telegram draft and keep confirmed sends distinct from DB errors."""
    if str(job.get("platform") or "") != "telegram":
        raise ValueError("Эта операция предназначена только для публикаций Telegram.")
    if not is_telegram_configured():
        raise TelegramAdapterError("Telegram Publishing не настроен: проверьте отдельные реквизиты Publishing.")

    worker_id = "manual-telegram-" + uuid4().hex
    claim_draft_job_for_manual_delivery(
        db_path, str(job["job_id"]), worker_id=worker_id
    )
    try:
        media_context = None
        media_key = job.get("media_key")
        if media_key:
            if media_dir is None:
                raise TelegramAdapterError("Не задано приватное хранилище медиа для Telegram.")
            media_record = next(
                (
                    item for item in list_media(db_path)
                    if str(item.get("media_key")) == str(media_key)
                ),
                None,
            )
            if not media_record:
                raise TelegramAdapterError("Вложение задания не найдено в медиатеке Publishing.")
            media_context = materialize_media(media_dir, media_record)

        if media_context is None:
            remote = publish_telegram_job(job)
        else:
            with media_context as media_path:
                remote = publish_telegram_job(job, media_path)
        if not isinstance(remote, dict) or not remote.get("message_id"):
            raise TelegramAdapterError(
                "Telegram не вернул ID подтверждённого сообщения. Проверьте канал перед повторной отправкой."
            )
    except Exception as exc:
        safe_message = (
            str(exc) if isinstance(exc, (TelegramAdapterError, StorageAdapterError))
            else "Telegram не подтвердил результат отправки. Проверьте канал и историю задания перед повтором."
        )
        try:
            mark_failed(
                db_path,
                str(job["job_id"]),
                worker_id=worker_id,
                error_code="TELEGRAM_MANUAL_DELIVERY_UNCONFIRMED",
                safe_error_message=safe_message,
                retryable=False,
            )
        except Exception:
            pass
        if isinstance(exc, TelegramAdapterError):
            raise
        raise TelegramAdapterError(safe_message) from exc

    message_id = str(remote.get("message_id") or "")
    try:
        mark_published(
            db_path,
            str(job["job_id"]),
            worker_id=worker_id,
            remote_post_id=message_id,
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
                str(job["job_id"]),
                worker_id=worker_id,
                error_code="TELEGRAM_PUBLISHED_STATE_SAVE_FAILED",
                safe_error_message=safe_message,
                retryable=False,
            )
        except Exception:
            pass
        raise TelegramAdapterError(safe_message) from exc
    return remote

def publish_bulk_draft_job(
    db_path: str | Path,
    job: dict[str, Any],
    *,
    media_dir: str | Path | None = None,
    vk_user_token: str | None = None,
) -> dict[str, Any]:
    """Immediately publish a user-selected VK/Telegram draft or scheduled job."""
    if str(job.get("status") or "") not in {"draft", "planned"}:
        raise ValueError("Немедленно отправлять можно только черновик или запланированное задание.")
    platform = str(job.get("platform") or "")
    if platform == "vk":
        return publish_vk_draft_job(
            db_path, job, media_dir=media_dir, user_token=vk_user_token,
        )
    if platform == "telegram":
        return publish_telegram_draft_job(db_path, job, media_dir=media_dir)
    raise ValueError(f"Для площадки {platform.upper() or 'не указана'} нет прямого адаптера отправки.")


def render_metricool_connection_panel() -> None:
    """Metricool OAuth connection and read-only brand diagnostics inside the Publisher."""
    with st.expander("Metricool — подключение бренда и площадок", expanded=False):
        token_key = "publishing_metricool_oauth_tokens"
        status_key = "publishing_metricool_oauth_status"

        # OAuth return is processed globally before navigation is rendered.

        tokens = st.session_state.get(token_key)
        if not tokens:
            try:
                tokens = load_tokens()
                if tokens:
                    st.session_state[token_key] = tokens
                    st.session_state[status_key] = "saved"
            except MetricoolOAuthError as exc:
                st.warning(str(exc))

        client = None
        if not tokens:
            client = MetricoolMCPClient()
            if not client.configured:
                if not is_persistent_token_storage_configured():
                    st.warning(
                        "OAuth пока не запускается: для безопасного возврата из Metricool "
                        "нужны Neon PostgreSQL и METRICOOL_TOKEN_ENCRYPTION_KEY в Streamlit Secrets. "
                        "Сначала настройте постоянное зашифрованное хранилище; токены и PKCE "
                        "не будут оставляться только в памяти браузерной сессии."
                    )
                    return
                st.info(
                    "Для подключения Publisher к Metricool требуется OAuth. "
                    "Само подключение Google Business Profile в аккаунте Metricool повторять не нужно."
                )
                if st.button("Подключить Metricool через OAuth", key="publishing_metricool_oauth_start"):
                    try:
                        auth_url, pending = begin_authorization()
                        save_oauth_pending(pending)
                        st.link_button(
                            "Открыть безопасную авторизацию Metricool",
                            auth_url,
                            type="primary",
                        )
                        st.caption(
                            "После подтверждения Metricool вернёт вас в этот Publisher. "
                            "Одноразовый PKCE-запрос сохранён в зашифрованном Neon-хранилище."
                        )
                    except (MetricoolOAuthError, MetricoolStoreError) as exc:
                        st.error(str(exc))
                return
            persistence = "secret"
        else:
            try:
                access_token, refreshed = get_valid_access_token(tokens)
                st.session_state[token_key] = refreshed
                if refreshed != tokens:
                    try:
                        save_tokens(refreshed)
                    except MetricoolOAuthError as persist_error:
                        st.warning(f"Токен обновлён в текущей сессии, но постоянное сохранение не удалось: {persist_error}")
                client = MetricoolMCPClient(access_token=access_token)
            except (MetricoolOAuthError, MetricoolMCPError) as exc:
                st.error(str(exc))
                if st.button("Отключить и подключить заново", key="publishing_metricool_reconnect"):
                    st.session_state.pop(token_key, None)
                    clear_tokens()
                    st.rerun()
                return
            persistence = st.session_state.get(status_key, "saved")
        st.success(
            "Metricool авторизован"
            + (" · токен получен из Streamlit Secrets" if persistence == "secret"
               else " · токены сохранены в зашифрованном хранилище" if persistence == "saved"
               else " · токены доступны только в текущей сессии")
        )
        left, right = st.columns(2)
        with left:
            if st.button("Проверить бренд и Google Business Profile", key="publishing_metricool_readonly_check"):
                try:
                    result = client.get_brands()
                    brands = client.parse_brands(result)
                    st.session_state["publishing_metricool_brands"] = brands
                    if not brands:
                        st.warning("Metricool ответил, но список брендов не удалось распознать.")
                    for brand in brands:
                        brand_name = str(brand.get("label") or brand.get("name") or "Бренд")
                        networks = sorted(client.connected_networks(brand))
                        st.markdown(f"**{brand_name}**")
                        st.caption(
                            "Подключённые сети: "
                            + (", ".join(networks) if networks else "не обнаружены")
                        )
                        if client.is_provider_connected(brand, "gmb"):
                            st.success("Google Business Profile подключён (provider: gmb).")
                    if brands:
                        st.success("Проверка завершена. Публикации не создавались и не отправлялись.")
                except MetricoolMCPError as exc:
                    st.error(f"Metricool: {exc}")
        with right:
            if persistence == "secret":
                st.caption("Токен управляется в Streamlit Secrets; приложение его не изменяет.")
            elif st.button("Отключить Metricool", key="publishing_metricool_disconnect"):
                st.session_state.pop(token_key, None)
                st.session_state.pop(status_key, None)
                st.session_state.pop("publishing_metricool_mcp_client", None)
                st.session_state.pop("publishing_metricool_brands_cache", None)
                clear_tokens()
                st.success("Авторизация Metricool отключена в AI MEDIA PRO Publisher.")
                st.rerun()



def _cached_metricool_client(access_token: str) -> MetricoolMCPClient:
    """Reuse the per-session MCP client so its initialized session and tool cache survive reruns."""
    cache_key = "publishing_metricool_mcp_client"
    cached = st.session_state.get(cache_key)
    if isinstance(cached, MetricoolMCPClient) and cached.access_token == access_token:
        return cached
    client = MetricoolMCPClient(access_token=access_token)
    st.session_state[cache_key] = client
    st.session_state.pop("publishing_metricool_brands_cache", None)
    return client


def _metricool_client_for_publishing() -> MetricoolMCPClient:
    token_key = "publishing_metricool_oauth_tokens"
    tokens = st.session_state.get(token_key)
    if not tokens:
        secret_client = MetricoolMCPClient()
        if secret_client.configured:
            return _cached_metricool_client(secret_client.access_token)
        tokens = load_tokens()
    if not tokens:
        raise MetricoolOAuthError("Metricool не авторизован в AI MEDIA PRO Publisher.")
    access_token, refreshed = get_valid_access_token(tokens)
    st.session_state[token_key] = refreshed
    if refreshed != tokens:
        persisted = save_tokens(refreshed)
        st.session_state["publishing_metricool_oauth_status"] = (
            "saved" if persisted else "session_only"
        )
    return _cached_metricool_client(access_token)


def _metricool_brands_for_publishing(
    client: MetricoolMCPClient, *, force_refresh: bool = False
) -> list[dict[str, Any]]:
    """Reuse the brand list briefly; brand connections rarely change during one publishing session."""
    cache_key = "publishing_metricool_brands_cache"
    cached = st.session_state.get(cache_key)
    if (
        not force_refresh
        and isinstance(cached, dict)
        and cached.get("client") is client
        and _time.monotonic() - float(cached.get("cached_at", 0)) < 90
    ):
        return list(cached.get("brands") or [])
    brands = client.parse_brands(client.get_brands())
    st.session_state[cache_key] = {
        "client": client,
        "brands": brands,
        "cached_at": _time.monotonic(),
    }
    return list(brands)




def _metricool_find_tool(tools: list, *names: str):
    wanted = {name.casefold() for name in names}
    return next((tool for tool in tools if tool.name.casefold() in wanted), None)


def _metricool_readonly_arguments(
    tool, *, brand: dict[str, Any], network: str, start_date: date,
    end_date: date, metrics: list[str] | None = None,
    timezone_name: str | None = None,
) -> dict[str, Any]:
    """Build read-only Metricool arguments from the live MCP tool schema."""
    schema = tool.input_schema or {}
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        raise MetricoolMCPError("Metricool не вернул схему параметров аналитического инструмента.")
    brand_id = brand_identifier(brand)
    timezone_value = str(timezone_name or brand.get("timezone") or "Europe/Moscow")
    try:
        zone = ZoneInfo(timezone_value)
    except (ZoneInfoNotFoundError, ValueError):
        raise MetricoolMCPError("Metricool вернул некорректный часовой пояс бренда.") from None
    start_iso = datetime.combine(start_date, time.min, tzinfo=zone).isoformat()
    end_iso = datetime.combine(end_date, time.max.replace(microsecond=0), tzinfo=zone).isoformat()
    network_key = str(network or "").casefold()
    metricool_network = {
        "gmb": "googleBusinessProfile",
        "google_business_profile": "googleBusinessProfile",
        "googlebusinessprofile": "googleBusinessProfile",
    }.get(network_key, network)
    values = {
        "blogid": brand_id, "brandid": brand_id,
        "start": start_iso, "startdate": start_iso, "initdate": start_iso,
        "from": start_iso, "fromdate": start_iso,
        "end": end_iso, "enddate": end_iso, "todate": end_iso, "to": end_iso,
        "timezone": timezone_value, "timezonename": timezone_value,
        "network": metricool_network, "provider": metricool_network,
        "socialnetwork": network,
        "metric": list(metrics or []), "metrics": list(metrics or []),
    }
    arguments: dict[str, Any] = {}
    for key, prop_schema in properties.items():
        normalized = "".join(ch for ch in str(key).casefold() if ch.isalnum())
        if normalized not in values:
            continue
        value = values[normalized]
        prop_type = prop_schema.get("type") if isinstance(prop_schema, dict) else None
        if prop_type == "integer":
            value = int(value)
        elif prop_type == "number":
            value = float(value)
        elif prop_type == "string" and normalized in {"metric", "metrics"}:
            value = ",".join(value)
        enum = prop_schema.get("enum") if isinstance(prop_schema, dict) else None
        if isinstance(enum, list) and value not in enum:
            raise MetricoolMCPError(
                f"Инструмент Metricool не принимает значение «{value}» для поля {key}. "
                "Выберите сеть, поддерживаемую этим инструментом."
            )
        arguments[key] = value
    missing = sorted(set(schema.get("required") or []) - set(arguments))
    if missing:
        raise MetricoolMCPError(
            "Не удалось безопасно заполнить обязательные параметры аналитики Metricool: " + ", ".join(missing)
        )
    return arguments

def _metricool_result_payload(result: dict[str, Any]) -> Any:
    """Decode MCP text content when it contains JSON; otherwise preserve the text."""
    structured = result.get("structuredContent")
    if isinstance(structured, (dict, list)):
        return structured
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            raw_text = item.get("text")
            if not isinstance(raw_text, str):
                continue
            try:
                return json.loads(raw_text)
            except json.JSONDecodeError:
                return raw_text
    return result


def _metricool_metric_choices(payload: Any) -> dict[str, str]:
    """Return user-facing Metricool metric labels mapped to their field IDs."""
    choices: dict[str, str] = {}

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            field_id = value.get("fieldId") or value.get("field_id")
            label = value.get("metricLabel") or value.get("label") or value.get("name")
            description = str(value.get("description") or "")
            if field_id and label:
                label_text = str(label).strip()
                if label_text.casefold().startswith("deprecated") or "do not use" in description.casefold():
                    return
                choices[f"{label_text} · {field_id}"] = str(field_id)
                return
            for nested in value.values():
                visit(nested)
        elif isinstance(value, (list, tuple)):
            for nested in value:
                visit(nested)
        elif isinstance(value, str) and value.strip():
            # Backward compatibility with older servers that returned metric names as strings.
            choices.setdefault(value.strip(), value.strip())

    visit(payload)
    return choices

def render_metricool_analytics_panel(default_timezone: str) -> None:
    """Read-only Metricool analytics using only tools discovered from the live MCP schema."""
    with st.expander("📊 Аналитика Metricool · только чтение", expanded=False):
        try:
            client = _metricool_client_for_publishing()
        except (MetricoolOAuthError, MetricoolMCPError) as exc:
            st.caption(f"Аналитика появится после подключения Metricool в этом Publisher: {exc}")
            return
        catalog_key = "publishing_metricool_readonly_catalog"
        brands_key = "publishing_metricool_analytics_brands"
        if st.button("Обновить инструменты и бренды Metricool", key="publishing_metricool_load_analytics"):
            try:
                st.session_state[catalog_key] = client.list_tools(force_refresh=True)
                st.session_state[brands_key] = _metricool_brands_for_publishing(
                    client, force_refresh=True
                )
            except MetricoolMCPError as exc:
                st.error(f"Не удалось получить инструменты/бренды Metricool: {exc}")
        if not st.session_state.get(catalog_key) or not st.session_state.get(brands_key):
            st.caption("Нажмите кнопку, чтобы безопасно прочитать бренды и актуальный список read-only инструментов.")
            return
        tools = st.session_state.get(catalog_key) or []
        brands = st.session_state.get(brands_key) or []
        if not brands:
            st.warning("Metricool не вернул доступные бренды.")
            return
        metrics_tool = _metricool_find_tool(tools, "getAnalyticsAvailableMetrics", "get_metrics")
        analytics_tool = _metricool_find_tool(tools, "getAnalyticsDataByMetrics", "get_analytics")
        best_time_tool = _metricool_find_tool(tools, "getBestTimeToPostByNetwork", "get_best_time_to_post")
        scheduled_posts_tool = _metricool_find_tool(tools, "getScheduledPosts", "get_scheduled_posts")
        if not metrics_tool or not analytics_tool:
            st.warning(
                "В Metricool не найдены getAnalyticsAvailableMetrics и/или "
                "getAnalyticsDataByMetrics. Обновите список инструментов и проверьте доступы."
            )
            st.caption("Обнаруженные инструменты: " + ", ".join(tool.name for tool in tools))
            return
        brand_labels = [str(b.get("label") or b.get("name") or brand_identifier(b)) for b in brands]
        selected_brand_label = st.selectbox("Бренд Metricool", options=brand_labels, key="publishing_metricool_analytics_brand")
        brand = brands[brand_labels.index(selected_brand_label)]
        connected = sorted(client.connected_networks(brand))
        if not connected:
            st.warning("У выбранного бренда Metricool не обнаружены подключённые социальные сети.")
            return
        network_labels = {
            "gmb": "Google Business Profile", "facebook": "Facebook", "instagram": "Instagram",
            "pinterest": "Pinterest", "youtube": "YouTube", "tiktok": "TikTok",
            "linkedin": "LinkedIn", "twitter": "X / Twitter", "threads": "Threads", "bluesky": "Bluesky",
        }
        selected_network = st.selectbox(
            "Площадка", options=connected,
            format_func=lambda value: network_labels.get(value, value.upper()),
            key="publishing_metricool_analytics_network",
        )
        timezone_name = str(brand.get("timezone") or default_timezone)
        try:
            today = _today_in_timezone(timezone_name)
        except ValueError:
            today = datetime.now(timezone.utc).date()
        col_start, col_end = st.columns(2)
        with col_start:
            start_date = st.date_input("Начало периода", value=today - timedelta(days=7), key="publishing_metricool_analytics_start")
        with col_end:
            end_date = st.date_input("Конец периода", value=today, key="publishing_metricool_analytics_end")
        if start_date > end_date:
            st.error("Начало периода не может быть позже окончания.")
            return
        st.caption(f"Бренд: {selected_brand_label} · часовой пояс: {timezone_name}. Все запросы в этом блоке только читают данные Metricool.")
        brand_id = brand_identifier(brand)
        metric_cache_key = f"publishing_metricool_metrics_{brand_id}_{selected_network}"
        result_cache_key = f"publishing_metricool_analytics_result_{brand_id}_{selected_network}"
        if st.button("1. Получить доступные показатели", key="publishing_metricool_get_metrics"):
            try:
                args = _metricool_readonly_arguments(
                    metrics_tool, brand=brand, network=selected_network,
                    start_date=start_date, end_date=end_date, timezone_name=timezone_name,
                )
                payload = _metricool_result_payload(client.call_tool(metrics_tool.name, args))
                choices = _metricool_metric_choices(payload)
                st.session_state[metric_cache_key] = choices
                if choices:
                    st.success(f"Metricool вернул показателей: {len(choices)}.")
                else:
                    st.warning("Metricool не вернул список показателей для этой площадки.")
                    st.json(payload) if isinstance(payload, (dict, list)) else st.write(payload)
            except (MetricoolMCPError, ValueError, TypeError) as exc:
                st.error(f"Не удалось получить список показателей: {exc}")
        metric_choices = st.session_state.get(metric_cache_key) or {}
        if metric_choices:
            selected_labels = st.multiselect(
                "2. Выберите показатели", options=list(metric_choices),
                key=f"publishing_metricool_selected_metrics_{brand_id}_{selected_network}",
            )
            if st.button("3. Получить аналитику", key="publishing_metricool_get_analytics", type="primary", disabled=not selected_labels):
                try:
                    selected_metrics = list(dict.fromkeys(metric_choices[label] for label in selected_labels))
                    args = _metricool_readonly_arguments(
                        analytics_tool, brand=brand, network=selected_network,
                        start_date=start_date, end_date=end_date,
                        metrics=selected_metrics, timezone_name=timezone_name,
                    )
                    payload = _metricool_result_payload(client.call_tool(analytics_tool.name, args))
                    st.session_state[result_cache_key] = {
                        "brand": selected_brand_label, "network": selected_network,
                        "start": start_date.isoformat(), "end": end_date.isoformat(), "payload": payload,
                    }
                except (MetricoolMCPError, ValueError, TypeError) as exc:
                    st.error(f"Не удалось получить аналитику Metricool: {exc}")
        result_record = st.session_state.get(result_cache_key)
        if isinstance(result_record, dict):
            st.markdown("#### Результат аналитики")
            st.caption(f"{result_record.get('brand')} · {result_record.get('network')} · {result_record.get('start')} — {result_record.get('end')}")
            payload = result_record.get("payload")
            st.json(payload) if isinstance(payload, (dict, list)) else st.write(payload)
        if best_time_tool and selected_network in {"facebook", "instagram", "linkedin", "youtube", "tiktok", "twitter"}:
            st.markdown("#### ⏱ Лучшее время публикации")
            if st.button("Получить рекомендации по времени", key="publishing_metricool_best_time"):
                try:
                    args = _metricool_readonly_arguments(
                        best_time_tool, brand=brand, network=selected_network,
                        start_date=start_date, end_date=end_date, timezone_name=timezone_name,
                    )
                    payload = _metricool_result_payload(client.call_tool(best_time_tool.name, args))
                    st.json(payload) if isinstance(payload, (dict, list)) else st.write(payload)
                except (MetricoolMCPError, ValueError, TypeError) as exc:
                    st.error(f"Metricool не вернул рекомендации по времени: {exc}")
        elif best_time_tool:
            st.caption("Metricool не предоставляет рекомендации по времени для этой площадки.")

        if scheduled_posts_tool:
            st.markdown("#### 📅 Запланированные публикации в Metricool")
            if st.button("Проверить календарь Metricool за выбранный период", key="publishing_metricool_scheduled_posts"):
                try:
                    args = _metricool_readonly_arguments(
                        scheduled_posts_tool, brand=brand, network=selected_network,
                        start_date=start_date, end_date=end_date, timezone_name=timezone_name,
                    )
                    payload = _metricool_result_payload(client.call_tool(scheduled_posts_tool.name, args))
                    st.session_state["publishing_metricool_scheduled_posts_result"] = {
                        "brand": selected_brand_label,
                        "start": start_date.isoformat(),
                        "end": end_date.isoformat(),
                        "payload": payload,
                    }
                except (MetricoolMCPError, ValueError, TypeError) as exc:
                    st.error(f"Не удалось прочитать календарь Metricool: {exc}")
            scheduled_record = st.session_state.get("publishing_metricool_scheduled_posts_result")
            if isinstance(scheduled_record, dict):
                st.caption(
                    f"{scheduled_record.get('brand')} · "
                    f"{scheduled_record.get('start')} — {scheduled_record.get('end')}"
                )
                scheduled_payload = scheduled_record.get("payload")
                st.json(scheduled_payload) if isinstance(scheduled_payload, (dict, list)) else st.write(scheduled_payload)


def render_metricool_gbp_job_controls(
    db_path: str | Path,
    job: dict[str, Any],
    default_timezone: str,
    media_dir: str | Path,
    *,
    submit_now: bool = False,
) -> None:
    """Offer one-click Metricool scheduling for GBP text, image and gallery-only video jobs."""
    if str(job.get("platform") or "") != "google_business_profile":
        return

    job_id = str(job.get("job_id") or "")
    if not job_id:
        return
    record = get_gbp_schedule(str(db_path), job_id)
    if record:
        status = str(record.get("status") or "unknown")
        if status == "scheduled":
            st.success("Запланировано в Metricool · Google Business Profile.")
            if record.get("planner_url"):
                st.link_button("Открыть публикацию в Metricool", str(record["planner_url"]))
            elif record.get("metricool_post_id"):
                st.caption(f"ID публикации Metricool: {record['metricool_post_id']}")
            return
        if status == "submitting":
            st.warning(
                "Metricool начал обработку этого задания, но подтверждение ещё не сохранено. "
                "Повторная отправка заблокирована во избежание дубля. Проверьте календарь Metricool."
            )
            return
        if status == "failed":
            st.error(
                "Metricool вернул явный отказ для Google Business Profile. "
                "Эта задача не считается опубликованной; повторная отправка той же задачи заблокирована."
            )
            if record.get("safe_error_message"):
                st.caption(str(record["safe_error_message"]))
            st.caption("Исправьте причину отказа и создайте новую задачу. История отказа сохранена.")
            return
        st.warning(
            "Результат обращения к Metricool не подтверждён. Повторная отправка заблокирована, "
            "пока вы не проверите календарь Metricool вручную."
        )
        if record.get("safe_error_message"):
            st.caption(str(record["safe_error_message"]))
        return

    if str(job.get("status") or "") != "planned":
        st.caption("Для отправки в Google Business сначала сохраните задание как запланированное.")
        return

    media_record = None
    if job.get("media_key"):
        media_record = next(
            (
                item for item in list_media(db_path)
                if str(item.get("media_key")) == str(job.get("media_key"))
            ),
            None,
        )
        if not media_record:
            st.error("Вложение задания не найдено в приватной медиатеке Publishing.")
            return
        media_mime = str(media_record.get("mime_type") or "").lower()
        media_size = int(media_record.get("size_bytes") or 0)
        media_is_video = media_mime in {"video/mp4", "video/quicktime", "image/gif"}
        if media_is_video:
            if media_size <= 0 or media_size > 75 * 1024 * 1024:
                st.warning("Размер видео для Google Business Profile не должен превышать 75 МБ.")
                return
        else:
            if media_mime not in {"image/jpeg", "image/png"}:
                st.warning("Для Google Business Profile подходят JPG, PNG, MP4, MOV или GIF.")
                return
            if not 10 * 1024 <= media_size <= 5 * 1024 * 1024:
                st.warning("Размер фото для Google Business Profile должен быть от 10 КБ до 5 МБ.")
                return

    # For gallery uploads the job title is internal metadata, not GBP post text.
    # Only use the title as a text fallback when no media is being sent.
    post_text = prepare_gbp_text(_clean_text(job.get("caption")))
    if not media_record:
        post_text = post_text or _clean_text(job.get("title"))
    if not post_text and not media_record:
        st.caption("Для Google Business нужен текст или медиафайл.")
        return
    is_video_media = bool(media_record and media_mime in {"video/mp4", "video/quicktime", "image/gif"})
    if is_video_media and not post_text:
        st.error("Для публикации видео в Google Business Profile через Metricool добавьте текст поста.")
        return
    try:
        validate_gbp_text(post_text)
    except ValueError as exc:
        st.error(str(exc))
        return
    scheduled_at_utc = str(job.get("scheduled_at_utc") or "")
    if not scheduled_at_utc:
        st.caption("У задания не указаны дата и время публикации.")
        return
    try:
        scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
        if scheduled_moment.tzinfo is None:
            raise ValueError("Время задания не содержит часовой пояс.")
        if scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
            st.error("Время публикации для Google Business уже прошло. Создайте новое задание на будущее.")
            return
    except ValueError as exc:
        st.error(f"Некорректная дата и время для Metricool: {exc}")
        return

    try:
        tokens = st.session_state.get("publishing_metricool_oauth_tokens") or load_tokens()
    except MetricoolOAuthError as exc:
        st.caption(f"Metricool: {exc}")
        return
    direct_secret_client = MetricoolMCPClient()
    using_secret_token = not tokens and direct_secret_client.configured
    if not tokens and not using_secret_token:
        st.caption(
            "Для отправки из Publisher требуется авторизация Metricool. "
            "Подключение бренда Google Business в самом Metricool уже сохранено."
        )
        return
    if get_database_provider() != "neon_postgresql":
        st.warning(
            "Отправка GBP из размещённого Publisher пока заблокирована: "
            "для защиты от повторов требуется постоянная база Neon PostgreSQL. "
            "Существующие черновики и остальные функции не затрагиваются."
        )
        return
    if tokens and not is_persistent_token_storage_configured():
        st.warning(
            "OAuth Metricool доступен в текущей сессии, но постоянное зашифрованное "
            "хранение не подтверждено. Добавьте METRICOOL_TOKEN_ENCRYPTION_KEY в Secrets; "
            "до этого создание публикаций заблокировано."
        )
        return

    st.caption(
        "Проверьте предпросмотр. Нажатие кнопки создаст запланированную публикацию "
        "в календаре Metricool; это не мгновенная публикация."
    )
    with st.expander("Предпросмотр Google Business Profile", expanded=True):
        if post_text:
            st.text(post_text)
        if media_record:
            media_kind = "video" if media_mime in {"video/mp4", "video/quicktime", "image/gif"} else "image"
            st.caption(
                f"{'Видео' if media_kind == 'video' else 'Изображение'}: "
                f"{media_record.get('original_name') or 'медиа'} · {media_mime} · "
                f"{media_size / (1024 * 1024):.2f} МБ"
            )
            try:
                with materialize_media(media_dir, media_record) as preview_path:
                    if media_kind == "video":
                        st.video(str(preview_path))
                    elif media_mime in {"image/jpeg", "image/png"}:
                        st.image(str(preview_path), use_container_width=True)
            except (OSError, StorageAdapterError):
                st.caption("Предпросмотр файла сейчас недоступен.")
            st.caption(
                "Publisher подготовит краткоживущую HTTPS-ссылку через "
                "Яндекс Бридж. Файл и папка не публикуются, ссылка не сохраняется."
            )
            if media_kind == "video":
                st.caption("Видео будет прикреплено к обычной публикации Google Business Profile вместе с текстом.")
            elif post_text:
                st.caption("Тип GBP: публикация с фото и текстом.")
            else:
                st.caption("Тип GBP: фото в галерее профиля без текста.")
        else:
            st.caption("Бренд Metricool: Армавиртелеремонт · текстовая публикация без вложений.")
        st.caption(
            f"Время UTC: {scheduled_at_utc} · часовой пояс: "
            f"{job.get('timezone_name') or default_timezone}"
        )
    if submit_now or st.button(
        "📅 Запланировать в Metricool",
        key=f"metricool_gbp_confirm_button_{job_id}",
        type="primary",
    ):
        reserved = False
        try:
            # Recheck at the moment of the external call; a confirmation screen
            # may have remained open until the scheduled time passed.
            scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
            if scheduled_moment.tzinfo is None or scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                raise ValueError("Время публикации уже прошло. Создайте новое задание на будущее.")
            client = _metricool_client_for_publishing()
            brands = _metricool_brands_for_publishing(client)
            brand = find_gbp_brand(brands)
            timezone_name = str(job.get("timezone_name") or default_timezone)
            validate_gbp_brand_timezone(brand, timezone_name)
            tools = client.list_tools()
            schedule_tool = find_scheduling_tool(tools)
            media_urls: list[str] = []
            media_sha256 = ""
            if media_record:
                with materialize_media(media_dir, media_record) as media_path:
                    image_bytes = media_path.read_bytes()
                media_mime = str(media_record.get("mime_type") or "").lower()
                media_kind = "video" if media_mime in {"video/mp4", "video/quicktime", "image/gif"} else "image"
                if media_kind == "video":
                    validate_gbp_video_bytes(image_bytes, media_mime)
                else:
                    validate_gbp_image_bytes(image_bytes, media_mime)
                # The signed URL is used only in the Metricool call; it is never stored or shown.
                media_urls = [get_metricool_media_url(media_dir, media_record)]
                media_sha256 = str(media_record.get("sha256") or "")
            arguments = build_gbp_schedule_arguments(
                schedule_tool,
                brand,
                scheduled_at_utc=scheduled_at_utc,
                timezone_name=timezone_name,
                text=post_text,
                title=_clean_text(job.get("title")) or post_text,
                media_urls=media_urls,
                media_kind=media_kind if media_record else "image",
            )
            fingerprint = request_fingerprint(
                job_id,
                brand_identifier(brand),
                scheduled_at_utc,
                post_text,
                media_sha256,
            )
            # Preflight (brand/tool lookup, media validation and signed URL creation)
            # can take time. Recheck after it and immediately before reserving/submitting.
            scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
            if scheduled_moment.tzinfo is None or scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                raise ValueError("Время публикации прошло во время подготовки запроса. Создайте новое задание на будущее.")
            reserved, existing = reserve_gbp_schedule(
                str(db_path), job_id, fingerprint, scheduled_at_utc
            )
            if not reserved:
                st.warning(
                    "Для этого задания уже существует запись отправки. "
                    "Новая публикация не создавалась."
                )
                if existing and existing.get("planner_url"):
                    st.link_button("Открыть запись Metricool", str(existing["planner_url"]))
            else:
                result = client.schedule_post(schedule_tool.name, arguments)
                details = parse_schedule_result(result)
                complete_gbp_schedule(
                    str(db_path),
                    job_id,
                    metricool_post_id=details.get("post_id", ""),
                    planner_url=details.get("planner_url", ""),
                )
                st.success(
                    "Публикация создана в календаре Metricool для Google Business Profile. "
                    "Она будет опубликована по установленному расписанию."
                )
                if details.get("planner_url"):
                    st.link_button(
                        "Открыть запланированную публикацию в Metricool",
                        details["planner_url"],
                    )
                elif details.get("post_id"):
                    st.caption(f"ID публикации Metricool: {details['post_id']}")
        except MetricoolProviderRejected as exc:
            if reserved:
                try:
                    mark_gbp_schedule_failed(str(db_path), job_id, str(exc))
                except Exception:
                    pass
            st.error(
                f"Metricool подтвердил отказ для Google Business Profile: {exc}. "
                "Публикация не считается созданной; исправьте данные и создайте новую задачу."
            )
        except (MetricoolMCPError, MetricoolOAuthError, ValueError, OSError, RuntimeError) as exc:
            if reserved:
                try:
                    mark_gbp_schedule_unknown(
                        str(db_path),
                        job_id,
                        "Metricool не подтвердил результат. Проверьте календарь Metricool перед повтором.",
                    )
                except Exception:
                    pass
            st.error(
                f"Не удалось подтвердить создание публикации в Metricool: {exc}. "
                "Перед повторными действиями проверьте календарь Metricool."
            )


def render_metricool_instagram_job_controls(
    db_path: str | Path,
    job: dict[str, Any],
    default_timezone: str,
    media_dir: str | Path,
    *,
    submit_now: bool = False,
) -> None:
    """Offer duplicate-safe, Instagram-only scheduling through the existing Metricool OAuth."""
    if str(job.get("platform") or "") != "instagram":
        return

    job_id = str(job.get("job_id") or "")
    if not job_id:
        return
    record = get_instagram_schedule(str(db_path), job_id)
    if record:
        status = str(record.get("status") or "unknown")
        if status == "scheduled":
            st.success("Запланировано в Metricool · Instagram.")
            if record.get("planner_url"):
                st.link_button("Открыть публикацию в Metricool", str(record["planner_url"]))
            elif record.get("metricool_post_id"):
                st.caption(f"ID публикации Metricool: {record['metricool_post_id']}")
            return
        if status == "submitting":
            st.warning(
                "Metricool начал обработку этого задания, но подтверждение ещё не сохранено. "
                "Повторная отправка заблокирована во избежание дубля. Проверьте календарь Metricool."
            )
            return
        if status == "failed":
            st.error(
                "Metricool явно отклонил публикацию Instagram. Повторная отправка этого задания "
                "заблокирована; исправьте данные и создайте новое задание."
            )
            if record.get("safe_error_message"):
                st.caption(str(record["safe_error_message"]))
            return
        st.warning(
            "Результат обращения к Metricool не подтверждён. Повторная отправка заблокирована, "
            "пока вы не проверите календарь Metricool."
        )
        if record.get("safe_error_message"):
            st.caption(str(record["safe_error_message"]))
        return

    if str(job.get("status") or "") != "planned":
        st.caption("Для отправки в Instagram сначала сохраните задание как запланированное.")
        return

    all_media = list_media(db_path)
    media_by_key = {
        str(item.get("media_key")): item
        for item in all_media if item.get("media_key")
    }
    primary = media_by_key.get(str(job.get("media_key") or ""))
    if not primary:
        st.warning("Для публикации Instagram добавьте изображение или видео.")
        return

    primary_mime = str(primary.get("mime_type") or "").lower()
    if primary_mime.startswith("image/"):
        image_records = [
            item for item in all_media
            if str(item.get("mime_type") or "").lower()
            in {"image/jpeg", "image/png", "image/webp"}
            and 0 < int(item.get("size_bytes") or 0) <= 100 * 1024 * 1024
        ]
        options = [str(item["media_key"]) for item in image_records]
        saved_group_keys = _job_carousel_media_keys(job)
        default_keys = [
            key for key in (saved_group_keys or [str(primary["media_key"])])
            if key in media_by_key and key in options
        ][:10]
        if not default_keys:
            default_keys = (
                [str(primary["media_key"])]
                if str(primary["media_key"]) in options
                else options[:1]
            )
        if not default_keys:
            st.warning("Для Instagram выберите JPG, PNG или WEBP.")
            return
        labels = {
            str(item["media_key"]): (
                f"{item.get('original_name') or 'Изображение'} · "
                f"{int(item.get('size_bytes') or 0) / (1024 * 1024):.1f} МБ"
            )
            for item in image_records
        }
        selected_keys = st.multiselect(
            "Фотографии для публикации Instagram (порядок можно менять)",
            options=options,
            default=default_keys,
            format_func=lambda key: labels.get(key, key),
            max_selections=10,
            key=f"metricool_instagram_media_{job_id}",
            help="До 10 JPG, PNG или WEBP. Порядок выбранных файлов соответствует порядку слайдов карусели.",
        )
        if not selected_keys:
            st.warning("Выберите хотя бы одно изображение для публикации Instagram.")
            return
        selected_media = [media_by_key[key] for key in selected_keys if key in media_by_key]
    else:
        selected_media = [primary]

    media_mimes = [str(item.get("mime_type") or "").lower() for item in selected_media]
    media_sizes = [int(item.get("size_bytes") or 0) for item in selected_media]
    if any(size <= 0 or size > 100 * 1024 * 1024 for size in media_sizes):
        st.warning("Каждый файл Instagram должен быть ненулевого размера и не превышать 100 МБ.")
        return
    if len(selected_media) > 1 and any(not mime.startswith("image/") for mime in media_mimes):
        st.warning("Карусель Instagram в Publisher сейчас поддерживает несколько изображений. Видео публикуется отдельно как Reel.")
        return
    if any(mime not in {"image/jpeg", "image/png", "image/webp", "video/mp4", "video/quicktime"} for mime in media_mimes):
        st.warning("Для Instagram поддерживаются JPG, PNG, WEBP, MP4 и MOV.")
        return

    post_text = _clean_text(job.get("caption")) or _clean_text(job.get("title"))
    scheduled_at_utc = str(job.get("scheduled_at_utc") or "")
    if not scheduled_at_utc:
        st.caption("У задания не указаны дата и время публикации.")
        return
    try:
        scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
        if scheduled_moment.tzinfo is None:
            raise ValueError("Время публикации не содержит часовой пояс.")
        if scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
            st.error("Время публикации Instagram уже прошло. Создайте новое задание на будущее.")
            return
    except ValueError as exc:
        st.error(f"Некорректная дата и время для Metricool: {exc}")
        return

    try:
        tokens = st.session_state.get("publishing_metricool_oauth_tokens") or load_tokens()
    except MetricoolOAuthError as exc:
        st.caption(f"Metricool: {exc}")
        return
    direct_secret_client = MetricoolMCPClient()
    using_secret_token = not tokens and direct_secret_client.configured
    if not tokens and not using_secret_token:
        st.caption("Для отправки Instagram из Publisher требуется авторизация Metricool.")
        return
    if get_database_provider() != "neon_postgresql":
        st.warning(
            "Планирование Instagram заблокировано: для защиты от повторов требуется "
            "постоянная база Neon PostgreSQL. Черновики и остальные функции не затрагиваются."
        )
        return
    if tokens and not is_persistent_token_storage_configured():
        st.warning(
            "OAuth Metricool доступен в текущей сессии, но постоянное зашифрованное хранение "
            "не подтверждено. Добавьте METRICOOL_TOKEN_ENCRYPTION_KEY в Streamlit Secrets."
        )
        return

    st.caption(
        "Будет создана одна публикация Instagram. Несколько выбранных изображений "
        "пойдут в одну карусель; одиночное видео публикуется как Reel."
    )
    with st.expander("Предпросмотр Instagram", expanded=True):
        st.text(post_text or "Без подписи")
        st.caption(
            f"{'Карусель' if len(selected_media) > 1 else 'Видео (Reel)' if media_mimes[0].startswith('video/') else 'Изображение'} · "
            f"{len(selected_media)} файл(ов)"
        )
        for media_record in selected_media:
            media_mime = str(media_record.get("mime_type") or "").lower()
            try:
                with materialize_media(media_dir, media_record) as preview_path:
                    if media_mime.startswith("video/"):
                        st.video(str(preview_path))
                    else:
                        st.image(
                            str(preview_path),
                            caption=str(media_record.get("original_name") or "Фото"),
                            use_container_width=True,
                        )
            except (OSError, StorageAdapterError):
                st.caption(
                    f"Предпросмотр недоступен: {media_record.get('original_name') or 'медиа'}"
                )
        st.caption(
            f"Время UTC: {scheduled_at_utc} · часовой пояс задания: "
            f"{job.get('timezone_name') or default_timezone}"
        )

    if submit_now or st.button(
        "📅 Запланировать Instagram через Metricool",
        key=f"metricool_instagram_confirm_button_{job_id}",
        type="primary",
    ):
        reserved = False
        try:
            scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
            if scheduled_moment.tzinfo is None or scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                raise ValueError("Время публикации уже прошло. Создайте новое задание на будущее.")
            client = _metricool_client_for_publishing()
            brands = _metricool_brands_for_publishing(client)
            brand = find_instagram_brand(brands)
            timezone_name = str(job.get("timezone_name") or default_timezone)
            validate_instagram_brand_timezone(brand, timezone_name)
            schedule_tool = find_scheduling_tool(client.list_tools())
            media_bytes: list[tuple[bytes, str]] = []
            media_urls: list[str] = []
            for item in selected_media:
                with materialize_media(media_dir, item) as media_path:
                    media_bytes.append((
                        media_path.read_bytes(),
                        str(item.get("mime_type") or "").lower(),
                    ))
                media_urls.append(get_metricool_media_url(media_dir, item))
            media_kind = validate_instagram_media_set(media_bytes)
            arguments = build_instagram_schedule_arguments(
                schedule_tool,
                brand,
                scheduled_at_utc=scheduled_at_utc,
                timezone_name=timezone_name,
                text=post_text,
                media_url=media_urls,
                media_kind=media_kind,
            )
            fingerprint = request_fingerprint(
                job_id,
                brand_identifier(brand),
                scheduled_at_utc,
                post_text,
                "|".join(str(item.get("sha256") or "") for item in selected_media),
            )
            scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
            if scheduled_moment.tzinfo is None or scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                raise ValueError("Время публикации прошло во время подготовки запроса. Создайте новое задание.")
            reserved, existing = reserve_instagram_schedule(
                str(db_path), job_id, fingerprint, scheduled_at_utc
            )
            if not reserved:
                st.warning("Для этого задания уже существует запись отправки. Новая публикация не создавалась.")
                if existing and existing.get("planner_url"):
                    st.link_button("Открыть запись Metricool", str(existing["planner_url"]))
            else:
                result = client.schedule_post(schedule_tool.name, arguments)
                details = parse_schedule_result(result)
                complete_instagram_schedule(
                    str(db_path),
                    job_id,
                    metricool_post_id=details.get("post_id", ""),
                    planner_url=details.get("planner_url", ""),
                )
                st.success(
                    "Публикация создана в календаре Metricool только для Instagram. "
                    "Facebook получит её через настроенный кросспостинг Meta."
                )
                if details.get("planner_url"):
                    st.link_button("Открыть запланированную публикацию в Metricool", details["planner_url"])
                elif details.get("post_id"):
                    st.caption(f"ID публикации Metricool: {details['post_id']}")
        except MetricoolProviderRejected as exc:
            if reserved:
                try:
                    mark_instagram_schedule_failed(str(db_path), job_id, str(exc))
                except Exception:
                    pass
            rejection_detail = str(exc).replace(
                "Metricool отклонил публикацию Google Business Profile: ", ""
            )
            st.error(
                f"Metricool отклонил публикацию Instagram: {rejection_detail}. "
                "Публикация не считается созданной; проверьте данные и создайте новое задание."
            )
        except (MetricoolMCPError, MetricoolOAuthError, ValueError, OSError, RuntimeError) as exc:
            if reserved:
                try:
                    mark_instagram_schedule_unknown(
                        str(db_path),
                        job_id,
                        "Metricool не подтвердил результат. Проверьте календарь Metricool перед повтором.",
                    )
                except Exception:
                    pass
            st.error(
                f"Не удалось подтвердить создание публикации Instagram в Metricool: {exc}. "
                "Перед повторными действиями проверьте календарь Metricool."
            )



def render_metricool_tiktok_job_controls(
    db_path: str | Path,
    job: dict[str, Any],
    default_timezone: str,
    media_dir: str | Path,
) -> None:
    """Offer duplicate-safe TikTok video or photo-carousel scheduling through Metricool."""
    if str(job.get("platform") or "") != "tiktok":
        return

    job_id = str(job.get("job_id") or "")
    if not job_id:
        return
    record = get_tiktok_schedule(str(db_path), job_id)
    if record:
        status = str(record.get("status") or "unknown")
        if status == "scheduled":
            st.success("Запланировано в Metricool · TikTok.")
            if record.get("planner_url"):
                st.link_button("Открыть публикацию в Metricool", str(record["planner_url"]))
            elif record.get("metricool_post_id"):
                st.caption(f"ID публикации Metricool: {record['metricool_post_id']}")
            return
        if status == "submitting":
            st.warning("Metricool начал обработку задания, но подтверждение ещё не сохранено. Повтор заблокирован во избежание дубля. Проверьте календарь Metricool.")
            return
        if status == "failed":
            st.error("Metricool явно отклонил публикацию TikTok. Исправьте данные и создайте новое задание.")
            if record.get("safe_error_message"):
                st.caption(str(record["safe_error_message"]))
            return
        st.warning("Результат обращения к Metricool не подтверждён. Повтор заблокирован, пока вы не проверите календарь.")
        if record.get("safe_error_message"):
            st.caption(str(record["safe_error_message"]))
        return

    if str(job.get("status") or "") != "planned":
        st.caption("Для отправки в TikTok сначала сохраните задание как запланированное.")
        return

    all_media = list_media(db_path)
    media_by_key = {str(item.get("media_key")): item for item in all_media if item.get("media_key")}
    primary = media_by_key.get(str(job.get("media_key") or ""))
    if not primary:
        st.warning("Для публикации TikTok добавьте видео или изображение в медиатеку.")
        return

    primary_mime = str(primary.get("mime_type") or "").lower()
    if primary_mime.startswith("video/"):
        selected_media = [primary]
        st.caption("Формат TikTok: одно видео.")
    elif primary_mime.startswith("image/"):
        image_records = [
            item for item in all_media
            if str(item.get("mime_type") or "").lower() in {"image/jpeg", "image/webp"}
            and int(item.get("size_bytes") or 0) <= 20 * 1024 * 1024
        ]
        options = [str(item["media_key"]) for item in image_records]
        if not options:
            st.warning("Для фотокарусели TikTok нужны JPG или WEBP до 20 МБ. Добавьте совместимые изображения.")
            return
        saved_group_keys = _job_carousel_media_keys(job)
        default_keys = [
            key for key in (saved_group_keys or [str(primary["media_key"])])
            if key in options
        ][:35]
        if not default_keys:
            default_keys = [str(primary["media_key"])] if str(primary["media_key"]) in options else [options[0]]
        labels = {
            str(item["media_key"]): (
                f"{item.get('original_name') or 'Изображение'} · "
                f"{int(item.get('size_bytes') or 0) / (1024 * 1024):.1f} МБ"
            )
            for item in image_records
        }
        selected_keys = st.multiselect(
            "Фотографии для карусели TikTok (порядок можно менять)",
            options=options,
            default=default_keys,
            format_func=lambda key: labels.get(key, key),
            max_selections=35,
            key=f"metricool_tiktok_media_{job_id}",
            help="JPG или WEBP, до 20 МБ каждое изображение; максимум 35 фото. PNG и смешивание с видео не поддерживаются.",
        )
        if not selected_keys:
            st.warning("Выберите хотя бы одно изображение для публикации TikTok.")
            return
        selected_media = [media_by_key[key] for key in selected_keys if key in media_by_key]
        st.caption(f"Выбрано изображений: {len(selected_media)} из 35.")
    else:
        st.warning("TikTok поддерживает JPG/WEBP или одно видео MP4/MOV. Выберите совместимое вложение.")
        return

    post_text = _clean_text(job.get("caption")) or _clean_text(job.get("title"))
    if len(post_text) > 2000:
        st.warning("Подпись TikTok превышает лимит 2000 символов. Сократите текст перед планированием.")
        return
    scheduled_at_utc = str(job.get("scheduled_at_utc") or "")
    if not scheduled_at_utc:
        st.caption("У задания не указаны дата и время публикации.")
        return
    try:
        scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
        if scheduled_moment.tzinfo is None:
            raise ValueError("Время публикации не содержит часовой пояс.")
        if scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
            st.error("Время публикации TikTok уже прошло. Создайте новое задание на будущее.")
            return
    except ValueError as exc:
        st.error(f"Некорректная дата и время для Metricool: {exc}")
        return

    try:
        tokens = st.session_state.get("publishing_metricool_oauth_tokens") or load_tokens()
    except MetricoolOAuthError as exc:
        st.caption(f"Metricool: {exc}")
        return
    direct_secret_client = MetricoolMCPClient()
    using_secret_token = not tokens and direct_secret_client.configured
    if not tokens and not using_secret_token:
        st.caption("Для отправки TikTok из Publisher требуется авторизация Metricool.")
        return
    if get_database_provider() != "neon_postgresql":
        st.warning("Планирование TikTok заблокировано: для защиты от повторов требуется постоянная база Neon PostgreSQL.")
        return
    if tokens and not is_persistent_token_storage_configured():
        st.warning("Для безопасного хранения OAuth Metricool требуется METRICOOL_TOKEN_ENCRYPTION_KEY в Streamlit Secrets.")
        return

    media_kind = "image" if str(selected_media[0].get("mime_type") or "").lower().startswith("image/") else "video"
    with st.expander("Предпросмотр TikTok", expanded=True):
        st.text(post_text or "Без подписи")
        st.caption(
            f"{'Фотокарусель' if media_kind == 'image' else 'Видео'} · "
            f"{len(selected_media)} файл(ов) · "
            f"время UTC: {scheduled_at_utc} · часовой пояс: "
            f"{job.get('timezone_name') or default_timezone}"
        )
        for media_record in selected_media:
            try:
                with materialize_media(media_dir, media_record) as preview_path:
                    if media_kind == "video":
                        st.video(str(preview_path))
                    else:
                        st.image(str(preview_path), caption=str(media_record.get("original_name") or "Фото"), use_container_width=True)
            except (OSError, StorageAdapterError):
                st.caption(f"Предпросмотр недоступен: {media_record.get('original_name') or 'медиа'}")

    st.caption("Автопубликация Metricool включена. Если TikTok потребует эффекты или музыку вне доступной библиотеки, переключите публикацию на ручное завершение в календаре Metricool.")
    if st.button(
        "📅 Запланировать TikTok через Metricool",
        key=f"metricool_tiktok_confirm_button_{job_id}",
        type="primary",
    ):
        reserved = False
        try:
            scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
            if scheduled_moment.tzinfo is None or scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                raise ValueError("Время публикации уже прошло. Создайте новое задание на будущее.")
            client = _metricool_client_for_publishing()
            brands = _metricool_brands_for_publishing(client)
            brand = find_tiktok_brand(brands)
            timezone_name = str(job.get("timezone_name") or default_timezone)
            validate_tiktok_brand_timezone(brand, timezone_name)
            schedule_tool = find_scheduling_tool(client.list_tools())
            media_bytes: list[tuple[bytes, str]] = []
            media_urls: list[str] = []
            for item in selected_media:
                with materialize_media(media_dir, item) as media_path:
                    media_bytes.append((media_path.read_bytes(), str(item.get("mime_type") or "").lower()))
                media_urls.append(get_metricool_media_url(media_dir, item))
            checked_kind = validate_tiktok_media_set(media_bytes)
            arguments = build_tiktok_schedule_arguments(
                schedule_tool, brand,
                scheduled_at_utc=scheduled_at_utc,
                timezone_name=timezone_name,
                text=post_text,
                media_urls=media_urls,
                media_kind=checked_kind,
                auto_publish=True,
            )
            fingerprint = tiktok_request_fingerprint(
                job_id, brand_identifier(brand), scheduled_at_utc, post_text,
                [str(item.get("sha256") or "") for item in selected_media], checked_kind,
            )
            reserved, existing = reserve_tiktok_schedule(str(db_path), job_id, fingerprint, scheduled_at_utc)
            if not reserved:
                st.warning("Для этого задания уже существует запись отправки. Новая публикация не создавалась.")
                if existing and existing.get("planner_url"):
                    st.link_button("Открыть запись Metricool", str(existing["planner_url"]))
            else:
                result = client.schedule_post(schedule_tool.name, arguments)
                details = parse_schedule_result(result)
                complete_tiktok_schedule(
                    str(db_path), job_id,
                    metricool_post_id=details.get("post_id", ""),
                    planner_url=details.get("planner_url", ""),
                )
                st.success("Публикация TikTok создана в календаре Metricool.")
                if details.get("planner_url"):
                    st.link_button("Открыть запланированную публикацию в Metricool", details["planner_url"])
                elif details.get("post_id"):
                    st.caption(f"ID публикации Metricool: {details['post_id']}")
        except MetricoolProviderRejected as exc:
            if reserved:
                try:
                    mark_tiktok_schedule_failed(str(db_path), job_id, str(exc))
                except Exception:
                    pass
            st.error(f"Metricool отклонил публикацию TikTok: {exc}. Создайте новое задание после исправления данных.")
        except (MetricoolMCPError, MetricoolOAuthError, ValueError, OSError, RuntimeError) as exc:
            if reserved:
                try:
                    mark_tiktok_schedule_unknown(str(db_path), job_id, "Metricool не подтвердил результат. Проверьте календарь перед повтором.")
                except Exception:
                    pass
            st.error(f"Не удалось подтвердить создание публикации TikTok в Metricool: {exc}. Проверьте календарь перед повторными действиями.")



def render_metricool_youtube_job_controls(
    db_path: str | Path,
    job: dict[str, Any],
    default_timezone: str,
    media_dir: str | Path,
) -> None:
    """Offer duplicate-safe YouTube video/Shorts scheduling through Metricool."""
    if str(job.get("platform") or "") != "youtube":
        return
    job_id = str(job.get("job_id") or "")
    if not job_id:
        return

    record = get_youtube_schedule(str(db_path), job_id)
    if record:
        status = str(record.get("status") or "unknown")
        if status == "scheduled":
            st.success("Запланировано в Metricool · YouTube.")
            if record.get("planner_url"):
                st.link_button("Открыть публикацию в Metricool", str(record["planner_url"]))
            elif record.get("metricool_post_id"):
                st.caption(f"ID публикации Metricool: {record['metricool_post_id']}")
            return
        if status == "submitting":
            st.warning("Metricool начал обработку задания, но подтверждение ещё не сохранено. Повтор заблокирован во избежание дубля. Проверьте календарь Metricool.")
            return
        if status == "failed":
            st.error("Metricool явно отклонил публикацию YouTube. Исправьте данные и создайте новое задание.")
            if record.get("safe_error_message"):
                st.caption(str(record["safe_error_message"]))
            return
        st.warning("Результат обращения к Metricool не подтверждён. Повтор заблокирован, пока вы не проверите календарь.")
        if record.get("safe_error_message"):
            st.caption(str(record["safe_error_message"]))
        return

    if str(job.get("status") or "") != "planned":
        st.caption("Для отправки на YouTube сначала сохраните задание как запланированное.")
        return

    all_media = list_media(db_path)
    media_record = next(
        (item for item in all_media if str(item.get("media_key")) == str(job.get("media_key") or "")),
        None,
    )
    if not media_record:
        st.warning("Для публикации YouTube добавьте видео в медиатеку и прикрепите его к заданию.")
        return
    mime_type = str(media_record.get("mime_type") or "").lower()
    if mime_type not in {"video/mp4", "video/quicktime"}:
        st.warning("YouTube принимает видео. Для этого задания выберите файл MP4 или MOV.")
        return

    title_default = _clean_text(job.get("title"))
    video_title = st.text_input(
        "Заголовок YouTube",
        value=title_default,
        max_chars=100,
        key=f"metricool_youtube_title_{job_id}",
        help="Заголовок ролика на YouTube.",
    ).strip()
    video_type_label = st.selectbox(
        "Формат YouTube",
        options=["Обычное видео", "Shorts"],
        key=f"metricool_youtube_type_{job_id}",
    )
    video_type = "short" if video_type_label == "Shorts" else "video"
    privacy_label = st.selectbox(
        "Доступ к видео",
        options=["По ссылке (тестовый режим)", "Приватное", "Открытое"],
        index=0,
        key=f"metricool_youtube_privacy_{job_id}",
    )
    privacy = {
        "По ссылке (тестовый режим)": "unlisted",
        "Приватное": "private",
        "Открытое": "public",
    }[privacy_label]
    kids_label = st.selectbox(
        "Видео предназначено для детей?",
        options=["— обязательно выберите —", "Нет", "Да"],
        key=f"metricool_youtube_kids_{job_id}",
    )
    ai_generated = st.checkbox(
        "Видео содержит реалистичный изменённый или синтетический контент, созданный ИИ",
        value=False,
        key=f"metricool_youtube_ai_{job_id}",
        help="Включайте отметку, когда для этого ролика требуется раскрытие реалистичного изменённого или синтетического контента.",
    )
    description = st.text_area(
        "Описание YouTube",
        value=_clean_text(job.get("caption")),
        key=f"metricool_youtube_description_{job_id}",
        height=120,
        help="Описание ролика, которое будет передано YouTube.",
    ).strip()
    st.caption("Публикация создаётся в календаре Metricool с выбранной датой.")
    scheduled_at_utc = str(job.get("scheduled_at_utc") or "")
    if not scheduled_at_utc:
        st.caption("У задания не указаны дата и время публикации.")
        return
    try:
        scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
        if scheduled_moment.tzinfo is None:
            raise ValueError("Время публикации не содержит часовой пояс.")
        if scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
            st.error("Время публикации YouTube уже прошло. Создайте новое задание на будущее.")
            return
    except ValueError as exc:
        st.error(f"Некорректная дата и время для Metricool: {exc}")
        return

    try:
        tokens = st.session_state.get("publishing_metricool_oauth_tokens") or load_tokens()
    except MetricoolOAuthError as exc:
        st.caption(f"Metricool: {exc}")
        return
    direct_secret_client = MetricoolMCPClient()
    using_secret_token = not tokens and direct_secret_client.configured
    if not tokens and not using_secret_token:
        st.caption("Для отправки YouTube из Publisher требуется авторизация Metricool.")
        return
    if get_database_provider() != "neon_postgresql":
        st.warning("Планирование YouTube заблокировано: для защиты от повторов требуется постоянная база Neon PostgreSQL.")
        return
    if tokens and not is_persistent_token_storage_configured():
        st.warning("Для безопасного хранения OAuth Metricool требуется METRICOOL_TOKEN_ENCRYPTION_KEY в Streamlit Secrets.")
        return

    with st.expander("Предпросмотр YouTube", expanded=True):
        st.markdown(f"**{video_title or 'Заголовок не заполнен'}**")
        st.caption(
            f"{video_type_label} · доступ: {privacy_label} · "
            f"{'для детей' if kids_label == 'Да' else 'не для детей' if kids_label == 'Нет' else 'аудитория не выбрана'}"
        )
        if description:
            st.write(description)
        try:
            with materialize_media(media_dir, media_record) as preview_path:
                st.video(str(preview_path))
        except (OSError, StorageAdapterError):
            st.caption("Предпросмотр видео недоступен.")

    if not video_title:
        st.warning("Укажите заголовок видео перед планированием.")
        return
    if not description:
        st.warning("Добавьте описание видео перед планированием.")
        return
    if kids_label == "— обязательно выберите —":
        st.warning("Укажите, предназначено ли видео для детей. Это обязательное поле YouTube.")
        return

    st.caption("Режим по умолчанию — «по ссылке»: видео не будет публично отображаться в поиске и рекомендациях YouTube.")
    if st.button(
        "📅 Запланировать YouTube через Metricool",
        key=f"metricool_youtube_confirm_button_{job_id}",
        type="primary",
    ):
        reserved = False
        try:
            scheduled_moment = datetime.fromisoformat(scheduled_at_utc.replace("Z", "+00:00"))
            if scheduled_moment.tzinfo is None or scheduled_moment.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                raise ValueError("Время публикации уже прошло. Создайте новое задание на будущее.")
            client = _metricool_client_for_publishing()
            brands = _metricool_brands_for_publishing(client)
            brand = find_youtube_brand(brands)
            timezone_name = str(job.get("timezone_name") or default_timezone)
            validate_youtube_brand_timezone(brand, timezone_name)
            schedule_tool = find_scheduling_tool(client.list_tools())
            with materialize_media(media_dir, media_record) as media_path:
                with media_path.open("rb") as media_file:
                    prefix = media_file.read(65536)
                file_size = media_path.stat().st_size
            validate_youtube_video(prefix, mime_type, file_size)
            media_url = get_metricool_media_url(media_dir, media_record)
            arguments = build_youtube_schedule_arguments(
                schedule_tool, brand,
                scheduled_at_utc=scheduled_at_utc,
                timezone_name=timezone_name,
                title=video_title,
                text=description,
                media_url=media_url,
                video_type=video_type,
                privacy=privacy,
                made_for_kids=(kids_label == "Да"),
                is_ai_generated_content=ai_generated,
            )
            fingerprint = youtube_request_fingerprint(
                job_id, brand_identifier(brand), scheduled_at_utc, video_title,
                description, str(media_record.get("sha256") or ""),
                video_type, privacy, kids_label == "Да", ai_generated,
            )
            reserved, existing = reserve_youtube_schedule(
                str(db_path), job_id, fingerprint, scheduled_at_utc,
            )
            if not reserved:
                st.warning("Для этого задания уже существует запись отправки. Новая публикация не создавалась.")
                if existing and existing.get("planner_url"):
                    st.link_button("Открыть запись Metricool", str(existing["planner_url"]))
            else:
                result = client.schedule_post(schedule_tool.name, arguments)
                details = parse_schedule_result(result)
                complete_youtube_schedule(
                    str(db_path), job_id,
                    metricool_post_id=details.get("post_id", ""),
                    planner_url=details.get("planner_url", ""),
                )
                st.success("Публикация YouTube создана в календаре Metricool. Само видео ещё не опубликовано.")
                if details.get("planner_url"):
                    st.link_button("Открыть запланированную публикацию в Metricool", details["planner_url"])
                elif details.get("post_id"):
                    st.caption(f"ID публикации Metricool: {details['post_id']}")
        except MetricoolProviderRejected as exc:
            if reserved:
                try:
                    mark_youtube_schedule_failed(str(db_path), job_id, str(exc))
                except Exception:
                    pass
            st.error(f"Metricool отклонил публикацию YouTube: {exc}. Исправьте данные и создайте новое задание.")
        except (MetricoolMCPError, MetricoolOAuthError, ValueError, OSError, RuntimeError) as exc:
            if reserved:
                try:
                    mark_youtube_schedule_unknown(
                        str(db_path), job_id,
                        "Metricool не подтвердил результат. Проверьте календарь перед повтором.",
                    )
                except Exception:
                    pass
            st.error(f"Не удалось подтвердить создание публикации YouTube в Metricool: {exc}. Перед повтором проверьте календарь.")

def _safe_database_error(exc: Exception) -> str:
    """Return useful database diagnostics without exposing credentials."""
    message = str(exc).strip()
    message = re.sub(
        r"(?i)postgres(?:ql)?://[^\s'\"<>]+",
        "postgresql://[данные подключения скрыты]",
        message,
    )
    message = re.sub(
        r"(?i)(password|passfile|user|dbname)=([^,\s]+)",
        r"\1=[скрыто]",
        message,
    )
    return f"{type(exc).__name__}: {message[:350]}" if message else type(exc).__name__


def render_publications_ui(app_dir: str | Path, main_db_file: str | Path, posts_df) -> None:
    root = Path(app_dir).resolve()
    db_path = Path(os.getenv("PUBLISHING_DB_PATH", root / "data" / "publishing.sqlite3"))
    media_dir = Path(os.getenv("PUBLISHING_MEDIA_DIR", root / "data" / "publishing_media"))
    default_zone = os.getenv("PUBLISHING_TIMEZONE", "Europe/Moscow")

    st.subheader("📣 Публикации и Рассылка")

    # Keep both diagnostics together and visible before schema/queue initialization.
    # The database check is read-only (SELECT 1) and never sends publications.
    database_connected = False
    with st.expander("Проверка подключений", expanded=False):
        st.markdown("**База данных публикаций**")
        try:
            database_status = test_database_connection(db_path)
            database_connected = True
            if database_status.get("provider") == "neon_postgresql":
                st.success("База публикаций доступна · Neon PostgreSQL · SELECT 1 подтверждён.")
            else:
                st.success("База публикаций доступна · локальная SQLite · SELECT 1 подтверждён.")
        except DatabaseConnectionError as exc:
            st.error("Не удалось проверить подключение к базе публикаций.")
            st.caption(f"Диагностика: {_safe_database_error(exc)}")

        if get_storage_provider() == "yandex_disk":
            st.divider()
            st.markdown("**Хранилище файлов · Яндекс Диск**")
            if st.button("Проверить подключение", key="publishing_storage_check"):
                try:
                    storage_status = check_connection(media_dir)
                    st.success(
                        f"Папка доступна · элементов: {storage_status.get('total', 0)} "
                        f"(файлов в выборке: {storage_status.get('files_count', 0)}, "
                        f"папок: {storage_status.get('folders_count', 0)})."
                    )
                    st.caption(
                        "Проверка списка: успешно · "
                        "ссылка загрузки: " + ("успешно" if storage_status.get("upload_link_checked") else "не проверена") +
                        " · ссылка скачивания: " + ("успешно" if storage_status.get("download_link_checked") else "нет подходящего файла для проверки")
                    )
                    if storage_status.get("upload_bytes_sent") is False:
                        st.info(
                            "Проверены права и получение временных ссылок. Передача файла методом PUT "
                            "не выполнялась; реальная загрузка проверяется при добавлении медиа."
                        )
                except (ValueError, OSError) as exc:
                    st.error(f"Не удалось проверить хранилище: {exc}")

    if not database_connected:
        return

    initialization_stage = "создание структуры публикаций"
    try:
        initialize(db_path)
        initialization_stage = "инициализация очереди публикаций"
        initialize_queue(db_path)
    except DatabaseConnectionError as exc:
        st.error(f"Подключение к базе прервалось на этапе: {initialization_stage}.")
        st.caption(f"Диагностика: {_safe_database_error(exc)}")
        return
    except Exception as exc:
        st.error(f"Не удалось завершить этап: {initialization_stage}.")
        st.caption(f"Диагностика: {_safe_database_error(exc)}")
        return

    st.caption("Единый раздел AI MEDIA PRO · подготовка постов, расписание и очередь по площадкам")
    oauth_notice = st.session_state.pop("publishing_metricool_oauth_notice", None)
    if isinstance(oauth_notice, dict):
        notice_message = str(oauth_notice.get("message") or "")
        if notice_message and oauth_notice.get("level") == "success":
            st.success(notice_message)
        elif notice_message:
            st.error(notice_message)
        notice_warning = str(oauth_notice.get("warning") or "")
        if notice_warning:
            st.warning(notice_warning)
    render_metricool_connection_panel()
    render_metricool_analytics_panel(default_zone)
    st.caption(
        "Instagram: планирование через Metricool · Facebook получает копию из Instagram при включённом кросспостинге Meta · VK: немедленная отправка выбранных заданий · Google Business Profile: Metricool · Telegram: ручная отправка · остальные площадки: подготовка и очередь"
    )
    # VK ID callback: state and PKCE verifier stay server-side in this Streamlit session.
    vk_oauth_key = "social_connector_vk_id_tokens"
    vk_pending_key = "social_connector_vk_id_pending"
    vk_profile_key = "social_connector_vk_id_profile"
    vk_persistence_key = "social_connector_vk_id_persistence_status"
    callback_code = str(st.query_params.get("code") or "")
    callback_error = str(st.query_params.get("error") or "")
    returned_state = str(st.query_params.get("state") or "")
    vk_api_callback = returned_state.startswith("vkapi_")
    api_pending = consume_vk_api_pending_auth(returned_state) if (callback_code or callback_error) and vk_api_callback else None
    if vk_api_callback and (callback_code or callback_error):
        try:
            if callback_error:
                raise VkAdapterError("Авторизация VK API отменена или отклонена. Можно начать подключение заново.")
            if not isinstance(api_pending, dict):
                raise VkAdapterError("Запрос авторизации VK API истёк или уже использован. Начните подключение заново.")
            api_tokens = exchange_vk_api_code(
                code=callback_code,
                state=returned_state,
                expected_state=str(api_pending.get("state") or ""),
                client_id=str(api_pending.get("client_id") or ""),
                client_secret=str(api_pending.get("client_secret") or ""),
                redirect_uri=str(api_pending.get("redirect_uri") or ""),
            )
            api_profile = verify_vk_api_user_token(api_tokens)
            st.session_state["social_connector_vk_api_user_tokens"] = api_tokens
            st.session_state["social_connector_vk_api_user_profile"] = api_profile
            persistence_status = "not_configured"
            if is_vk_token_persistence_configured():
                try:
                    save_persisted_vk_api_user_tokens(api_profile["account_id"], api_tokens, api_profile)
                    persistence_status = "saved"
                except Exception:
                    persistence_status = "error"
            st.session_state["social_connector_vk_api_user_persistence_status"] = persistence_status
            st.success(
                f"Пользовательский VK API подключён: {api_profile['account_name']} · ID {api_profile['account_id']}. "
                + ("Токен зашифрованно сохранён в Neon." if persistence_status == "saved"
                   else "Токен доступен в текущей сессии, но постоянное сохранение не подтверждено.")
            )
            if persistence_status == "error":
                st.warning("VK API подключён, но сохранить токен в Neon не удалось. После перезапуска потребуется повторный вход.")
        except VkAdapterError as exc:
            st.session_state.pop("social_connector_vk_api_user_tokens", None)
            st.session_state.pop("social_connector_vk_api_user_profile", None)
            st.error(str(exc))
        finally:
            st.session_state.pop("social_connector_vk_api_pending", None)
            st.query_params.clear()
    if (callback_code or callback_error) and not vk_api_callback:
        pending = consume_vk_id_pending_auth(returned_state)
        try:
            if callback_error:
                raise VkAdapterError("Вход через VK ID отменён или отклонён. Можно начать заново.")
            if not isinstance(pending, dict):
                raise VkAdapterError("Запрос авторизации VK ID истёк или уже использован. Начните вход заново.")
            tokens = exchange_vk_id_code(
                code=callback_code,
                device_id=str(st.query_params.get("device_id") or ""),
                state=str(st.query_params.get("state") or ""),
                expected_state=str(pending.get("state") or ""),
                code_verifier=str(pending.get("code_verifier") or ""),
                client_id=str(pending.get("client_id") or ""),
                redirect_uri=str(pending.get("redirect_uri") or ""),
            )
            tokens["requested_scope"] = str(pending.get("scope") or "")
            profile = vk_id_user_info(
                str(tokens.get("access_token") or ""),
                client_id=str(tokens.get("client_id") or ""),
            )
            store_vk_id_tokens(tokens, profile)
            persistence_status = "not_configured"
            if is_vk_token_persistence_configured():
                try:
                    save_persisted_vk_tokens(profile["account_id"], tokens, profile)
                    persistence_status = "saved"
                except Exception:
                    # OAuth itself succeeded. Keep the verified session in memory,
                    # but never report durable storage when the DB write failed.
                    persistence_status = "error"
            st.session_state[vk_persistence_key] = persistence_status
            st.session_state[vk_oauth_key] = tokens
            st.session_state[vk_profile_key] = profile
            scope_notice = (
                _vk_media_scope_status(tokens)
                + " Публикация на стене по-прежнему выполняется отдельным токеном сообщества."
            )
            st.success(
                f"VK ID подключён: {profile['account_name']} · ID {profile['account_id']}. "
                + ("Зашифрованные токены сохранены в Neon." if persistence_status == "saved" else "Профиль подтверждён; сессия пока доступна только в памяти.")
                + " " + scope_notice
            )
            if persistence_status == "error":
                st.warning("VK ID подключён, но запись токенов в Neon не удалась. После перезапуска приложения потребуется повторный вход.")
        except VkAdapterError as exc:
            st.session_state.pop(vk_oauth_key, None)
            st.session_state.pop(vk_profile_key, None)
            st.error(str(exc))
        finally:
            st.session_state.pop(vk_pending_key, None)
            st.query_params.clear()

    # Connector reads credential presence only; no platform request is made here.
    connection_states = {
        platform_id: get_connection_state(platform_id)
        for platform_id in PLATFORM_LABELS.values()
    }

    vk_oauth_tokens = st.session_state.get(vk_oauth_key) or get_vk_id_tokens()
    if not vk_oauth_tokens and is_vk_token_persistence_configured():
        try:
            persisted = load_persisted_vk_tokens("69001940")
            if persisted:
                vk_oauth_tokens, persisted_profile = persisted
                store_vk_id_tokens(vk_oauth_tokens, persisted_profile)
                st.session_state[vk_oauth_key] = vk_oauth_tokens
                st.session_state[vk_profile_key] = persisted_profile
                st.session_state[vk_persistence_key] = "loaded"
            else:
                st.session_state[vk_persistence_key] = "not_saved"
        except Exception:
            st.session_state[vk_persistence_key] = "error"
            st.warning("Сохранённая сессия VK не загружена: проверьте доступность Neon и ключ шифрования.")
    if isinstance(vk_oauth_tokens, dict) and vk_oauth_tokens.get("access_token"):
        # Refresh a restored VK ID session automatically when it is close to expiry.
        if float(vk_oauth_tokens.get("expires_at") or 0) <= _time.time() + 120:
            try:
                previous_scope = str(vk_oauth_tokens.get("requested_scope") or vk_oauth_tokens.get("scope") or "")
                refreshed_tokens = refresh_vk_id_tokens(
                    refresh_token=str(vk_oauth_tokens.get("refresh_token") or ""),
                    device_id=str(vk_oauth_tokens.get("device_id") or ""),
                    client_id=str(vk_oauth_tokens.get("client_id") or ""),
                    redirect_uri=str(vk_oauth_tokens.get("redirect_uri") or ""),
                )
                refreshed_tokens["requested_scope"] = previous_scope
                restored_profile = (
                    st.session_state.get(vk_profile_key)
                    or get_vk_id_cached_profile()
                    or {"account_id": "69001940", "account_name": "Профиль VK"}
                )
                store_vk_id_tokens(refreshed_tokens, restored_profile)
                vk_oauth_tokens = refreshed_tokens
                st.session_state[vk_oauth_key] = refreshed_tokens
                if is_vk_token_persistence_configured():
                    try:
                        save_persisted_vk_tokens(restored_profile["account_id"], refreshed_tokens, restored_profile)
                        st.session_state[vk_persistence_key] = "saved"
                    except Exception:
                        st.session_state[vk_persistence_key] = "error"
                        st.warning("Сессия VK обновлена, но сохранить новую пару токенов в Neon не удалось.")
            except VkAdapterError:
                st.session_state["social_connector_vk_id_refresh_required"] = True
                st.warning("Сохранённая сессия VK требует переподключения. Нажмите «Подключить / переподключить VK ID».")
        st.session_state[vk_oauth_key] = vk_oauth_tokens
        st.session_state[vk_profile_key] = (
            st.session_state.get(vk_profile_key) or get_vk_id_cached_profile() or {}
        )
        connection_states["vk"]["credentials_present"] = True
        connection_states["vk"]["verified"] = True
        connection_states["vk"]["status"] = "verified"

    # Display-only platform status list. Publishing adapters and connection flows below remain unchanged.
    st.table([
        {"Площадка": "YouTube", "Состояние": "Подключено через Metricool · видео и Shorts · планирование публикаций"},
        {"Площадка": "TikTok", "Состояние": "Подключено через Metricool · видео и фотокарусели · планирование публикаций"},
        {"Площадка": "Instagram", "Состояние": "Подключено через Metricool · подготовка и планирование публикаций"},
        {"Площадка": "Facebook", "Состояние": "Подключено через Metricool · кросспостинг из Instagram"},
        {"Площадка": "VK", "Состояние": "Подключено через VK ID · профиль подтверждён · parfiloff_too (https://vk.ru/parfiloff_too)"},
        {"Площадка": "Telegram", "Состояние": "Подключено · публикация работает"},
        {"Площадка": "MAX", "Состояние": "Пока не подключено · подготовка контента доступна"},
        {"Площадка": "Google Business Profile", "Состояние": "Подключено через Metricool · планирование публикаций"},
        {"Площадка": "Яндекс Карты", "Состояние": "Карточка организации · обновление вручную · автоматическая публикация не подключена"},
    ])

    if is_telegram_configured():
        if st.button("🔎 Проверить Telegram и права канала", key="publishing_telegram_check"):
            try:
                connection = verify_telegram_connection()
                bot_name = f"@{connection['bot_username']}" if connection["bot_username"] else "бот"
                st.success(
                    f"Подключение подтверждено: {bot_name} → "
                    f"{connection['chat_title']}. Право публикации есть. "
                    "Тестовое сообщение не отправлялось."
                )
            except TelegramAdapterError as exc:
                st.error(str(exc))
    else:
        st.caption(
            "Для проверки Telegram добавьте отдельные PUBLISHING_TELEGRAM_BOT_TOKEN "
            "и PUBLISHING_TELEGRAM_CHAT_ID в Secrets основного приложения."
        )

    st.markdown("#### Личный профиль VK")
    st.caption(
        "VK ID подтверждает личный профиль. Для загрузки фото и видео используется отдельная "
        "пользовательская авторизация VK API с правами photos и video. Публикация записи на стене "
        "сообщества по-прежнему выполняется отдельным токеном сообщества."
    )
    if st.button("🔐 Подключить / переподключить VK ID", key="publishing_vk_id_start"):
        try:
            auth_request = create_vk_id_authorization()
            store_vk_id_pending_auth(auth_request)
            st.session_state[vk_pending_key] = {
                "authorization_url": auth_request["authorization_url"],
            }
        except VkAdapterError as exc:
            st.error(str(exc))
    active_media_tokens = st.session_state.get("social_connector_vk_api_user_tokens")
    if not active_media_tokens:
        try:
            persisted_api_tokens = load_persisted_vk_api_user_tokens("69001940")
            if persisted_api_tokens:
                active_media_tokens, api_profile = persisted_api_tokens
                st.session_state["social_connector_vk_api_user_tokens"] = active_media_tokens
                st.session_state["social_connector_vk_api_user_profile"] = api_profile
                st.session_state["social_connector_vk_api_user_persistence_status"] = "loaded"
        except Exception as exc:
            st.warning(f"Пользовательская авторизация VK API не загружена из Neon: {exc}")
    if _vk_media_token_available(active_media_tokens):
        api_profile = st.session_state.get("social_connector_vk_api_user_profile") or {}
        api_expires_at = float(active_media_tokens.get("expires_at") or 0)
        if api_expires_at and api_expires_at <= _time.time() + 120:
            st.warning("Пользовательский токен VK API истёк. Подключите его заново ниже.")
        st.success(
            f"VK API для медиа подключён: {api_profile.get('account_name') or 'профиль VK'} "
            f"· ID {api_profile.get('account_id') or active_media_tokens.get('user_id') or '—'}."
        )
        if st.button(
            "🧪 Проверить доступ VK к загрузке фото (без публикации)",
            key="publishing_vk_media_permission_check",
        ):
            try:
                check_vk_wall_photo_upload_permission(
                    group_id=get_vk_community_id(),
                    user_token=str(active_media_tokens.get("access_token") or ""),
                )
                st.success(
                    "Проверка пройдена: VK выдал адрес сервера загрузки фото. "
                    "Файл не отправлялся, публикация не создавалась."
                )
            except (VkAdapterError, ValueError) as exc:
                st.error(f"Проверка загрузки фото не пройдена: {exc}")
    else:
        st.warning(
            "VK ID сам по себе не подтверждает права на загрузку медиа. "
            "Подключите отдельный пользовательский токен VK API ниже."
        )

    pending_vk_auth = st.session_state.get(vk_pending_key)
    if isinstance(pending_vk_auth, dict) and pending_vk_auth.get("authorization_url"):
        st.link_button(
            "Открыть VK ID и подтвердить вход",
            str(pending_vk_auth["authorization_url"]),
            key="publishing_vk_id_authorize_link",
        )
        st.caption("После подтверждения VK ID вернёт браузер в AI MEDIA PRO.")

    vk_tokens = st.session_state.get(vk_oauth_key)
    vk_profile = st.session_state.get(vk_profile_key)
    if isinstance(vk_tokens, dict) and vk_tokens.get("access_token"):
        profile_name = str((vk_profile or {}).get("account_name") or "профиль VK")
        profile_id = str((vk_profile or {}).get("account_id") or "—")
        st.success(f"Подключено: {profile_name} · ID {profile_id}")
        persistence_status = st.session_state.get(vk_persistence_key, "memory")
        if persistence_status in {"saved", "loaded"}:
            st.success("Постоянное хранение: зашифрованные токены подтверждённо записаны в Neon." if persistence_status == "saved" else "Постоянное хранение: зашифрованная сессия загружена из Neon.")
        elif persistence_status == "error":
            st.warning("Постоянное хранение не подтверждено: запись или чтение Neon завершились ошибкой. Сессия пока только в памяти.")
        else:
            st.info("Постоянное хранение не подтверждено: сессия доступна только в памяти текущего процесса.")
        if st.button("🔎 Проверить VK ID и обновить сессию", key="publishing_vk_id_check"):
            try:
                if float(vk_tokens.get("expires_at") or 0) <= _time.time() + 120:
                    previous_scope = str(vk_tokens.get("requested_scope") or vk_tokens.get("scope") or "")
                    vk_tokens = refresh_vk_id_tokens(
                        refresh_token=str(vk_tokens.get("refresh_token") or ""),
                        device_id=str(vk_tokens.get("device_id") or ""),
                        client_id=str(vk_tokens.get("client_id") or ""),
                        redirect_uri=str(vk_tokens.get("redirect_uri") or ""),
                    )
                    vk_tokens["requested_scope"] = previous_scope
                    st.session_state[vk_oauth_key] = vk_tokens
                vk_profile = vk_id_user_info(
                    str(vk_tokens.get("access_token") or ""),
                    client_id=str(vk_tokens.get("client_id") or ""),
                )
                st.session_state[vk_profile_key] = vk_profile
                store_vk_id_tokens(vk_tokens, vk_profile)
                persistence_status = "not_configured"
                if is_vk_token_persistence_configured():
                    try:
                        save_persisted_vk_tokens(vk_profile["account_id"], vk_tokens, vk_profile)
                        persistence_status = "saved"
                    except Exception:
                        persistence_status = "error"
                st.session_state[vk_persistence_key] = persistence_status
                st.success(
                    f"Профиль подтверждён: {vk_profile['account_name']} · ID {vk_profile['account_id']}."
                )
                if persistence_status == "saved":
                    st.success("Постоянное хранение подтверждено: зашифрованные токены записаны в Neon.")
                elif persistence_status == "error":
                    st.warning("Профиль работает в памяти, но сохранить токены в Neon не удалось. После перезапуска потребуется повторный вход.")
                else:
                    st.info("Профиль работает в памяти. Neon или ключ шифрования для постоянного хранения не настроен.")
            except VkAdapterError as exc:
                st.session_state.pop(vk_oauth_key, None)
                st.session_state.pop(vk_profile_key, None)
                st.error(str(exc) + " При необходимости подключите профиль заново.")
        if st.button("Отключить VK ID в этой сессии", key="publishing_vk_id_disconnect"):
            st.session_state.pop(vk_oauth_key, None)
            st.session_state.pop(vk_profile_key, None)
            clear_vk_id_tokens()
            delete_persisted_vk_tokens("69001940")
            st.rerun()
    elif connection_states["vk"].get("credentials_present"):
        if st.button("🔎 Проверить VK API (только чтение)", key="publishing_vk_check"):
            try:
                result = verify_connection("vk")
                details = result.get("details", {})
                account_name = str(details.get("account_name") or "аккаунт VK")
                account_id = details.get("account_id")
                account_suffix = f" · ID {account_id}" if account_id is not None else ""
                st.success(
                    f"Подключение VK подтверждено: {account_name}{account_suffix}. "
                    "Проверка только чтение; публикация не выполнялась."
                )
            except VkAdapterError as exc:
                st.error(str(exc))
    else:
        st.caption(
            "Используется приложение VK ID №54734622. В настройках приложения VK ID "
            "добавьте redirect URI: https://ai-media-pro-integrated-publishing.streamlit.app/ "
            "(точно, со слешем в конце). Токен вручную искать и вставлять не потребуется. "
            "Токен сообщества AI VK MEDIA настраивается отдельно."
        )

    st.markdown("#### Пользовательская авторизация VK API · фото и видео")
    st.caption(
        "Это отдельный вход от имени вашего личного профиля VK. Он нужен методам photos.getWallUploadServer "
        "и video.save. Токен сообщества здесь не используется; пароль VK приложение не запрашивает."
    )
    if (
        not st.session_state.get("social_connector_vk_api_user_tokens")
        and is_legacy_vk_api_access_token_configured()
    ):
        st.caption(
            "Найден ранее настроенный SOCIAL_CONNECTOR_VK_ACCESS_TOKEN. "
            "Можно безопасно проверить, что это пользовательский токен нужного профиля, "
            "и подключить его для загрузки медиа без повторного OAuth-входа."
        )
        if st.button(
            "♻️ Проверить и использовать существующий токен VK API",
            key="publishing_vk_api_legacy_token_import",
        ):
            try:
                legacy_tokens = {
                    "access_token": get_legacy_vk_api_access_token(),
                    "user_id": "69001940",
                    "expires_at": 0,
                    "expires_in": 0,
                    "scope": "photos,video",
                    "token_type": "vk_api_user",
                }
                legacy_profile = verify_vk_api_user_token(legacy_tokens)
                st.session_state["social_connector_vk_api_user_tokens"] = legacy_tokens
                st.session_state["social_connector_vk_api_user_profile"] = legacy_profile
                persistence_status = "not_configured"
                if is_vk_token_persistence_configured():
                    try:
                        save_persisted_vk_api_user_tokens(
                            legacy_profile["account_id"], legacy_tokens, legacy_profile
                        )
                        persistence_status = "saved"
                    except Exception:
                        persistence_status = "error"
                st.session_state["social_connector_vk_api_user_persistence_status"] = persistence_status
                st.success(
                    "Существующий токен подтверждён как пользовательский токен нужного VK-профиля. "
                    + ("Зашифрованно сохранён в Neon." if persistence_status == "saved"
                       else "Подключён только в текущей сессии.")
                )
                if persistence_status == "error":
                    st.warning("Токен подключён, но сохранить его в Neon не удалось.")
            except VkAdapterError as exc:
                st.error(f"Существующий токен не подходит для загрузки медиа: {exc}")
    if not is_vk_api_oauth_configured():
        st.warning(
            "Не настроен защищённый ключ VK API. Если приложение №54734622 поддерживает "
            "пользовательский VK API Authorization Code Flow, добавьте его ключ как "
            "SOCIAL_CONNECTOR_VK_API_CLIENT_SECRET. Если используется отдельное OAuth-приложение, "
            "добавьте также SOCIAL_CONNECTOR_VK_API_CLIENT_ID. Приложение должно иметь разрешения "
            "photos и video. Redirect URI: "
            "https://ai-media-pro-integrated-publishing.streamlit.app/"
        )
    if st.button(
        "🔐 Подключить VK API для загрузки фото и видео",
        key="publishing_vk_api_user_start",
        disabled=not is_vk_api_oauth_configured(),
    ):
        try:
            api_auth_request = create_vk_api_authorization()
            store_vk_api_pending_auth(api_auth_request)
            st.session_state["social_connector_vk_api_pending"] = {
                "authorization_url": api_auth_request["authorization_url"]
            }
        except VkAdapterError as exc:
            st.error(str(exc))
    api_pending_ui = st.session_state.get("social_connector_vk_api_pending")
    if isinstance(api_pending_ui, dict) and api_pending_ui.get("authorization_url"):
        st.link_button(
            "Открыть VK и разрешить доступ к фото/видео",
            str(api_pending_ui["authorization_url"]),
            key="publishing_vk_api_user_authorize_link",
        )
        st.caption("После подтверждения VK вернёт вас в Publisher; токен будет проверен и сохранён в Neon.")
    api_user_tokens = st.session_state.get("social_connector_vk_api_user_tokens")
    api_user_profile = st.session_state.get("social_connector_vk_api_user_profile") or {}
    if isinstance(api_user_tokens, dict) and api_user_tokens.get("access_token"):
        st.success(
            f"Пользовательский API-токен активен: {api_user_profile.get('account_name') or 'профиль VK'} "
            f"· ID {api_user_profile.get('account_id') or api_user_tokens.get('user_id') or '—'}."
        )
        api_persistence = st.session_state.get("social_connector_vk_api_user_persistence_status", "memory")
        if api_persistence in {"saved", "loaded"}:
            st.caption("Зашифрованное хранение пользовательского API-токена в Neon подтверждено.")
        elif api_persistence == "error":
            st.warning("Токен работает только в текущей сессии: сохранение в Neon завершилось ошибкой.")
        else:
            st.info("Токен пока доступен только в текущей сессии.")
        if st.button("Отключить пользовательскую авторизацию VK API", key="publishing_vk_api_user_disconnect"):
            st.session_state.pop("social_connector_vk_api_user_tokens", None)
            st.session_state.pop("social_connector_vk_api_user_profile", None)
            st.session_state.pop("social_connector_vk_api_user_persistence_status", None)
            delete_persisted_vk_api_user_tokens("69001940")
            st.rerun()

    st.markdown("#### Права токена сообщества AI VK MEDIA")
    st.caption(
        "Запрашиваем у VK фактические разрешения именно того токена сообщества, "
        "который сохранён в Secrets. Проверка только чтение: публикации и сообщения не отправляются."
    )
    if is_vk_community_configured():
        if st.button("🔐 Проверить права токена сообщества", key="publishing_vk_community_permissions"):
            try:
                permission_result = get_vk_community_token_permissions()
                permission_rows = [
                    {
                        "Разрешение": item["label"],
                        "Статус": "Включено" if item["enabled"] else "Выключено",
                    }
                    for item in permission_result["permissions"]
                ]
                if permission_rows:
                    st.table(permission_rows)
                    enabled_names = {
                        item["name"] for item in permission_result["permissions"] if item["enabled"]
                    }
                    if "wall" in enabled_names:
                        st.success("VK подтвердил: у токена есть разрешение на стену сообщества.")
                    else:
                        st.warning("VK подтвердил: разрешение на стену не включено у этого токена.")
                else:
                    st.warning("VK ответил, но список разрешений оказался пустым.")
            except VkAdapterError as exc:
                st.error(str(exc))
    else:
        st.caption(
            "Проверка станет доступна после настройки SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN в Secrets."
        )

    st.markdown("#### Входящие сообщения сообщества AI VK MEDIA")
    st.caption(
        "Диагностическая проверка Bots Long Poll: ожидает события до 20 секунд. "
        "Постоянный фоновый приём и автоматические ответы этим тестом не включаются."
    )
    if is_vk_community_configured():
        if st.button("📨 Проверить входящие сообщения AI VK MEDIA", key="publishing_vk_community_longpoll"):
            try:
                session_key = "publishing_vk_community_longpoll_session"
                lp_session = st.session_state.get(session_key)
                if not lp_session:
                    lp_session = start_vk_community_longpoll_session()
                    st.session_state[session_key] = lp_session
                incoming = poll_vk_community_longpoll_once(lp_session, wait=20)
                st.session_state[session_key] = lp_session
                if incoming:
                    st.success(f"Получено новых входящих сообщений: {len(incoming)}")
                    for item in incoming:
                        sender = item.get("from_id") or "неизвестен"
                        st.info(
                            f"Отправитель VK ID {sender}: "
                            f"{item.get('text') or '[сообщение без текста]'}"
                        )
                        if item.get("attachments"):
                            st.caption("Вложения: " + ", ".join(item["attachments"]))
                else:
                    st.info("Новых входящих сообщений за время проверки не поступило.")
            except VkAdapterError as exc:
                st.session_state.pop("publishing_vk_community_longpoll_session", None)
                st.error(str(exc))
    else:
        st.caption(
            "После проверки кода добавьте отдельный SOCIAL_CONNECTOR_VK_COMMUNITY_TOKEN "
            "и SOCIAL_CONNECTOR_VK_GROUP_DOMAIN = ai_vk_media в Secrets. "
            "Не используйте здесь токен личного профиля."
        )

    posts = posts_df.to_dict("records") if posts_df is not None and not posts_df.empty else []
    post_by_id = {str(p.get("id")): p for p in posts}
    post_choices = ["— Без исходного поста —"] + [
        _post_label(p) for p in posts
    ]
    label_to_id = {
        _post_label(p): str(p.get("id")) for p in posts
    }

    st.markdown("### 1. Подготовить публикацию")
    selected_post_label = st.selectbox(
        "Взять содержание из сохранённого поста",
        post_choices,
        key="publishing_source_post",
    )
    source_post_id = label_to_id.get(selected_post_label)
    source_post = post_by_id.get(source_post_id, {}) if source_post_id else {}

    post_key = source_post_id or "manual"
    title_default = _clean_text(source_post.get("title"))
    content_default = _clean_text(source_post.get("content"))
    hashtags_default = _clean_text(source_post.get("hashtags"))
    caption_default = "\n\n".join(x for x in (content_default, hashtags_default) if x.strip())

    # The non-form Publisher reruns after each widget change. Cache the
    # remote Yandex Disk listing per source post so editing text/date does not
    # trigger a network request on every rerun; the user can refresh explicitly.
    yandex_cache_key = f"publishing_yandex_media_cache_{post_key}"
    if st.button("↻ Обновить список Яндекс.Диска", key=f"publishing_yandex_refresh_{post_key}"):
        st.session_state.pop(yandex_cache_key, None)
    if yandex_cache_key not in st.session_state:
        yandex_media_error = ""
        try:
            st.session_state[yandex_cache_key] = {
                "items": [
                    item for item in list_yandex_disk_media_files()
                    if _yandex_media_type(item)
                ],
                "error": "",
            }
        except StorageAdapterError as exc:
            st.session_state[yandex_cache_key] = {"items": [], "error": str(exc)}
    yandex_cache = st.session_state.get(yandex_cache_key, {})
    yandex_media_files = list(yandex_cache.get("items") or [])
    yandex_media_error = str(yandex_cache.get("error") or "")

    title = st.text_input("Заголовок", value=title_default, key=f"pub_title_{post_key}")
    caption = st.text_area(
        "Текст публикации и хэштеги",
        value=caption_default,
        height=180,
        key=f"pub_caption_{post_key}",
    )
    description = st.text_area(
        "Дополнительное описание (необязательно)",
        height=90,
        key=f"pub_description_{post_key}",
    )
    selected_platforms = st.multiselect(
        "Площадки — для каждой будет создано отдельное задание",
        list(PLATFORM_LABELS),
        default=[_clean_text(source_post.get("channel"))]
        if _clean_text(source_post.get("channel")) in PLATFORM_LABELS else [],
        key=f"pub_platforms_{post_key}",
    )
    if "Instagram" in selected_platforms:
        st.caption("Для Instagram создавайте задание только на Instagram. Facebook отдельно не выбирайте: он получает копию из Instagram через кросспостинг Meta.")

    assets = [
        asset for asset in list_media_assets(main_db_file)
        if _asset_media_type(asset) in MEDIA_EXTENSIONS
    ]
    asset_options = {"— Без изображения —": None}
    for asset in assets:
        asset_options[
            f"{asset.get('original_name')} · {str(asset.get('id'))[:8]}"
        ] = str(asset.get("id"))
    selected_asset_label = st.selectbox(
        "Изображение из существующей медиатеки",
        list(asset_options),
        key=f"pub_asset_{post_key}",
    )
    selected_asset_id_for_preview = asset_options.get(selected_asset_label)
    if selected_asset_id_for_preview:
        preview_asset = get_media_asset(main_db_file, selected_asset_id_for_preview)
        if preview_asset:
            try:
                st.image(
                    read_media_asset(root, preview_asset),
                    caption=(
                        f"Выбрано из медиатеки: {preview_asset['original_name']} · "
                        f"{_asset_media_type(preview_asset)}"
                    ),
                    use_container_width=True,
                )
            except Exception:
                st.caption("Файл выбран, но его предпросмотр сейчас недоступен.")
    uploaded_media = st.file_uploader(
        "Или загрузить фотографии с компьютера (можно выбрать сразу несколько JPG/PNG/WEBP)",
        type=["jpg", "jpeg", "png", "webp", "gif", "mp4", "mov", "avi"],
        accept_multiple_files=True,
        key=f"pub_upload_{post_key}",
        help="Выберите сразу несколько фотографий — они сохранятся отдельными файлами и войдут в одну карусель Instagram/TikTok. Для одиночного видео сохраняется прежний сценарий.",
    )
    uploaded_media_files = list(uploaded_media or [])
    if uploaded_media_files:
        if len(uploaded_media_files) > 35:
            st.error("За один раз можно загрузить не более 35 файлов.")
        elif len(uploaded_media_files) > 1 and any(
            not (
                _clean_text(getattr(item, "type", "")).lower().startswith("image/")
                or Path(item.name).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
            )
            for item in uploaded_media_files
        ):
            st.error("Для карусели выберите только изображения. Видео загружается отдельно.")
        st.info(f"Выбрано файлов: **{len(uploaded_media_files)}**. Порядок в списке — порядок первоначальной загрузки.")
        for index, upload in enumerate(uploaded_media_files, start=1):
            upload_size = int(getattr(upload, "size", 0) or len(upload.getvalue()))
            upload_mime = _clean_text(getattr(upload, "type", "")).lower()
            st.caption(
                f"{index}. {upload.name} · {upload_size / (1024 * 1024):.2f} МБ"
            )
            if upload_mime.startswith("image/") or Path(upload.name).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
                try:
                    st.image(upload.getvalue(), caption=f"Фото {index}: {upload.name}", use_container_width=True)
                except Exception:
                    st.caption(f"Фото {index} выбрано; предпросмотр пока недоступен.")
            elif upload_mime.startswith("video/") or Path(upload.name).suffix.lower() in {".mp4", ".mov", ".avi"}:
                try:
                    import tempfile

                    with tempfile.TemporaryDirectory(prefix="aimp-upload-preview-") as preview_dir:
                        source_preview = Path(preview_dir) / Path(upload.name).name
                        poster_preview = Path(preview_dir) / "video-poster.jpg"
                        source_preview.write_bytes(upload.getvalue())
                        extract_video_thumbnail(source_preview, poster_preview)
                        st.image(
                            poster_preview.read_bytes(),
                            caption=f"Кадр из видео {index}: {upload.name}",
                            use_container_width=True,
                        )
                except Exception as exc:
                    st.caption(f"Видео выбрано; кадр предпросмотра пока недоступен: {exc}")

    yandex_options: dict[str, dict[str, Any] | None] = {"— Не выбирать файл с Яндекс.Диска —": None}
    for item in yandex_media_files:
        name = _clean_text(item.get("name") or item.get("filename")) or "Файл"
        path = _clean_text(item.get("path")) or name
        size = int(item.get("size") or 0)
        media_type = _yandex_media_type(item)
        label = f"{name} · {media_type} · {size / (1024 * 1024):.2f} МБ"
        yandex_options[label] = {**item, "path": path, "resolved_mime_type": media_type}
    selected_yandex_label = st.selectbox(
        "Или выбрать существующий файл из Яндекс.Диска · папка «Скрины»",
        list(yandex_options),
        key=f"pub_yandex_media_{post_key}",
        help="Доступны поддерживаемые изображения и видео, уже сохранённые в папке Яндекс.Диска.",
    )
    selected_yandex_item = yandex_options.get(selected_yandex_label)
    if yandex_media_error:
        st.caption("Яндекс.Диск пока не показан: " + yandex_media_error)
    if selected_yandex_item:
        st.caption(
            f"Выбрано с Яндекс.Диска: {selected_yandex_item.get('name')} · "
            f"{selected_yandex_item.get('resolved_mime_type')}"
        )

    video_format_label = st.selectbox(
        "Формат выходного видео",
        list(VIDEO_FORMATS),
        index=0,
        key=f"pub_video_format_{post_key}",
        help="Для MP4, MOV и AVI будет создан отдельный MP4 с полным исходным кадром и размытым фоном. Фото и GIF сохраняются без изменения.",
    )
    st.caption("Форматы и разрешения совпадают с Video Studio. Оригинальный файл сохраняется отдельно.")

    schedule_mode = st.radio(
        "Режим",
        ["Сохранить черновик", "Запланировать"],
        horizontal=True,
        key=f"pub_mode_{post_key}",
    )
    timezone_name = st.text_input(
        "Часовой пояс IANA",
        value=default_zone,
        key=f"pub_zone_{post_key}",
        help="Например, Europe/Moscow или Europe/Berlin",
    )
    planned_at = None
    schedule_is_future = schedule_mode != "Запланировать"
    if schedule_mode == "Запланировать":
        try:
            local_today = _today_in_timezone(timezone_name)
        except ValueError as exc:
            st.error(str(exc))
            local_today = datetime.now(timezone.utc).date()
        col_date, col_time = st.columns(2)
        with col_date:
            planned_date = st.date_input(
                "Дата публикации",
                value=local_today + timedelta(days=1),
                min_value=local_today,
                key=f"pub_date_{post_key}",
            )
        with col_time:
            planned_time = st.time_input(
                "Время публикации",
                value=time(12, 0),
                step=timedelta(minutes=5),
                key=f"pub_time_{post_key}",
            )
        try:
            planned_at = normalize_schedule(
                datetime.combine(planned_date, planned_time), timezone_name
            )
            schedule_is_future = (
                datetime.fromisoformat(planned_at) > datetime.now(timezone.utc)
            )
            if schedule_is_future:
                st.caption(f"Время сохранится в UTC: {planned_at}")
            else:
                st.error("Дата и время публикации уже прошли. Выберите будущее время.")
        except ValueError as exc:
            schedule_is_future = False
            st.error(str(exc))

    preview_requested = st.button(
        "👁 Предпросмотр",
        use_container_width=True,
    )
    submitted = st.button(
        "💾 Сохранить подготовку",
        type="primary",
        use_container_width=True,
        disabled=(schedule_mode == "Запланировать" and not schedule_is_future),
    )

    if preview_requested:
        preview_media_bytes = None
        preview_media_name = ""
        preview_media_type = ""
        try:
            if uploaded_media_files:
                first_upload = uploaded_media_files[0]
                preview_media_bytes = first_upload.getvalue()
                preview_media_name = first_upload.name
                preview_media_type = first_upload.type or ""
            elif selected_yandex_item:
                preview_record = import_remote_media(str(selected_yandex_item["path"]))
                with materialize_media(media_dir, preview_record) as preview_path:
                    preview_media_bytes = preview_path.read_bytes()
                preview_media_name = str(selected_yandex_item.get("name") or "")
                preview_media_type = str(selected_yandex_item.get("resolved_mime_type") or "")
            else:
                selected_asset_id = asset_options.get(selected_asset_label)
                if selected_asset_id:
                    preview_asset = get_media_asset(main_db_file, selected_asset_id)
                    if preview_asset:
                        preview_media_bytes = read_media_asset(root, preview_asset)
                        preview_media_name = str(preview_asset.get("original_name") or "")
                        preview_media_type = _asset_media_type(preview_asset)
        except (OSError, ValueError):
            st.warning("Не удалось загрузить файл для предпросмотра. Остальные данные доступны.")
        preview_model = build_publication_preview(
            title=title,
            caption=caption,
            description=description,
            platforms=selected_platforms,
            media_name=preview_media_name,
            media_type=preview_media_type,
            scheduled_at=planned_at or "",
            timezone_name=timezone_name,
        )
        render_publication_preview(preview_model, preview_media_bytes)
        if uploaded_media_files and len(uploaded_media_files) > 1:
            for index, upload in enumerate(uploaded_media_files[1:], start=2):
                try:
                    st.image(
                        upload.getvalue(),
                        caption=f"Фото {index}: {upload.name}",
                        use_container_width=True,
                    )
                except Exception:
                    st.caption(f"Фото {index} выбрано: {upload.name}")

    if submitted:
        if not title.strip() and not caption.strip():
            st.error("Добавьте заголовок или текст публикации.")
        elif not selected_platforms:
            st.error("Выберите хотя бы одну площадку.")
        elif len(uploaded_media_files) > 35:
            st.error("За один раз можно загрузить не более 35 файлов.")
        elif len(uploaded_media_files) > 1 and any(
            Path(item.name).suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}
            or not _clean_text(getattr(item, "type", "")).lower().startswith("image/")
            for item in uploaded_media_files
        ):
            st.error("Для карусели выберите только JPG, PNG или WEBP. Видео загружается отдельно.")
        elif schedule_mode == "Запланировать" and not planned_at:
            st.error("Проверьте часовой пояс, дату и время.")
        elif (
            schedule_mode == "Запланировать"
            and datetime.fromisoformat(planned_at) <= datetime.now(timezone.utc)
        ):
            st.error("Дата и время публикации должны быть в будущем.")
        else:
            media_key = None
            media = None
            source_media = None
            asset_id = None
            source_media_key = None
            output_format = None
            try:
                selected_asset_id = asset_options.get(selected_asset_label)
                source_media_records: list[dict[str, Any]] = []
                carousel_media_keys: list[str] = []
                if uploaded_media_files:
                    for upload in uploaded_media_files:
                        saved_media = save_upload(upload, upload.name, media_dir)
                        canonical_key = register_media(db_path, saved_media)
                        if canonical_key == saved_media["media_key"]:
                            canonical_record = saved_media
                        else:
                            discard_media(saved_media)
                            canonical_record = next(
                                (
                                    item for item in list_media(db_path)
                                    if str(item.get("media_key")) == str(canonical_key)
                                ),
                                None,
                            )
                            if not canonical_record:
                                raise ValueError("Загруженный файл зарегистрирован, но не найден в медиатеке Publisher.")
                        source_media_records.append(canonical_record)
                    source_media = source_media_records[0]
                    source_media_key = str(source_media["media_key"])
                    if len(source_media_records) > 1:
                        carousel_media_keys = list(dict.fromkeys(
                            str(item["media_key"]) for item in source_media_records
                        ))
                elif selected_yandex_item:
                    source_media = import_remote_media(str(selected_yandex_item["path"]))
                elif selected_asset_id:
                    asset_id = selected_asset_id
                    asset = get_media_asset(main_db_file, asset_id)
                    if not asset:
                        raise ValueError("Выбранный файл больше не найден в медиатеке.")
                    data = read_media_asset(root, asset)
                    source_media = save_upload(
                        BytesIO(data),
                        _asset_upload_name(asset),
                        media_dir,
                    )

                media = source_media
                if source_media:
                    if not source_media_key:
                        source_media_key = register_media(db_path, source_media)

                    if len(source_media_records) > 1:
                        # Keep every selected image as its own media record; the first
                        # item remains the legacy primary attachment for older adapters.
                        media = source_media
                        media_key = source_media_key
                    else:
                        source_is_video = str(source_media.get("mime_type") or "").startswith("video/")
                        if source_is_video and not selected_yandex_item:
                            import tempfile

                            preset = VIDEO_FORMATS[video_format_label]
                            with materialize_media(media_dir, source_media) as source_path:
                                with tempfile.TemporaryDirectory(prefix="aimp-video-export-") as temp_dir:
                                    output_path = Path(temp_dir) / "publishing-export.mp4"
                                    transform_video(source_path, output_path, preset)
                                    with output_path.open("rb") as output_stream:
                                        media = save_upload(
                                            output_stream,
                                            f"{Path(str(source_media.get('original_name') or 'video')).stem}_{preset['slug']}.mp4",
                                            media_dir,
                                        )
                            media_key = register_media(db_path, media)
                            if media_key != media["media_key"]:
                                discard_media(media)
                            output_format = {
                                "preset": video_format_label,
                                "width": preset["width"],
                                "height": preset["height"],
                                "fit": "contain_with_blurred_background",
                            }
                        else:
                            media = source_media
                            media_key = source_media_key

                        # A duplicate upload may resolve to an already-registered
                        # canonical media record. Keep the temporary copy until
                        # after a possible video conversion has consumed it.
                        if source_media_key != source_media["media_key"]:
                            discard_media(source_media)

                job_ids = create_jobs(
                    db_path,
                    platforms=[PLATFORM_LABELS[name] for name in selected_platforms],
                    title=title.strip(),
                    caption=caption.strip(),
                    description=description.strip(),
                    media_key=media_key,
                    scheduled_at_utc=planned_at,
                    timezone_name=timezone_name,
                    status="planned" if schedule_mode == "Запланировать" else "draft",
                    source_post_id=source_post_id,
                    platform_payloads={
                        PLATFORM_LABELS[name]: {
                            "source_media_asset_id": asset_id,
                            "source_media_key": source_media_key,
                            "source_media_sha256": source_media["sha256"] if source_media else None,
                            "source_media_type": source_media["mime_type"] if source_media else None,
                            "published_media_sha256": media["sha256"] if media_key and media else None,
                            "published_media_type": media["mime_type"] if media_key and media else None,
                            "media_source": (
                                "yandex_disk" if selected_yandex_item
                                else "media_library" if asset_id
                                else "direct_upload"
                            ),
                            "output_format": output_format,
                            "carousel_media_keys": (
                                carousel_media_keys
                                if len(carousel_media_keys) > 1
                                and name in {"Instagram", "TikTok"}
                                else None
                            ),
                        }
                        for name in selected_platforms
                    } if media_key else None,
                )
                initialize_queue(db_path)
                st.success(
                    f"Создано отдельных заданий: {len(job_ids)}. "
                    + ("Видео преобразовано в MP4; оригинал сохранён отдельно. " if output_format else "")
                    + "Отправка не выполнялась."
                )
                st.rerun()
            except (ValueError, OSError, RuntimeError) as exc:
                st.error(f"Не удалось сохранить подготовку: {exc}")

    st.markdown("---")
    st.markdown("### 2. Очередь и подготовленные публикации")
    jobs = list_jobs(db_path)
    if not jobs:
        st.info("Пока нет подготовленных публикаций.")
        return
    media_by_key = {
        str(item["media_key"]): item
        for item in list_media(db_path)
        if item.get("media_key")
    }
    preview_bytes_by_key: dict[str, bytes] = st.session_state.setdefault(
        "publishing_queue_preview_cache", {}
    )
    deliveries_by_job = {
        str(job["job_id"]): get_delivery(db_path, str(job["job_id"]))
        for job in jobs
    }
    selectable_job_ids = [
        str(job["job_id"])
        for job in jobs
        if not (
            deliveries_by_job.get(str(job["job_id"]))
            and deliveries_by_job[str(job["job_id"])].get("status") == "processing"
        )
    ]
    select_all_col, clear_selection_col = st.columns(2)
    with select_all_col:
        if st.button(
            "☑ Выбрать все доступные",
            key="publishing_select_all_visible",
            help="Выбирает все записи, показанные в текущем списке (до 100). Активные отправки пропускаются.",
        ):
            for selectable_id in selectable_job_ids:
                st.session_state[f"bulk_select_job_{selectable_id}"] = True
            st.rerun()
    with clear_selection_col:
        if st.button("Снять выделение", key="publishing_clear_bulk_selection"):
            for selectable_id in selectable_job_ids:
                st.session_state[f"bulk_select_job_{selectable_id}"] = False
            st.session_state.pop("publishing_bulk_delete_confirm", None)
            st.rerun()

    # Fast batch selector: choose many prepared jobs in one form submission,
    # avoiding a full Streamlit rerun after every individual checkbox click.
    jobs_by_id = {str(job["job_id"]): job for job in jobs}
    # Keep the form's multiselect state independent from the legacy row checkboxes.
    # Streamlit form values are applied on rerun; synchronizing here would reset
    # the user's just-changed multiselect before the widget can read it.
    with st.form("publishing_fast_bulk_selection_form"):
        fast_selected_ids = st.multiselect(
            "Быстрый выбор публикаций для групповой отправки",
            options=selectable_job_ids,
            format_func=lambda job_id: (
                f"{jobs_by_id[job_id].get('title') or 'Без заголовка'} · "
                f"{str(jobs_by_id[job_id].get('platform') or '').upper()} · "
                f"{job_id[:8]}"
            ),
            key="publishing_fast_bulk_selection_ids",
            help="Можно выбрать несколько подготовленных публикаций сразу. Изменения применятся одной кнопкой.",
        )
        def _apply_fast_bulk_selection() -> None:
            # Streamlit form callbacks run before the next script rerun, so the
            # submitted multiselect value is read from session_state reliably.
            selected_set = set(
                st.session_state.get("publishing_fast_bulk_selection_ids") or []
            )
            selected_set.intersection_update(selectable_job_ids)
            for job_id in selectable_job_ids:
                st.session_state[f"bulk_select_job_{job_id}"] = job_id in selected_set
            st.session_state["publishing_bulk_selection_snapshot"] = [
                job_id for job_id in selectable_job_ids if job_id in selected_set
            ]

        st.form_submit_button(
            "Применить быстрый выбор",
            on_click=_apply_fast_bulk_selection,
        )

    fast_selected_now = [
        job_id for job_id in selectable_job_ids
        if st.session_state.get(f"bulk_select_job_{job_id}", False)
    ]
    if fast_selected_now:
        st.caption(f"Выбрано для отправки: {len(fast_selected_now)} публикаций.")
        if st.button(
            f"📤 Запустить выбранные задания ({len(fast_selected_now)})",
            key="publishing_bulk_submit_top",
            type="primary",
        ):
            st.session_state["publishing_bulk_submit_ids"] = list(fast_selected_now)
            st.rerun()

    selected_job_ids: list[str] = []
    for job in jobs:
        delivery = deliveries_by_job.get(str(job["job_id"]))
        is_processing = bool(delivery and delivery.get("status") == "processing")
        with st.container(border=True):
            if st.checkbox(
                "Выбрать для группового действия",
                key=f"bulk_select_job_{job['job_id']}",
                disabled=is_processing,
                help="Активная отправка недоступна для группового удаления." if is_processing else None,
            ):
                selected_job_ids.append(str(job["job_id"]))
            left, right = st.columns([3, 1])
            with left:
                st.markdown(
                    f"**{job['title'] or 'Без заголовка'}** · "
                    f"{job['platform'].upper()}"
                )
                st.caption(
                    f"Исходный пост: #{job['source_post_id']}"
                    if job.get("source_post_id") else "Создано без исходного поста"
                )
                st.caption(job["caption"][:260] if job["caption"] else "Без текста")
                media_record = media_by_key.get(str(job.get("media_key") or ""))
                if media_record:
                    media_name = str(media_record.get("original_name") or job.get("media_name") or "Медиафайл")
                    media_size = int(media_record.get("size_bytes") or 0)
                    media_type = str(media_record.get("mime_type") or "")
                    st.caption(
                        f"Вложение: {media_name} · {media_size / (1024 * 1024):.2f} МБ"
                        if media_size else f"Вложение: {media_name}"
                    )
                    if media_type.startswith(("image/", "video/")):
                        media_key = str(media_record["media_key"])
                        preview_cache_key = ":".join((
                            media_key,
                            str(media_record.get("sha256") or ""),
                            str(media_record.get("size_bytes") or ""),
                        ))
                        if preview_cache_key not in preview_bytes_by_key:
                            try:
                                with materialize_media(media_dir, media_record) as preview_path:
                                    if media_type.startswith("video/"):
                                        import tempfile

                                        with tempfile.TemporaryDirectory(prefix="aimp-queue-poster-") as preview_dir:
                                            poster_path = Path(preview_dir) / "video-poster.jpg"
                                            extract_video_thumbnail(preview_path, poster_path)
                                            preview_bytes_by_key[preview_cache_key] = poster_path.read_bytes()
                                    else:
                                        preview_bytes_by_key[preview_cache_key] = preview_path.read_bytes()
                            except Exception:
                                preview_bytes_by_key[preview_cache_key] = b""
                            # Keep the per-session cache bounded if the queue grows.
                            while len(preview_bytes_by_key) > 20:
                                preview_bytes_by_key.pop(next(iter(preview_bytes_by_key)))
                        preview_data = preview_bytes_by_key[preview_cache_key]
                        if preview_data:
                            try:
                                st.image(
                                    preview_data,
                                    caption=(
                                        f"Кадр из видео: {media_name}"
                                        if media_type.startswith("video/")
                                        else media_name
                                    ),
                                    use_container_width=True,
                                )
                            except Exception:
                                st.caption("Файл прикреплён; изображение предпросмотра недоступно.")
                        elif media_type.startswith("video/"):
                            st.caption("Видео указано во вложении, но кадр предпросмотра сейчас недоступен.")
                        else:
                            st.caption("Изображение прикреплено, но предпросмотр сейчас недоступен.")
                elif job.get("media_name"):
                    st.warning(f"В задании указано вложение «{job['media_name']}», но запись о файле в медиатеке не найдена.")
                else:
                    st.caption("Медиафайл не прикреплён.")
                st.caption(
                    f"UTC: {job.get('scheduled_at_utc') or 'не задано'} · "
                    f"часовой пояс: {job['timezone_name']}"
                )
            with right:
                status = (
                    DELIVERY_LABELS.get(delivery["status"], delivery["status"])
                    if delivery else JOB_LABELS.get(job["status"], job["status"])
                )
                st.write(status)
                confirmed_but_unrecorded = bool(
                    delivery
                    and delivery.get("last_error_code") in {
                        "VK_PUBLISHED_STATE_SAVE_FAILED",
                        "TELEGRAM_PUBLISHED_STATE_SAVE_FAILED",
                    }
                )
                if delivery:
                    st.caption(f"Попытки отправки: {delivery['attempts']}")
                    if delivery.get("safe_error_message"):
                        st.caption(delivery["safe_error_message"])
                    if confirmed_but_unrecorded:
                        st.error("Площадка подтвердила отправку, но очередь не сохранила обычный статус. Повторная отправка заблокирована.")
                    if delivery.get("remote_url"):
                        st.link_button("Открыть публикацию VK", delivery["remote_url"])
                if (
                    job.get("platform") == "vk"
                    and (
                        (job.get("status") == "draft" and delivery is None)
                        or (job.get("status") == "planned" and (delivery is None or delivery.get("status") == "pending"))
                        or (delivery and delivery.get("status") == "failed" and not confirmed_but_unrecorded)
                    )
                ):
                    retry_mode = bool(delivery and delivery.get("status") == "failed" and not confirmed_but_unrecorded)
                    if not is_vk_community_configured():
                        st.caption("Отправка недоступна: не настроен токен сообщества VK.")
                    elif job.get("media_key") and not _vk_media_token_available(st.session_state.get(vk_oauth_key) or get_vk_id_tokens()):
                        st.caption("Для вложения сначала подключите личный профиль VK ID в блоке «Личный профиль VK». Фактический доступ к загрузке проверяется ответом VK API.")
                    else:
                        st.warning(
                            "Нажатие кнопки ниже сразу отправит пост в сообщество AI VK MEDIA."
                            + (" Предыдущая попытка могла пройти; повтор может создать дубль. " if retry_mode else "")
                        )
                        full_vk_message = "\n\n".join(
                            part for part in (
                                _clean_text(job.get("title")),
                                _clean_text(job.get("caption")),
                            ) if part
                        )
                        with st.expander("Полный текст публикации VK", expanded=True):
                            st.text(full_vk_message)
                        if st.button(
                            "📤 Опубликовать в VK",
                            key=f"vk_publish_confirm_button_{job['job_id']}",
                            type="primary",
                        ):
                            try:
                                media_token = _current_vk_media_access_token() if job.get("media_key") else None
                                if job.get("media_key") and not media_token:
                                    raise ValueError("Сначала подключите VK ID с правами загрузки фото/видео.")
                                result = publish_vk_draft_job(
                                    db_path, job, media_dir=media_dir, user_token=media_token,
                                )
                                st.success(f"VK подтвердил публикацию №{result['post_id']}.")
                                st.link_button("Открыть пост VK", result["url"])
                            except (VkAdapterError, ValueError) as exc:
                                st.error(str(exc))
                if (
                    job.get("platform") == "telegram"
                    and (
                        (job.get("status") == "draft" and delivery is None)
                        or (job.get("status") == "planned" and (delivery is None or delivery.get("status") == "pending"))
                        or (delivery and delivery.get("status") == "failed" and not confirmed_but_unrecorded)
                    )
                ):
                    retry_mode = bool(delivery and delivery.get("status") == "failed" and not confirmed_but_unrecorded)
                    if not is_telegram_configured():
                        st.caption("Отправка недоступна: Telegram Publishing не подключён.")
                    else:
                        st.warning(
                            "Нажатие кнопки ниже сразу отправит сообщение в подключённый Telegram-канал."
                            + (" Предыдущая попытка могла пройти, несмотря на ошибку ответа; повтор может создать дубль. " if retry_mode else "")
                        )
                        with st.expander("Полный текст публикации Telegram", expanded=True):
                            st.text("\n\n".join(
                                part for part in (
                                    _clean_text(job.get("title")),
                                    _clean_text(job.get("caption")),
                                ) if part
                            ))
                        if st.button(
                            "📤 Отправить в Telegram",
                            key=f"telegram_publish_confirm_button_{job['job_id']}",
                            type="primary",
                        ):
                            try:
                                result = publish_telegram_draft_job(
                                    db_path, job, media_dir=media_dir,
                                )
                                st.success(
                                    f"Telegram подтвердил отправку. ID сообщения: {result.get('message_id') or 'получен'}."
                                )
                            except (TelegramAdapterError, ValueError) as exc:
                                st.error(str(exc))


                render_metricool_instagram_job_controls(db_path, job, default_zone, media_dir)
                render_metricool_gbp_job_controls(db_path, job, default_zone, media_dir)
                render_metricool_tiktok_job_controls(db_path, job, default_zone, media_dir)
                render_metricool_youtube_job_controls(db_path, job, default_zone, media_dir)

                if job.get("status") == "planned":
                    external_gbp = (
                        get_gbp_schedule(db_path, str(job["job_id"]))
                        if job.get("platform") == "google_business_profile"
                        else None
                    )
                    if external_gbp and external_gbp.get("status") == "scheduled":
                        st.warning(
                            "Отмена здесь снимет только внутреннее задание Publisher. "
                            "Уже созданную публикацию нужно отдельно отменить в календаре Metricool."
                        )
                    with st.expander("Управление запланированной публикацией"):
                        if st.button(
                            "Отменить запланированную отправку",
                            key=f"cancel_planned_{job['job_id']}",
                        ):
                            try:
                                cancel_planned_job(db_path, str(job["job_id"]))
                                st.success("Запланированная отправка отменена.")
                                st.rerun()
                            except ValueError as exc:
                                st.error(str(exc))

                if delivery and delivery.get("status") == "published":
                    if st.button(
                        "📄 Создать копию как черновик",
                        key=f"copy_published_job_{job['job_id']}",
                        help="Создаст новое задание с тем же текстом и вложением. Опубликованный пост не затрагивается.",
                    ):
                        try:
                            copied_ids = create_jobs(
                                db_path,
                                platforms=[str(job["platform"])],
                                title=_clean_text(job.get("title")),
                                caption=_clean_text(job.get("caption")),
                                description=_clean_text(job.get("description")),
                                media_key=job.get("media_key"),
                                timezone_name=str(job.get("timezone_name") or "UTC"),
                                status="draft",
                                source_post_id=job.get("source_post_id"),
                            )
                            st.success("Создан новый черновик. Старую публикацию не меняли.")
                            st.rerun()
                        except (ValueError, OSError, RuntimeError) as exc:
                            st.error(f"Не удалось создать копию: {exc}")

                if not (delivery and delivery.get("status") == "processing"):
                    if st.button(
                        "🗑 Удалить запись",
                        key=f"delete_job_button_{job['job_id']}",
                        help="Удалит запись и её историю из AI MEDIA PRO. Опубликованный пост в социальной сети останется.",
                    ):
                        try:
                            if delete_job(db_path, str(job["job_id"])):
                                st.success("Запись удалена из очереди.")
                            else:
                                st.info("Запись уже отсутствует в очереди.")
                            st.rerun()
                        except ValueError as exc:
                            st.error(str(exc))

 
    # Bulk drafts use the existing native delivery adapters; planned VK/Telegram
    # jobs remain in the due-time queue and are never sent ahead of schedule.
    pending_bulk_ids = st.session_state.pop("publishing_bulk_submit_ids", [])
    if pending_bulk_ids:
        st.markdown("#### Результаты групповой отправки")
        jobs_by_id = {str(item["job_id"]): item for item in jobs}
        bulk_results: list[dict[str, str]] = []
        for selected_id in pending_bulk_ids:
            selected_job = jobs_by_id.get(str(selected_id))
            if not selected_job:
                st.warning(f"Задание {selected_id}: не найдено, пропущено.")
                continue
            platform = str(selected_job.get("platform") or "")
            delivery = get_delivery(db_path, str(selected_id))
            if delivery and delivery.get("status") == "published":
                st.info(f"{platform.upper()}: уже опубликовано — повтор не выполнялся.")
                bulk_results.append({"job_id": str(selected_id), "status": "already_published"})
                continue
            if delivery and delivery.get("status") == "processing":
                st.warning(f"{platform.upper()}: уже обрабатывается — пропущено.")
                bulk_results.append({"job_id": str(selected_id), "status": "processing"})
                continue
            if platform == "instagram":
                render_metricool_instagram_job_controls(
                    db_path, selected_job, default_zone, media_dir, submit_now=True,
                )
                record = get_instagram_schedule(str(db_path), str(selected_id))
                state = str((record or {}).get("status") or "not_scheduled")
                bulk_results.append({"job_id": str(selected_id), "status": state})
            elif platform == "google_business_profile":
                render_metricool_gbp_job_controls(
                    db_path, selected_job, default_zone, media_dir, submit_now=True,
                )
                record = get_gbp_schedule(str(db_path), str(selected_id))
                state = str((record or {}).get("status") or "not_scheduled")
                bulk_results.append({"job_id": str(selected_id), "status": state})
            elif platform == "telegram":
                if str(selected_job.get("status") or "") in {"draft", "planned"}:
                    try:
                        result = publish_bulk_draft_job(
                            db_path, selected_job, media_dir=media_dir,
                        )
                        st.success(
                            f"Telegram подтвердил отправку. ID сообщения: "
                            f"{result.get('message_id') or 'получен'}."
                        )
                        state = "published"
                    except (TelegramAdapterError, ValueError) as exc:
                        st.error(f"Telegram: {exc}")
                        state = "failed"
                    except Exception:
                        st.error(
                            "Telegram: отправка не завершилась. Проверьте статус задания и канал "
                            "перед повторной попыткой."
                        )
                        state = "delivery_unconfirmed"
                else:
                    st.info("Telegram: это задание нельзя отправить в текущем статусе.")
                    state = "unsupported_status"
                bulk_results.append({"job_id": str(selected_id), "status": state})
            elif platform == "vk":
                if str(selected_job.get("status") or "") in {"draft", "planned"}:
                    try:
                        media_token = (
                            _current_vk_media_access_token()
                            if selected_job.get("media_key") else None
                        )
                        if selected_job.get("media_key") and not media_token:
                            raise ValueError(
                                "Для публикации вложения сначала подключите VK ID в блоке «Личный профиль VK»."
                            )
                        result = publish_bulk_draft_job(
                            db_path, selected_job, media_dir=media_dir,
                            vk_user_token=media_token,
                        )
                        st.success(f"VK подтвердил публикацию №{result['post_id']}.")
                        st.link_button("Открыть пост VK", result["url"])
                        state = "published"
                    except (VkAdapterError, ValueError) as exc:
                        st.error(f"VK: {exc}")
                        state = "failed"
                    except Exception:
                        st.error(
                            "VK: отправка не завершилась. Проверьте стену сообщества и статус задания "
                            "перед повторной попыткой."
                        )
                        state = "delivery_unconfirmed"
                else:
                    st.info("VK: это задание нельзя отправить в текущем статусе.")
                    state = "unsupported_status"
                bulk_results.append({"job_id": str(selected_id), "status": state})
            else:
                st.info(
                    f"{platform.upper()}: автоматическая отправка из общей кнопки пока не подключена."
                )
                bulk_results.append({"job_id": str(selected_id), "status": "unsupported"})
        st.session_state["publishing_bulk_last_results"] = bulk_results

    st.markdown("#### Групповые действия")
    st.caption(
        f"Выбрано записей: {len(selected_job_ids)}. "
        "Выбор действует для записей, показанных в текущем списке (до 100)."
    )
    if selected_job_ids:
        st.caption(
            "Instagram и Google Business Profile добавляются в календарь Metricool. "
            "VK и Telegram публикуются сразу после нажатия кнопки — даже если задание было "
            "создано с будущим временем. Для них выбранное время расписания не применяется."
        )
        if st.button(
            f"📤 Отправить все выбранные ({len(selected_job_ids)})",
            key="publishing_bulk_submit_button",
            type="primary",
        ):
            st.session_state["publishing_bulk_submit_ids"] = list(selected_job_ids)
            st.rerun()
        st.warning(
            "Будут удалены выбранные записи и их локальная история. "
            "Уже опубликованные сообщения в социальных сетях останутся."
        )
        if st.button(
            f"🗑 Удалить выбранные ({len(selected_job_ids)})",
            key="publishing_bulk_delete_button",
            type="primary",
        ):
            deleted_count = 0
            skipped_count = 0
            errors: list[str] = []
            for selected_id in selected_job_ids:
                try:
                    if delete_job(db_path, selected_id):
                        deleted_count += 1
                    else:
                        skipped_count += 1
                except ValueError as exc:
                    skipped_count += 1
                    errors.append(str(exc))
                st.session_state.pop(f"bulk_select_job_{selected_id}", None)
            st.success(f"Удалено записей: {deleted_count}.")
            if skipped_count:
                st.warning(f"Пропущено записей: {skipped_count}.")
            if errors:
                for error in errors[:5]:
                    st.caption(error)
            st.rerun()
    else:
        st.caption("Отметьте флажками нужные записи выше — тогда появится групповое удаление.")
