"""Platform registry for AI MEDIA PRO Social Connector.

The registry is metadata and adapter discovery only: it does not schedule jobs,
store credentials, or publish content. Publishing remains the owner of the
queue, media snapshots, delivery history, and worker lifecycle.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

IntegrationMode = Literal["direct_publish", "connection_check_only", "manual_handoff", "planned"]


@dataclass(frozen=True)
class PlatformSpec:
    """A platform's verified implementation level in this repository."""

    platform_id: str
    name: str
    integration_mode: IntegrationMode
    capabilities: tuple[str, ...]
    note: str


class AdapterUnavailableError(RuntimeError):
    """Raised when a direct adapter has not been implemented for a platform."""


# IDs must match publishing.store.PLATFORMS. Do not label a platform as direct
# until an adapter has been implemented and its API permissions are verified.
_PLATFORM_SPECS: tuple[PlatformSpec, ...] = (
    PlatformSpec(
        platform_id="telegram",
        name="Telegram",
        integration_mode="direct_publish",
        capabilities=("connection_check", "text", "image", "video"),
        note=(
            "Используется существующий publishing.telegram; для отправки нужен "
            "отдельный Publishing-бот и явный запуск существующего worker."
        ),
    ),
    PlatformSpec(
        platform_id="vk",
        name="ВКонтакте",
        integration_mode="connection_check_only",
        capabilities=("connection_check", "vk_id_oauth_profile", "community_messages_receive_diagnostic", "prepare_content", "manual_publish"),
        note=(
            "Есть VK ID OAuth 2.1 + PKCE и read-only проверка профиля; доступ к личным сообщениям, "
            "публикация на личной стене, постоянный фоновый приём и автоответы не включены."
        ),
    ),
    PlatformSpec(
        platform_id="youtube",
        name="YouTube",
        integration_mode="manual_handoff",
        capabilities=("prepare_content", "manual_publish"),
        note="Прямое подключение и публикация через API ещё не реализованы.",
    ),
    PlatformSpec(
        platform_id="instagram",
        name="Instagram",
        integration_mode="manual_handoff",
        capabilities=("prepare_content", "manual_publish"),
        note="Прямой адаптер требует проверки типа аккаунта, прав и разрешений Meta.",
    ),
    PlatformSpec(
        platform_id="facebook",
        name="Facebook",
        integration_mode="manual_handoff",
        capabilities=("prepare_content", "manual_publish"),
        note="Прямой адаптер требует проверки Page-доступа и разрешений Meta.",
    ),
    PlatformSpec(
        platform_id="tiktok",
        name="TikTok",
        integration_mode="planned",
        capabilities=("prepare_content", "manual_publish"),
        note="API-публикация не подключена; доступность зависит от приложения и разрешений TikTok.",
    ),
    PlatformSpec(
        platform_id="google_business_profile",
        name="Google Business Profile",
        integration_mode="planned",
        capabilities=("prepare_content", "manual_publish"),
        note="Нужно отдельно проверить OAuth, API-доступ и права конкретной локации.",
    ),
    PlatformSpec(
        platform_id="yandex_maps",
        name="Яндекс Карты",
        integration_mode="planned",
        capabilities=("prepare_content", "manual_handoff"),
        note="Прямой API-адаптер не подтверждён и не реализован.",
    ),
    PlatformSpec(
        platform_id="max",
        name="MAX",
        integration_mode="planned",
        capabilities=("prepare_content", "manual_handoff"),
        note="Прямой API-адаптер не подключён.",
    ),
)

_PLATFORM_BY_ID = {item.platform_id: item for item in _PLATFORM_SPECS}


def list_platforms() -> list[dict[str, object]]:
    """Return platform metadata without credentials or private account data."""
    return [asdict(item) for item in _PLATFORM_SPECS]


def get_platform(platform_id: str) -> dict[str, object]:
    """Return one platform definition or raise ValueError for an unknown ID."""
    try:
        return asdict(_PLATFORM_BY_ID[platform_id])
    except KeyError as exc:
        raise ValueError(f"Неизвестная площадка: {platform_id}") from exc


def get_connection_state(platform_id: str) -> dict[str, object]:
    """Report configuration state without making a network request."""
    spec = _PLATFORM_BY_ID.get(platform_id)
    if spec is None:
        raise ValueError(f"Неизвестная площадка: {platform_id}")

    if platform_id == "telegram" and spec.integration_mode == "direct_publish":
        # Reuse the existing Publishing adapter and its dedicated secrets.
        from publishing.telegram import is_telegram_configured

        configured = bool(is_telegram_configured())
        return {
            "platform_id": platform_id,
            "status": "credentials_present_unverified" if configured else "not_configured",
            "credentials_present": configured,
            "verified": False,
            "network_checked": False,
        }

    if platform_id == "vk" and spec.integration_mode == "connection_check_only":
        from social_connector.vk import is_vk_configured

        configured = bool(is_vk_configured())
        return {
            "platform_id": platform_id,
            "status": "credentials_present_unverified" if configured else "not_configured",
            "credentials_present": configured,
            "verified": False,
            "network_checked": False,
        }

    status = "manual_handoff" if spec.integration_mode == "manual_handoff" else "adapter_not_implemented"
    return {
        "platform_id": platform_id,
        "status": status,
        "credentials_present": False,
        "verified": False,
        "network_checked": False,
    }


def verify_connection(platform_id: str) -> dict[str, object]:
    """Explicitly verify a supported connection; only Telegram and VK checks exist."""
    spec = _PLATFORM_BY_ID.get(platform_id)
    if spec is None:
        raise ValueError(f"Неизвестная площадка: {platform_id}")

    if platform_id == "telegram" and spec.integration_mode == "direct_publish":
        # This is an explicit read-only check; actual sends remain in Publishing worker.
        from publishing.telegram import verify_telegram_connection

        result = verify_telegram_connection()
        return {
            "platform_id": platform_id,
            "status": "verified",
            "verified": True,
            "network_checked": True,
            "details": result,
        }

    if platform_id == "vk" and spec.integration_mode == "connection_check_only":
        from social_connector.vk import verify_vk_connection

        result = verify_vk_connection()
        return {
            "platform_id": platform_id,
            "status": "verified",
            "verified": True,
            "network_checked": True,
            "can_publish": False,
            "details": result,
        }

    raise AdapterUnavailableError(
        f"Для площадки {spec.name} прямой адаптер ещё не реализован. "
        "Доступен только подготовленный ручной сценарий Publishing."
    )
