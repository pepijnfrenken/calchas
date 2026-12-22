from __future__ import annotations

from typing import Any

from ffkb.ingest.http import HttpClient, HttpError
from ffkb.ingest.providers import SourceResult, error_result, ok_result
from ffkb.ingest.providers.sleeper import fetch_weekly_stats

STATS_URL = "https://api.sleeper.com/stats/nfl"


def fetch_week_stat_lines(http: HttpClient, season: int, week: int) -> SourceResult:
    return fetch_weekly_stats(http, season, week)


def extract_actual_points(
    stats_payload: list[dict[str, Any]],
    scorer: Any,
) -> dict[str, float]:
    points: dict[str, float] = {}
    for row in stats_payload:
        if not isinstance(row, dict):
            continue
        player_id = row.get("player_id")
        stats = row.get("stats")
        if player_id is None or not isinstance(stats, dict):
            continue
        if not stats.get("gp"):
            continue
        points[str(player_id)] = float(scorer(stats))
    return points


def fetch_historical_stats(http: HttpClient, season: int, week: int) -> SourceResult:
    url = f"{STATS_URL}/{season}/{week}?season_type=regular"
    try:
        payload = http.get_json(url)
    except HttpError as exc:
        return error_result("historical_stats", url, str(exc), source_week=week)
    return ok_result("historical_stats", url, payload, source_week=week)
