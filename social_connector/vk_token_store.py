"""Encrypted persistent storage for VK ID refresh/access tokens.

Requires Neon PostgreSQL and SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY in Streamlit
Secrets or the environment. Tokens are encrypted before reaching the database.
"""
from __future__ import annotations

import json
import os
from typing import Any

from publishing.store import connect, get_database_provider
from social_connector.vk import VkAdapterError


TABLE_NAME = "social_connector_vk_tokens"


def _secret_value(name: str) -> str:
    """Read Streamlit Secrets first; use environment variables only as fallback."""
    try:
        import streamlit as st
        value = st.secrets.get(name)
        if value is not None:
            value = str(value).strip()
            if value:
                return value
    except Exception:
        pass
    return os.getenv(name, "").strip()


def _fernet():
    key = _secret_value("SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY")
    if not key:
        raise VkAdapterError(
            "Постоянное хранение VK пока не настроено: добавьте ключ шифрования "
            "SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY в Streamlit Secrets."
        )
    try:
        # Import lazily so read-only UI and smoke tests do not require the
        # optional crypto package merely to import the Publishing module.
        from cryptography.fernet import Fernet
        return Fernet(key.encode("ascii"))
    except ImportError as exc:
        raise VkAdapterError(
            "Для шифрования VK не установлен пакет cryptography. Проверьте requirements.txt."
        ) from exc
    except Exception as exc:
        raise VkAdapterError(
            "Ключ шифрования VK задан неверно. Создайте корректный Fernet key и обновите Secret."
        ) from exc


def is_vk_token_persistence_configured() -> bool:
    return get_database_provider() == "neon_postgresql" and bool(
        _secret_value("SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY")
    )


def _ensure_table() -> None:
    if get_database_provider() != "neon_postgresql":
        raise VkAdapterError(
            "Для постоянного хранения VK требуется подключённая база Neon PostgreSQL. "
            "Локальная SQLite на Streamlit не используется для хранения токенов."
        )
    with connect("unused") as conn:
        conn.execute(
            f"""CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
                account_id TEXT PRIMARY KEY,
                encrypted_payload TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )


def save_vk_tokens(account_id: str, tokens: dict[str, Any], profile: dict[str, Any]) -> None:
    if not account_id or str(profile.get("account_id") or "") != str(account_id):
        raise VkAdapterError("Не совпадает ID профиля VK. Токены не сохранены.")
    if not tokens.get("access_token") or not tokens.get("refresh_token"):
        raise VkAdapterError("VK не вернул полную пару токенов. Сохранение отменено.")
    cipher = _fernet()
    _ensure_table()
    payload = json.dumps(
        {"tokens": tokens, "profile": profile},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    encrypted = cipher.encrypt(payload).decode("ascii")
    with connect("unused") as conn:
        conn.execute(
            f"""INSERT INTO {TABLE_NAME} (account_id, encrypted_payload, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(account_id) DO UPDATE SET
                    encrypted_payload=excluded.encrypted_payload,
                    updated_at=CURRENT_TIMESTAMP""",
            (str(account_id), encrypted),
        )

    # Read the row back through the normal decrypt/validation path. A successful
    # INSERT alone is not enough to label the session as durably stored.
    persisted = load_vk_tokens(str(account_id))
    if not persisted or persisted[0] != tokens or persisted[1] != profile:
        raise VkAdapterError(
            "VK токены записаны, но контрольное чтение из Neon не подтвердило сохранение."
        )


def load_vk_tokens(account_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    if not is_vk_token_persistence_configured():
        return None
    cipher = _fernet()
    _ensure_table()
    with connect("unused") as conn:
        row = conn.execute(
            f"SELECT encrypted_payload FROM {TABLE_NAME} WHERE account_id=?",
            (str(account_id),),
        ).fetchone()
    if not row:
        return None
    try:
        from cryptography.fernet import InvalidToken
        payload = json.loads(cipher.decrypt(str(row["encrypted_payload"]).encode("ascii")))
        tokens = payload.get("tokens")
        profile = payload.get("profile")
        if not isinstance(tokens, dict) or not isinstance(profile, dict):
            raise ValueError("invalid payload")
        if str(profile.get("account_id") or "") != str(account_id):
            raise ValueError("account mismatch")
        return tokens, profile
    except (InvalidToken, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise VkAdapterError(
            "Не удалось расшифровать сохранённую сессию VK. Проверьте прежний ключ шифрования."
        ) from exc



API_TABLE_NAME = "social_connector_vk_api_user_tokens"


def _ensure_api_table() -> None:
    if get_database_provider() != "neon_postgresql":
        raise VkAdapterError(
            "Для постоянного хранения пользовательского VK API-токена требуется Neon PostgreSQL."
        )
    with connect("unused") as conn:
        conn.execute(
            f"""CREATE TABLE IF NOT EXISTS {API_TABLE_NAME} (
                account_id TEXT PRIMARY KEY,
                encrypted_payload TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )


def save_vk_api_user_tokens(account_id: str, tokens: dict[str, Any], profile: dict[str, Any]) -> None:
    if not account_id or str(profile.get("account_id") or "") != str(account_id):
        raise VkAdapterError("Не совпадает ID профиля VK API. Токен не сохранён.")
    if not tokens.get("access_token") or str(tokens.get("user_id") or "") != str(account_id):
        raise VkAdapterError("VK API не вернул токен подтверждённого пользователя.")
    cipher = _fernet()
    _ensure_api_table()
    payload = json.dumps(
        {"tokens": tokens, "profile": profile},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    encrypted = cipher.encrypt(payload).decode("ascii")
    with connect("unused") as conn:
        conn.execute(
            f"""INSERT INTO {API_TABLE_NAME} (account_id, encrypted_payload, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(account_id) DO UPDATE SET
                    encrypted_payload=excluded.encrypted_payload,
                    updated_at=CURRENT_TIMESTAMP""",
            (str(account_id), encrypted),
        )
    persisted = load_vk_api_user_tokens(str(account_id))
    if not persisted or persisted[0] != tokens or persisted[1] != profile:
        raise VkAdapterError("Контрольное чтение пользовательского VK API-токена из Neon не прошло.")


def load_vk_api_user_tokens(account_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    if get_database_provider() != "neon_postgresql" or not _secret_value("SOCIAL_CONNECTOR_VK_TOKEN_ENCRYPTION_KEY"):
        return None
    cipher = _fernet()
    _ensure_api_table()
    with connect("unused") as conn:
        row = conn.execute(
            f"SELECT encrypted_payload FROM {API_TABLE_NAME} WHERE account_id=?",
            (str(account_id),),
        ).fetchone()
    if not row:
        return None
    try:
        from cryptography.fernet import InvalidToken
        payload = json.loads(cipher.decrypt(str(row["encrypted_payload"]).encode("ascii")))
        tokens = payload.get("tokens")
        profile = payload.get("profile")
        if not isinstance(tokens, dict) or not isinstance(profile, dict):
            raise ValueError("invalid payload")
        if str(profile.get("account_id") or "") != str(account_id):
            raise ValueError("account mismatch")
        if not tokens.get("access_token") or str(tokens.get("user_id") or "") != str(account_id):
            raise ValueError("token account mismatch")
        return tokens, profile
    except (InvalidToken, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise VkAdapterError(
            "Не удалось расшифровать пользовательский VK API-токен. Проверьте прежний ключ шифрования."
        ) from exc


def delete_vk_api_user_tokens(account_id: str) -> None:
    if get_database_provider() != "neon_postgresql":
        return
    _ensure_api_table()
    with connect("unused") as conn:
        conn.execute(
            f"DELETE FROM {API_TABLE_NAME} WHERE account_id=?",
            (str(account_id),),
        )


def delete_vk_tokens(account_id: str) -> None:
    if get_database_provider() != "neon_postgresql":
        return
    _ensure_table()
    with connect("unused") as conn:
        conn.execute(
            f"DELETE FROM {TABLE_NAME} WHERE account_id=?",
            (str(account_id),),
        )
