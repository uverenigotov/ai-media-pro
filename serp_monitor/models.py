"""Normalized data models for search observations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

SourceKind = Literal["organic", "direct_ad", "manual_evidence"]


@dataclass(frozen=True)
class SearchObservation:
    query: str
    location: str
    source_kind: SourceKind
    observed_at: datetime
    provider: str
    position: int | None = None
    competitor_name: str | None = None
    target_url: str | None = None
    evidence_url: str | None = None
    is_our_business: bool = False
    notes: str | None = None

    def validate(self) -> None:
        if not self.query.strip() or not self.location.strip() or not self.provider.strip():
            raise ValueError("query, location and provider must not be empty")
        if self.position is not None and self.position < 1:
            raise ValueError("position must be a positive integer")
        if self.observed_at.tzinfo is None:
            raise ValueError("observed_at must be timezone-aware")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
