from __future__ import annotations

import csv
import io
from typing import Any

from ffkb.ingest.http import HttpClient, HttpError
from ffkb.ingest.providers import SourceResult, error_result, ok_result

NFLVERSE_TEAM_STATS = (
    "https://github.com/nflverse/nflverse-data/releases/download/"
    "stats_team/stats_team_week_{season}.csv"
)
NFLVERSE_TEAM_STATS_STAMP = (
    "https://github.com/nflverse/nflverse-data/releases/download/stats_team/timestamp.json"
)


def _float_zero(value: Any) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def parse_nflverse_team_stats(csv_text: str, season: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in csv.DictReader(io.StringIO(csv_text)):
        if row.get("season") != str(season) or row.get("season_type") != "REG":
            continue
        try:
            week = int(row["week"])
        except (KeyError, TypeError, ValueError):
            continue
        team = row.get("team")
        opponent = row.get("opponent_team")
        if not team or not opponent:
            continue
        game_id = row.get("game_id")
        rows.append(
            {
                "season": season,
                "week": week,
                "team": team,
                "opponent_team": opponent,
                "season_type": "REG",
                "game_id": game_id if game_id else None,
                "attempts": _float_zero(row.get("attempts")),
                "sacks_suffered": _float_zero(row.get("sacks_suffered")),
                "passing_epa": _float_zero(row.get("passing_epa")),
                "carries": _float_zero(row.get("carries")),
                "rushing_epa": _float_zero(row.get("rushing_epa")),
            }
        )
    return rows


def fetch_nflverse_team_stats(http: HttpClient, season: int, week: int) -> SourceResult:
    source = "team_stats"
    url = NFLVERSE_TEAM_STATS.format(season=season)
    try:
        stamp = http.get_json(NFLVERSE_TEAM_STATS_STAMP)
        csv_text = http.get_text(url)
    except HttpError as exc:
        return error_result(source, url, str(exc), source_week=week)
    parsed = parse_nflverse_team_stats(csv_text, season)
    return ok_result(
        source,
        url,
        {"season": season, "week": week, "stamp": stamp, "rows": parsed},
        source_week=week,
    )
