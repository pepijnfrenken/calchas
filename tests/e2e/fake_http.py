from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ffkb.ingest.http import HttpClient, HttpError


class ReplayHttpClient(HttpClient):
    def __init__(
        self,
        json_routes: list[tuple[str, Any]] | None = None,
        text_routes: list[tuple[str, str]] | None = None,
        error_routes: dict[str, str] | None = None,
    ) -> None:
        self.json_routes = json_routes or []
        self.text_routes = text_routes or []
        self.error_routes = error_routes or {}
        self.calls: list[
            tuple[
                str,
                str,
                Mapping[str, str | int | float] | None,
                Mapping[str, str] | None,
            ]
        ] = []

    def _check_error(self, url: str) -> None:
        for key, reason in self.error_routes.items():
            if key in url:
                raise HttpError(reason)

    def get_json(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        self.calls.append(("GET", url, params, headers))
        self._check_error(url)
        for key, payload in self.json_routes:
            if key in url:
                return payload
        raise HttpError(f"unexpected URL {url}")

    def get_text(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> str:
        self.calls.append(("GET", url, params, headers))
        self._check_error(url)
        for key, payload in self.text_routes:
            if key in url:
                return payload
        raise HttpError(f"unexpected URL {url}")
