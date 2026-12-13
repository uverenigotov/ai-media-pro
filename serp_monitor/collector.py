"""Provider contract. No scraping or network requests are implemented."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable

from .models import SearchObservation


class CollectorNotConfigured(RuntimeError):
    """No approved SERP data source has been configured."""


class BaseCollector(ABC):
    provider_name: str

    @abstractmethod
    def collect(self, queries: Iterable[str], location: str) -> list[SearchObservation]:
        """Collect real observations from an approved source."""
        raise NotImplementedError


class UnconfiguredCollector(BaseCollector):
    provider_name = "unconfigured"

    def collect(self, queries: Iterable[str], location: str) -> list[SearchObservation]:
        raise CollectorNotConfigured(
            "No approved SERP source is configured. No search requests were sent."
        )
