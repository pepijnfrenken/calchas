from __future__ import annotations

from typing import Any

import httpx
import pytest

from ffkb.ingest.http import HttpError, HttpxClient


def make_client(
    statuses: list[int], body: dict[str, Any] | None = None
) -> tuple[HttpxClient, dict[str, int]]:
    calls = {"count": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        status = statuses[min(calls["count"], len(statuses) - 1)]
        calls["count"] += 1
        if status >= 400:
            return httpx.Response(status, json={"error": "fail"})
        return httpx.Response(status, json=body or {"ok": True})

    transport = httpx.MockTransport(handler)
    inner = httpx.Client(transport=transport)
    client = HttpxClient(attempts=3, backoff_base=0.0, client=inner)
    return client, calls


def test_get_json_retries_then_succeeds() -> None:
    client, calls = make_client([500, 503, 200], {"ok": True})
    payload = client.get_json("https://example.test/data")
    assert payload == {"ok": True}
    assert calls["count"] == 3


def test_get_text_raises_after_attempts() -> None:
    client, calls = make_client([500], None)
    with pytest.raises(HttpError):
        client.get_text("https://example.test/data")
    assert calls["count"] == 3


def test_headers_include_browser_user_agent() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.headers))
        return httpx.Response(200, json={"ok": True})

    client = HttpxClient(client=httpx.Client(transport=httpx.MockTransport(handler)))
    client.get_json("https://example.test/data", headers={"X-Test": "1"})
    assert "Mozilla/5.0" in seen.get("user-agent", "")
    assert seen.get("x-test") == "1"


def test_existing_query_string_is_preserved_without_params() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    client = HttpxClient(client=httpx.Client(transport=httpx.MockTransport(handler)))
    client.get_json("https://example.test/data?season_type=regular")
    assert seen == ["https://example.test/data?season_type=regular"]


def test_http_error_redacts_api_key_query_param() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, request=request)

    client = HttpxClient(
        attempts=1,
        backoff_base=0.0,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(HttpError) as exc_info:
        client.get_json(
            "https://api.the-odds-api.com/v4/sports/nfl/odds",
            params={"apiKey": "super-secret-token", "regions": "us"},
        )
    message = str(exc_info.value)
    assert "super-secret-token" not in message
    assert "REDACTED" in message
