from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


@dataclass(frozen=True)
class SourceResult:
    source: str
    url: str
    fetched_at: datetime
    status: str
    payload: Any
    source_week: int | None = None
    reason: str | None = None

    @property
    def url_hash(self) -> str:
        return hashlib.sha256(self.url.encode()).hexdigest()


def utc_now() -> datetime:
    return datetime.now(UTC)


def ok_result(
    source: str,
    url: str,
    payload: Any,
    fetched_at: datetime | None = None,
    source_week: int | None = None,
) -> SourceResult:
    return SourceResult(
        source=source,
        url=url,
        fetched_at=fetched_at or utc_now(),
        status="ok",
        payload=payload,
        source_week=source_week,
    )


def error_result(
    source: str,
    url: str,
    reason: str,
    fetched_at: datetime | None = None,
    source_week: int | None = None,
) -> SourceResult:
    return SourceResult(
        source=source,
        url=url,
        fetched_at=fetched_at or utc_now(),
        status="error",
        payload=None,
        source_week=source_week,
        reason=reason,
    )
