"""AI MEDIA PRO Social Connector foundation.

This package discovers available platform adapters and reports connection state.
It deliberately reuses Publishing's queue and Telegram adapter.
"""

from .registry import (
    AdapterUnavailableError,
    get_connection_state,
    get_platform,
    list_platforms,
    verify_connection,
)
from .vk import VkAdapterError

__all__ = [
    "AdapterUnavailableError",
    "VkAdapterError",
    "get_connection_state",
    "get_platform",
    "list_platforms",
    "verify_connection",
]

__version__ = "0.1.0"
