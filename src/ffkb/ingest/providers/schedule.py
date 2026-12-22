from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from ffkb.ingest.http import HttpClient, HttpError
from ffkb.ingest.providers import SourceResult, error_result, ok_result

EASTERN_TZ = ZoneInfo("America/New_York")

NFLVERSE_GAMES = "https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv"
NFLVERSE_STAMP = (
    "https://github.com/nflverse/nflverse-data/releases/download/schedules/timestamp.json"
)


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _nflverse_kickoff_utc(gameday: str | None, gametime: str | None) -> str | None:
    if not gameday:
        return None
    day_text = str(gameday).strip()
    if not day_text or day_text.upper() == "NA":
        return None
    time_text = str(gametime).strip() if gametime is not None else ""
    if not time_text or time_text.upper() == "NA":
        try:
            return datetime.fromisoformat(day_text).replace(tzinfo=UTC).isoformat()
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(f"{day_text}T{time_text}")
    except ValueError:
        return None
    localized = parsed.replace(tzinfo=EASTERN_TZ) if parsed.tzinfo is None else parsed
    return localized.astimezone(UTC).isoformat()


def parse_nflverse_games(csv_text: str, season: int) -> list[dict[str, Any]]:
    games: list[dict[str, Any]] = []
    for row in csv.DictReader(io.StringIO(csv_text)):
        if row.get("season") != str(season) or row.get("game_type") != "REG":
            continue
        try:
            week = int(row["week"])
        except (KeyError, ValueError):
            continue
        gameday = row.get("gameday")
        gametime = row.get("gametime")
        games.append(
            {
                "game_id": row.get("game_id"),
                "week": week,
                "gameday": gameday,
                "gametime": gametime,
                "kickoff_at": _nflverse_kickoff_utc(gameday, gametime),
                "home": row.get("home_team"),
                "away": row.get("away_team"),
                "status": row.get("status"),
                "spread_line": _float_or_none(row.get("spread_line")),
                "total_line": _float_or_none(row.get("total_line")),
            }
        )
    return games


def fetch_nflverse_schedule(http: HttpClient, season: int, week: int) -> SourceResult:
    source = "schedule"
    url = NFLVERSE_GAMES
    try:
        stamp = http.get_json(NFLVERSE_STAMP)
        csv_text = http.get_text(url)
    except HttpError as exc:
        return error_result(source, url, str(exc), source_week=week)
    all_games = parse_nflverse_games(csv_text, season)
    bye_teams = bye_teams_for_week(all_games, week)
    games = [game for game in all_games if game["week"] == week]
    return ok_result(
        source,
        url,
        {"season": season, "week": week, "stamp": stamp, "games": games, "bye_teams": bye_teams},
        source_week=week,
    )


def kickoff_datetime(game: dict[str, Any]) -> datetime | None:
    raw_kickoff = game.get("kickoff_at")
    if isinstance(raw_kickoff, str) and raw_kickoff.strip():
        text = raw_kickoff.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    gameday = game.get("gameday")
    gametime = game.get("gametime")
    if not gameday:
        return None
    day_text = str(gameday).strip()
    if not day_text or day_text.upper() == "NA":
        return None
    time_text = str(gametime).strip() if gametime is not None else ""
    try:
        if not time_text or time_text.upper() == "NA":
            parsed = datetime.fromisoformat(day_text)
        else:
            parsed = datetime.fromisoformat(f"{day_text}T{time_text}")
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def bye_teams_for_week(games: list[dict[str, Any]], week: int) -> list[str]:
    season_teams = {str(g["home"]) for g in games} | {str(g["away"]) for g in games}
    playing = {str(g["home"]) for g in games if int(g["week"]) == week} | {
        str(g["away"]) for g in games if int(g["week"]) == week
    }
    return sorted(season_teams - playing)
