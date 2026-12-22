from __future__ import annotations

import re
import time
from collections.abc import Mapping
from typing import Any, Protocol

import httpx

REDACT_QUERY_RE = re.compile(r"([?&](?:apiKey|api_key|token|key)=)[^&\s'\"]+", re.IGNORECASE)


def _redact_url(text: str) -> str:
    return REDACT_QUERY_RE.sub(r"\1REDACTED", text)


BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


class HttpError(RuntimeError):
    pass


class HttpClient(Protocol):
    def get_json(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any: ...

    def get_text(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> str: ...


class HttpxClient:
    def __init__(
        self,
        timeout: float = 20.0,
        attempts: int = 3,
        backoff_base: float = 0.5,
        client: httpx.Client | None = None,
    ) -> None:
        self.timeout = timeout
        self.attempts = attempts
        self.backoff_base = backoff_base
        self.client = client or httpx.Client(
            headers={"User-Agent": BROWSER_UA}, follow_redirects=True
        )

    def _headers(self, headers: Mapping[str, str] | None) -> dict[str, str]:
        merged = {"User-Agent": BROWSER_UA}
        if headers:
            merged.update(dict(headers))
        return merged

    def _request(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None,
        headers: Mapping[str, str] | None,
        timeout: float | None,
    ) -> httpx.Response:
        last_error: str = "unknown"
        for attempt in range(self.attempts):
            try:
                response = self.client.get(
                    url,
                    params=dict(params) if params else None,
                    headers=self._headers(headers),
                    timeout=timeout or self.timeout,
                )
                response.raise_for_status()
                return response
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                last_error = _redact_url(f"{type(exc).__name__}: {exc}")
                if attempt + 1 < self.attempts:
                    time.sleep(min(self.backoff_base * (2**attempt), 4.0))
        raise HttpError(
            f"request failed after {self.attempts} attempts: {_redact_url(url)}: {last_error}"
        )

    def get_json(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        response = self._request(url, params, headers, timeout)
        try:
            return response.json()
        except ValueError as exc:
            raise HttpError(f"invalid json from {_redact_url(url)}: {exc}") from exc

    def get_text(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> str:
        return self._request(url, params, headers, timeout).text
