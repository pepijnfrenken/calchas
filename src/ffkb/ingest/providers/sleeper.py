from __future__ import annotations

from ffkb.ingest.http import HttpClient, HttpError
from ffkb.ingest.providers import SourceResult, error_result, ok_result

BASE = "https://api.sleeper.app/v1"
PROJECTIONS_BASE = "https://api.sleeper.com"


def _get(
    http: HttpClient,
    source: str,
    url: str,
    source_week: int | None = None,
) -> SourceResult:
    try:
        payload = http.get_json(url)
    except HttpError as exc:
        return error_result(source, url, str(exc), source_week=source_week)
    return ok_result(source, url, payload, source_week=source_week)


def fetch_state(http: HttpClient) -> SourceResult:
    return _get(http, "sleeper_state", f"{BASE}/state/nfl")


def fetch_league(http: HttpClient, league_id: str) -> SourceResult:
    return _get(http, "sleeper_league", f"{BASE}/league/{league_id}")


def fetch_users(http: HttpClient, league_id: str) -> SourceResult:
    return _get(http, "sleeper_users", f"{BASE}/league/{league_id}/users")


def fetch_rosters(http: HttpClient, league_id: str) -> SourceResult:
    return _get(http, "sleeper_rosters", f"{BASE}/league/{league_id}/rosters")


def fetch_matchups(http: HttpClient, league_id: str, week: int) -> SourceResult:
    return _get(
        http,
        "sleeper_matchups",
        f"{BASE}/league/{league_id}/matchups/{week}",
        source_week=week,
    )


def fetch_transactions(http: HttpClient, league_id: str, week: int) -> SourceResult:
    return _get(
        http,
        "sleeper_transactions",
        f"{BASE}/league/{league_id}/transactions/{week}",
        source_week=week,
    )


def fetch_players(http: HttpClient) -> SourceResult:
    return _get(http, "sleeper_players", f"{BASE}/players/nfl")


def fetch_weekly_projections(http: HttpClient, season: int, week: int) -> SourceResult:
    return _get(
        http,
        "sleeper_projections",
        f"{PROJECTIONS_BASE}/projections/nfl/{season}/{week}?season_type=regular",
        source_week=week,
    )


def fetch_trending(http: HttpClient, direction: str = "add") -> SourceResult:
    return _get(
        http,
        f"sleeper_trending_{direction}",
        f"{BASE}/players/nfl/trending/{direction}?lookback_hours=72&limit=40",
    )


def fetch_player_news(http: HttpClient, player_id: str) -> SourceResult:
    return _get(
        http,
        f"sleeper_news_{player_id}",
        f"{PROJECTIONS_BASE}/players/nfl/{player_id}/news",
    )


def fetch_weekly_stats(http: HttpClient, season: int, week: int) -> SourceResult:
    return _get(
        http,
        "sleeper_stats",
        f"{PROJECTIONS_BASE}/stats/nfl/{season}/{week}?season_type=regular",
        source_week=week,
    )
