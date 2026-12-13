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


def mark_gbp_schedule_unknown(db_path: str, job_id: str, safe_message: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """UPDATE metricool_gbp_deliveries
               SET status='unknown', safe_error_message=?, updated_at=CURRENT_TIMESTAMP
               WHERE job_id=? AND status='submitting'""",
            (safe_message[:500], job_id),
        )
