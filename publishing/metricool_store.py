"""Encrypted Metricool OAuth persistence and duplicate-safe GBP schedule records."""
from __future__ import annotations

import json
import os
from typing import Any

from publishing.store import connect, get_database_provider


TOKEN_KEY = "publisher"


class MetricoolStoreError(RuntimeError):
    """Safe persistence error; never contains credentials."""


def _secret(name: str) -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    try:
        import streamlit as st
        return str(st.secrets.get(name, "")).strip()
    except Exception:
        return ""


def _cipher():
    key = _secret("METRICOOL_TOKEN_ENCRYPTION_KEY")
    if not key:
        return None
    try:
        from cryptography.fernet import Fernet
        return Fernet(key.encode("ascii"))
    except Exception:
        raise MetricoolStoreError("Ключ шифрования Metricool задан неверно.") from None


def is_persistent_token_storage_configured() -> bool:
    if get_database_provider() != "neon_postgresql":
        return False
    try:
        return _cipher() is not None
    except MetricoolStoreError:
        return False


def save_oauth_tokens(tokens: dict[str, Any]) -> bool:
    cipher = _cipher()
    if cipher is None or get_database_provider() != "neon_postgresql":
        return False
    if not tokens.get("access_token"):
        raise MetricoolStoreError("Metricool не вернул access token. Токены не сохранены.")
    encrypted = cipher.encrypt(
        json.dumps(tokens, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    with connect("unused") as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS publishing_metricool_tokens (
                token_key TEXT PRIMARY KEY,
                encrypted_payload TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        conn.execute(
            """INSERT INTO publishing_metricool_tokens (token_key, encrypted_payload, updated_at)
               VALUES (?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(token_key) DO UPDATE SET
                 encrypted_payload=excluded.encrypted_payload,
                 updated_at=CURRENT_TIMESTAMP""",
            (TOKEN_KEY, encrypted),
        )
    saved = load_oauth_tokens()
    if not saved or saved != tokens:
        raise MetricoolStoreError("Контрольное чтение токена Metricool из Neon не подтвердило сохранение.")
    return True


def load_oauth_tokens() -> dict[str, Any] | None:
    cipher = _cipher()
    if cipher is None or get_database_provider() != "neon_postgresql":
        return None
    with connect("unused") as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS publishing_metricool_tokens (
                token_key TEXT PRIMARY KEY,
                encrypted_payload TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        row = conn.execute(
            "SELECT encrypted_payload FROM publishing_metricool_tokens WHERE token_key=?",
            (TOKEN_KEY,),
        ).fetchone()
    if not row:
        return None
    try:
        payload = json.loads(cipher.decrypt(str(row["encrypted_payload"]).encode("ascii")).decode("utf-8"))
    except Exception:
        raise MetricoolStoreError("Не удалось расшифровать сохранённую авторизацию Metricool.") from None
    if not isinstance(payload, dict) or not payload.get("access_token"):
        raise MetricoolStoreError("Сохранённая авторизация Metricool имеет неверный формат.")
    return payload


def delete_oauth_tokens() -> None:
    if get_database_provider() != "neon_postgresql":
        return
    with connect("unused") as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS publishing_metricool_tokens (
                token_key TEXT PRIMARY KEY,
                encrypted_payload TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        conn.execute(
            "DELETE FROM publishing_metricool_tokens WHERE token_key=?",
            (TOKEN_KEY,),
        )



def save_oauth_pending(pending: dict[str, Any]) -> None:
    """Persist short-lived PKCE state outside Streamlit's browser session."""
    import hashlib
    import time

    if get_database_provider() != "neon_postgresql":
        raise MetricoolStoreError(
            "Для OAuth через внешний переход требуется постоянное хранилище Neon PostgreSQL."
        )
    cipher = _cipher()
    if cipher is None:
        raise MetricoolStoreError(
            "Для безопасного хранения PKCE требуется METRICOOL_TOKEN_ENCRYPTION_KEY."
        )
    state = str(pending.get("state") or "")
    required = ("client_id", "redirect_uri", "code_verifier", "created_at")
    if not state or any(not str(pending.get(key) or "") for key in required):
        raise MetricoolStoreError("Не удалось подготовить безопасный запрос OAuth Metricool.")
    try:
        created_at = int(pending["created_at"])
    except (TypeError, ValueError):
        raise MetricoolStoreError("Время запроса OAuth Metricool имеет неверный формат.") from None
    now = int(time.time())
    if created_at > now or now - created_at > 60:
        raise MetricoolStoreError("Запрос OAuth Metricool устарел. Начните подключение заново.")
    encrypted = cipher.encrypt(
        json.dumps(pending, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    with connect("unused") as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS publishing_metricool_oauth_pending (
                state_hash TEXT PRIMARY KEY,
                encrypted_payload TEXT NOT NULL,
                expires_at BIGINT NOT NULL,
                created_at BIGINT NOT NULL
            )"""
        )
        conn.execute(
            "DELETE FROM publishing_metricool_oauth_pending WHERE expires_at <= ?",
            (now,),
        )
        conn.execute(
            """INSERT INTO publishing_metricool_oauth_pending
               (state_hash, encrypted_payload, expires_at, created_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(state_hash) DO UPDATE SET
                 encrypted_payload=excluded.encrypted_payload,
                 expires_at=excluded.expires_at,
                 created_at=excluded.created_at""",
            (state_hash, encrypted, created_at + 600, created_at),
        )


def consume_oauth_pending(state: str) -> dict[str, Any] | None:
    """Atomically consume one unexpired PKCE request; a callback cannot be replayed."""
    import hashlib
    import time

    if not state or get_database_provider() != "neon_postgresql":
        return None
    cipher = _cipher()
    if cipher is None:
        raise MetricoolStoreError(
            "Для безопасного завершения OAuth требуется METRICOOL_TOKEN_ENCRYPTION_KEY."
        )
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    now = int(time.time())
    with connect("unused") as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS publishing_metricool_oauth_pending (
                state_hash TEXT PRIMARY KEY,
                encrypted_payload TEXT NOT NULL,
                expires_at BIGINT NOT NULL,
                created_at BIGINT NOT NULL
            )"""
        )
        row = conn.execute(
            """DELETE FROM publishing_metricool_oauth_pending
               WHERE state_hash=? AND expires_at > ?
               RETURNING encrypted_payload""",
            (state_hash, now),
        ).fetchone()
    if not row:
        return None
    try:
        payload = json.loads(
            cipher.decrypt(str(row["encrypted_payload"]).encode("ascii")).decode("utf-8")
        )
    except Exception:
        raise MetricoolStoreError("Не удалось проверить сохранённый запрос OAuth Metricool.") from None
    if not isinstance(payload, dict) or not payload.get("state"):
        raise MetricoolStoreError("Сохранённый запрос OAuth Metricool имеет неверный формат.")
    import secrets
    if not secrets.compare_digest(str(payload.get("state") or ""), state):
        raise MetricoolStoreError("Проверка state сохранённого запроса OAuth не пройдена.")
    try:
        created_at = int(payload.get("created_at") or 0)
    except (TypeError, ValueError):
        created_at = 0
    if not created_at or now - created_at > 600:
        return None
    return payload


def reserve_instagram_schedule(
    db_path: str,
    job_id: str,
    request_fingerprint: str,
    scheduled_at_utc: str,
) -> tuple[bool, dict[str, Any] | None]:
    """Reserve one Instagram Metricool write; uncertain submissions are never retried."""
    with connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS metricool_instagram_deliveries (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL,
                scheduled_at_utc TEXT NOT NULL,
                metricool_post_id TEXT,
                planner_url TEXT,
                safe_error_message TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        inserted = conn.execute(
            """INSERT INTO metricool_instagram_deliveries
               (job_id, status, request_fingerprint, scheduled_at_utc, updated_at)
               VALUES (?, 'submitting', ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(job_id) DO NOTHING""",
            (job_id, request_fingerprint, scheduled_at_utc),
        )
        if int(getattr(inserted, "rowcount", 0) or 0) == 1:
            return True, None
        existing = conn.execute(
            "SELECT * FROM metricool_instagram_deliveries WHERE job_id=?",
            (job_id,),
        ).fetchone()
        return False, dict(existing) if existing else None


def get_instagram_schedule(db_path: str, job_id: str) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS metricool_instagram_deliveries (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL,
                scheduled_at_utc TEXT NOT NULL,
                metricool_post_id TEXT,
                planner_url TEXT,
                safe_error_message TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        row = conn.execute(
            "SELECT * FROM metricool_instagram_deliveries WHERE job_id=?",
            (job_id,),
        ).fetchone()
    return dict(row) if row else None


def complete_instagram_schedule(
    db_path: str,
    job_id: str,
    *,
    metricool_post_id: str = "",
    planner_url: str = "",
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_instagram_deliveries
               SET status='scheduled', metricool_post_id=?, planner_url=?,
                   safe_error_message=NULL, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (metricool_post_id, planner_url, job_id),
        )


def mark_instagram_schedule_failed(db_path: str, job_id: str, safe_message: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_instagram_deliveries
               SET status='failed', safe_error_message=?, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (safe_message[:500], job_id),
        )


def mark_instagram_schedule_unknown(db_path: str, job_id: str, safe_message: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_instagram_deliveries
               SET status='unknown', safe_error_message=?, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (safe_message[:500], job_id),
        )


def reserve_gbp_schedule(
    db_path: str,
    job_id: str,
    request_fingerprint: str,
    scheduled_at_utc: str,
) -> tuple[bool, dict[str, Any] | None]:
    """Reserve a one-shot Metricool write; an uncertain result is never auto-retried."""
    with connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS metricool_gbp_deliveries (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL,
                scheduled_at_utc TEXT NOT NULL,
                metricool_post_id TEXT,
                planner_url TEXT,
                safe_error_message TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        inserted = conn.execute(
            """INSERT INTO metricool_gbp_deliveries
               (job_id, status, request_fingerprint, scheduled_at_utc, updated_at)
               VALUES (?, 'submitting', ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(job_id) DO NOTHING""",
            (job_id, request_fingerprint, scheduled_at_utc),
        )
        if int(getattr(inserted, "rowcount", 0) or 0) == 1:
            return True, None
        existing = conn.execute(
            "SELECT * FROM metricool_gbp_deliveries WHERE job_id=?",
            (job_id,),
        ).fetchone()
        return False, dict(existing) if existing else None


def get_gbp_schedule(db_path: str, job_id: str) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS metricool_gbp_deliveries (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL,
                scheduled_at_utc TEXT NOT NULL,
                metricool_post_id TEXT,
                planner_url TEXT,
                safe_error_message TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        row = conn.execute(
            "SELECT * FROM metricool_gbp_deliveries WHERE job_id=?",
            (job_id,),
        ).fetchone()
    return dict(row) if row else None


def complete_gbp_schedule(
    db_path: str,
    job_id: str,
    *,
    metricool_post_id: str = "",
    planner_url: str = "",
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_gbp_deliveries
               SET status='scheduled', metricool_post_id=?, planner_url=?,
                   safe_error_message=NULL, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (metricool_post_id, planner_url, job_id),
        )


def mark_gbp_schedule_failed(db_path: str, job_id: str, safe_message: str) -> None:
    """Record an explicit provider rejection separately from an uncertain result."""
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_gbp_deliveries
               SET status='failed', safe_error_message=?, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (safe_message[:500], job_id),
        )


def mark_gbp_schedule_unknown(db_path: str, job_id: str, safe_message: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_gbp_deliveries
               SET status='unknown', safe_error_message=?, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (safe_message[:500], job_id),
        )


def reserve_tiktok_schedule(
    db_path: str,
    job_id: str,
    request_fingerprint: str,
    scheduled_at_utc: str,
) -> tuple[bool, dict[str, Any] | None]:
    """Reserve one TikTok Metricool write; uncertain submissions are never retried."""
    with connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS metricool_tiktok_deliveries (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL,
                scheduled_at_utc TEXT NOT NULL,
                metricool_post_id TEXT,
                planner_url TEXT,
                safe_error_message TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        inserted = conn.execute(
            """INSERT INTO metricool_tiktok_deliveries
               (job_id, status, request_fingerprint, scheduled_at_utc, updated_at)
               VALUES (?, 'submitting', ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(job_id) DO NOTHING""",
            (job_id, request_fingerprint, scheduled_at_utc),
        )
        if int(getattr(inserted, "rowcount", 0) or 0) == 1:
            return True, None
        existing = conn.execute(
            "SELECT * FROM metricool_tiktok_deliveries WHERE job_id=?",
            (job_id,),
        ).fetchone()
        return False, dict(existing) if existing else None


def get_tiktok_schedule(db_path: str, job_id: str) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS metricool_tiktok_deliveries (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL,
                scheduled_at_utc TEXT NOT NULL,
                metricool_post_id TEXT,
                planner_url TEXT,
                safe_error_message TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        row = conn.execute(
            "SELECT * FROM metricool_tiktok_deliveries WHERE job_id=?",
            (job_id,),
        ).fetchone()
    return dict(row) if row else None


def complete_tiktok_schedule(
    db_path: str,
    job_id: str,
    *,
    metricool_post_id: str = "",
    planner_url: str = "",
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_tiktok_deliveries
               SET status='scheduled', metricool_post_id=?, planner_url=?,
                   safe_error_message=NULL, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (metricool_post_id, planner_url, job_id),
        )


def mark_tiktok_schedule_failed(db_path: str, job_id: str, safe_message: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_tiktok_deliveries
               SET status='failed', safe_error_message=?, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (safe_message[:500], job_id),
        )


def mark_tiktok_schedule_unknown(db_path: str, job_id: str, safe_message: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_tiktok_deliveries
               SET status='unknown', safe_error_message=?, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (safe_message[:500], job_id),
        )


def reserve_youtube_schedule(
    db_path: str, job_id: str, request_fingerprint: str, scheduled_at_utc: str,
) -> tuple[bool, dict[str, Any] | None]:
    """Reserve one YouTube Metricool write; uncertain submissions are never retried."""
    with connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS metricool_youtube_deliveries (
                job_id TEXT PRIMARY KEY, status TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL, scheduled_at_utc TEXT NOT NULL,
                metricool_post_id TEXT, planner_url TEXT, safe_error_message TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        inserted = conn.execute(
            """INSERT INTO metricool_youtube_deliveries
               (job_id, status, request_fingerprint, scheduled_at_utc, updated_at)
               VALUES (?, 'submitting', ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(job_id) DO NOTHING""",
            (job_id, request_fingerprint, scheduled_at_utc),
        )
        if int(getattr(inserted, "rowcount", 0) or 0) == 1:
            return True, None
        existing = conn.execute(
            "SELECT * FROM metricool_youtube_deliveries WHERE job_id=?", (job_id,),
        ).fetchone()
        return False, dict(existing) if existing else None


def get_youtube_schedule(db_path: str, job_id: str) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS metricool_youtube_deliveries (
                job_id TEXT PRIMARY KEY, status TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL, scheduled_at_utc TEXT NOT NULL,
                metricool_post_id TEXT, planner_url TEXT, safe_error_message TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        row = conn.execute(
            "SELECT * FROM metricool_youtube_deliveries WHERE job_id=?", (job_id,),
        ).fetchone()
    return dict(row) if row else None


def complete_youtube_schedule(
    db_path: str, job_id: str, *, metricool_post_id: str = "", planner_url: str = "",
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_youtube_deliveries
               SET status='scheduled', metricool_post_id=?, planner_url=?,
                   safe_error_message=NULL, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (metricool_post_id, planner_url, job_id),
        )


def mark_youtube_schedule_failed(db_path: str, job_id: str, safe_message: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_youtube_deliveries
               SET status='failed', safe_error_message=?, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (safe_message[:500], job_id),
        )


def mark_youtube_schedule_unknown(db_path: str, job_id: str, safe_message: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_youtube_deliveries
               SET status='unknown', safe_error_message=?, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (safe_message[:500], job_id),
        )
