from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from typing import Any

from ffkb.ingest.http import HttpClient, HttpError
from ffkb.ingest.providers import SourceResult, error_result, ok_result

ACTION_NETWORK_URL = "https://api.actionnetwork.com/web/v1/scoreboard/nfl"
ESPN_SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
ODDS_API_URL = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds"
BOVADA_URL = (
    "https://www.bovada.lv/services/sports/event/coupon/events/A/description"
    "/football/nfl?marketFilterId=def&preMatchOnly=true&lang=en"
)

TEAM_PAIRS = [
    ("ARI", "Arizona Cardinals"),
    ("ATL", "Atlanta Falcons"),
    ("BAL", "Baltimore Ravens"),
    ("BUF", "Buffalo Bills"),
    ("CAR", "Carolina Panthers"),
    ("CHI", "Chicago Bears"),
    ("CIN", "Cincinnati Bengals"),
    ("CLE", "Cleveland Browns"),
    ("DAL", "Dallas Cowboys"),
    ("DEN", "Denver Broncos"),
    ("DET", "Detroit Lions"),
    ("GB", "Green Bay Packers"),
    ("HOU", "Houston Texans"),
    ("IND", "Indianapolis Colts"),
    ("JAX", "Jacksonville Jaguars"),
    ("KC", "Kansas City Chiefs"),
    ("LV", "Las Vegas Raiders"),
    ("LAC", "Los Angeles Chargers"),
    ("LAR", "Los Angeles Rams"),
    ("MIA", "Miami Dolphins"),
    ("MIN", "Minnesota Vikings"),
    ("NE", "New England Patriots"),
    ("NO", "New Orleans Saints"),
    ("NYG", "New York Giants"),
    ("NYJ", "New York Jets"),
    ("PHI", "Philadelphia Eagles"),
    ("PIT", "Pittsburgh Steelers"),
    ("SEA", "Seattle Seahawks"),
    ("SF", "San Francisco 49ers"),
    ("TB", "Tampa Bay Buccaneers"),
    ("TEN", "Tennessee Titans"),
    ("WAS", "Washington Commanders"),
]
ALIASES = {"LVR": "LV", "LA": "LAR", "WSH": "WAS", "JAC": "JAX", "ARZ": "ARI", "BLT": "BAL"}
ABBR_SET = {abbr for abbr, _ in TEAM_PAIRS}
TEAM_LOOKUP: dict[str, str] = {}
CITY_COUNTS: dict[str, int] = {}
for _abbr, _name in TEAM_PAIRS:
    city = " ".join(_name.split()[:-1]).lower()
    CITY_COUNTS[city] = CITY_COUNTS.get(city, 0) + 1
for _abbr, _name in TEAM_PAIRS:
    TEAM_LOOKUP[_abbr.lower()] = _abbr
    TEAM_LOOKUP[_name.lower()] = _abbr
    TEAM_LOOKUP[_name.split()[-1].lower()] = _abbr
    city = " ".join(_name.split()[:-1]).lower()
    if CITY_COUNTS.get(city) == 1:
        TEAM_LOOKUP[city] = _abbr


def team_abbr(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = str(value).strip()
    upper = cleaned.upper()
    if upper in ABBR_SET:
        return upper
    if upper in ALIASES:
        return ALIASES[upper]
    lookup = TEAM_LOOKUP.get(cleaned.lower())
    if lookup:
        return lookup
    for key in sorted((k for k in TEAM_LOOKUP if len(k) >= 4), key=len, reverse=True):
        if key in cleaned.lower():
            return TEAM_LOOKUP[key]
    return cleaned[:3].upper()


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        stamp = float(value)
        if stamp > 1e12:
            stamp /= 1000.0
        return datetime.fromtimestamp(stamp, tz=UTC)
    if isinstance(value, str) and value:
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def _implied(total: float | None, spread_home: float | None) -> tuple[float | None, float | None]:
    if total is None or spread_home is None:
        return None, None
    return round(total / 2 - spread_home / 2, 2), round(total / 2 + spread_home / 2, 2)


def _line(
    *,
    source: str,
    bookmaker: str,
    home: str | None,
    away: str | None,
    week: int | None,
    game_id: str | None = None,
    spread_home: float | None = None,
    spread_away: float | None = None,
    total: float | None = None,
    home_implied: float | None = None,
    away_implied: float | None = None,
    moneyline_home: float | None = None,
    moneyline_away: float | None = None,
    updated_at: datetime | None = None,
) -> dict[str, Any] | None:
    home_abbr = team_abbr(home)
    away_abbr = team_abbr(away)
    if not home_abbr or not away_abbr:
        return None
    calculated_home, calculated_away = _implied(total, spread_home)
    return {
        "source": source,
        "bookmaker": bookmaker,
        "game_id": str(game_id) if game_id is not None else None,
        "week": week,
        "home": home_abbr,
        "away": away_abbr,
        "spread_home": spread_home,
        "spread_away": spread_away,
        "total": total,
        "home_implied": home_implied if home_implied is not None else calculated_home,
        "away_implied": away_implied if away_implied is not None else calculated_away,
        "moneyline_home": moneyline_home,
        "moneyline_away": moneyline_away,
        "updated_at": updated_at,
    }


def fetch_actionnetwork_odds(http: HttpClient, season: int, week: int) -> SourceResult:
    source = "bookmakers_actionnetwork"
    try:
        payload = http.get_json(
            ACTION_NETWORK_URL,
            params={"week": week, "season": season, "bookIds": "15,30"},
        )
    except HttpError as exc:
        return error_result(source, ACTION_NETWORK_URL, str(exc), source_week=week)
    lines: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        for game in payload.get("games") or []:
            if not isinstance(game, dict) or game.get("league_name") not in (None, "nfl"):
                continue
            teams = {
                team.get("id"): team for team in game.get("teams") or [] if isinstance(team, dict)
            }
            away = (teams.get(game.get("away_team_id")) or {}).get("abbr")
            home = (teams.get(game.get("home_team_id")) or {}).get("abbr")
            for odds in game.get("odds") or []:
                if not isinstance(odds, dict) or odds.get("type") not in (None, "game"):
                    continue
                bookmaker = str(
                    odds.get("bookmaker")
                    or odds.get("book")
                    or f"actionnetwork:{odds.get('book_id')}"
                )
                line = _line(
                    source="actionnetwork",
                    bookmaker=bookmaker,
                    home=home,
                    away=away,
                    week=week,
                    game_id=game.get("id"),
                    spread_home=_number(odds.get("spread_home")),
                    spread_away=_number(odds.get("spread_away")),
                    total=_number(odds.get("total")),
                    home_implied=_number(odds.get("home_total")),
                    away_implied=_number(odds.get("away_total")),
                    moneyline_home=_number(odds.get("ml_home")),
                    moneyline_away=_number(odds.get("ml_away")),
                    updated_at=_parse_time(odds.get("inserted")),
                )
                if line is not None:
                    lines.append(line)
    return ok_result(
        source,
        ACTION_NETWORK_URL,
        {"week": week, "season": season, "lines": lines, "count": len(lines)},
        source_week=week,
    )


def _espn_spread_home(details: Any, spread: Any, home: str, away: str) -> float | None:
    spread_value = _number(spread)
    if isinstance(details, str):
        match = re.match(r"([A-Z]{2,3})\s+([+-]?\d+(?:\.\d+)?)", details.strip())
        if match:
            team = team_abbr(match.group(1))
            line = _number(match.group(2))
            if line is not None:
                magnitude = abs(line)
                if team == home:
                    return -magnitude
                if team == away:
                    return magnitude
    return spread_value


def fetch_espn_odds(http: HttpClient, season: int, week: int) -> SourceResult:
    source = "bookmakers_espn"
    try:
        payload = http.get_json(
            ESPN_SCOREBOARD_URL,
            params={"seasontype": 2, "week": week, "dates": season},
        )
    except HttpError as exc:
        return error_result(source, ESPN_SCOREBOARD_URL, str(exc), source_week=week)
    lines: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        for event in payload.get("events") or []:
            if not isinstance(event, dict):
                continue
            competitions = event.get("competitions") or []
            if not competitions:
                continue
            competition = competitions[0]
            competitors = competition.get("competitors") or []
            home = None
            away = None
            for competitor in competitors:
                if not isinstance(competitor, dict):
                    continue
                team = competitor.get("team") or {}
                if competitor.get("homeAway") == "home":
                    home = team.get("abbreviation")
                elif competitor.get("homeAway") == "away":
                    away = team.get("abbreviation")
            for odds in competition.get("odds") or []:
                if not isinstance(odds, dict):
                    continue
                provider = (odds.get("provider") or {}).get("name") or "ESPN"
                spread_home = _espn_spread_home(
                    odds.get("details"),
                    odds.get("spread"),
                    str(home or ""),
                    str(away or ""),
                )
                spread_away = None
                if spread_home is not None:
                    spread_away = abs(spread_home) if spread_home < 0 else -abs(spread_home)
                line = _line(
                    source="espn",
                    bookmaker=str(provider),
                    home=home,
                    away=away,
                    week=week,
                    game_id=event.get("id"),
                    spread_home=spread_home,
                    spread_away=spread_away,
                    total=_number(odds.get("overUnder")),
                    moneyline_home=_number((odds.get("homeTeamOdds") or {}).get("moneyLine")),
                    moneyline_away=_number((odds.get("awayTeamOdds") or {}).get("moneyLine")),
                    updated_at=_parse_time(odds.get("lastUpdate") or odds.get("updatedAt")),
                )
                if line is not None:
                    lines.append(line)
    return ok_result(
        source,
        ESPN_SCOREBOARD_URL,
        {"week": week, "season": season, "lines": lines, "count": len(lines)},
        source_week=week,
    )


def fetch_odds_api(http: HttpClient, season: int, week: int) -> SourceResult:
    source = "bookmakers_odds_api"
    api_key = os.environ.get("ODDS_API_KEY")
    if not api_key:
        return error_result(
            source, ODDS_API_URL, "missing_credential:ODDS_API_KEY", source_week=week
        )
    try:
        payload = http.get_json(
            ODDS_API_URL,
            params={
                "apiKey": api_key,
                "regions": "us",
                "markets": "spreads,totals,h2h",
                "oddsFormat": "american",
            },
        )
    except HttpError as exc:
        return error_result(source, ODDS_API_URL, str(exc), source_week=week)
    lines: list[dict[str, Any]] = []
    if isinstance(payload, list):
        for game in payload:
            if not isinstance(game, dict):
                continue
            home_name = game.get("home_team")
            away_name = game.get("away_team")
            home = team_abbr(home_name)
            away = team_abbr(away_name)
            for book in game.get("bookmakers") or []:
                if not isinstance(book, dict):
                    continue
                spread_home = None
                spread_away = None
                total = None
                moneyline_home = None
                moneyline_away = None
                for market in book.get("markets") or []:
                    if not isinstance(market, dict):
                        continue
                    key = market.get("key")
                    outcomes = market.get("outcomes") or []
                    if key == "totals":
                        for outcome in outcomes:
                            if isinstance(outcome, dict) and outcome.get("name") == "Over":
                                total = _number(outcome.get("point"))
                    elif key == "spreads":
                        for outcome in outcomes:
                            if not isinstance(outcome, dict):
                                continue
                            name = team_abbr(outcome.get("name"))
                            if name == home:
                                spread_home = _number(outcome.get("point"))
                            elif name == away:
                                spread_away = _number(outcome.get("point"))
                    elif key == "h2h":
                        for outcome in outcomes:
                            if not isinstance(outcome, dict):
                                continue
                            name = team_abbr(outcome.get("name"))
                            if name == home:
                                moneyline_home = _number(outcome.get("price"))
                            elif name == away:
                                moneyline_away = _number(outcome.get("price"))
                line = _line(
                    source="odds_api",
                    bookmaker=str(book.get("title") or book.get("key") or "unknown"),
                    home=home,
                    away=away,
                    week=week,
                    game_id=game.get("id"),
                    spread_home=spread_home,
                    spread_away=spread_away,
                    total=total,
                    moneyline_home=moneyline_home,
                    moneyline_away=moneyline_away,
                    updated_at=_parse_time(book.get("last_update")),
                )
                if line is not None:
                    lines.append(line)
    return ok_result(
        source,
        ODDS_API_URL,
        {"week": week, "season": season, "lines": lines, "count": len(lines)},
        source_week=week,
    )


def fetch_bovada_odds(http: HttpClient, week: int | None = None) -> SourceResult:
    source = "bookmakers_bovada"
    try:
        payload = http.get_json(BOVADA_URL)
    except HttpError as exc:
        return error_result(source, BOVADA_URL, str(exc), source_week=week)
    lines: list[dict[str, Any]] = []
    if isinstance(payload, list):
        for group in payload:
            if not isinstance(group, dict):
                continue
            for event in group.get("events") or []:
                if not isinstance(event, dict):
                    continue
                description = str(event.get("description") or "")
                if " @ " not in description:
                    continue
                away_name, home_name = [part.strip() for part in description.split(" @ ", 1)]
                spread_home = None
                spread_away = None
                total = None
                moneyline_home = None
                moneyline_away = None
                for display_group in event.get("displayGroups") or []:
                    if not isinstance(display_group, dict):
                        continue
                    for market in display_group.get("markets") or []:
                        if not isinstance(market, dict):
                            continue
                        market_desc = market.get("description")
                        outcomes = market.get("outcomes") or []
                        if market_desc == "Total":
                            for outcome in outcomes:
                                if (
                                    isinstance(outcome, dict)
                                    and outcome.get("description") == "Over"
                                ):
                                    total = _number((outcome.get("price") or {}).get("handicap"))
                        elif market_desc == "Point Spread":
                            for outcome in outcomes:
                                if not isinstance(outcome, dict):
                                    continue
                                handicap = _number((outcome.get("price") or {}).get("handicap"))
                                if outcome.get("description") == home_name:
                                    spread_home = handicap
                                elif outcome.get("description") == away_name:
                                    spread_away = handicap
                        elif market_desc == "Moneyline":
                            for outcome in outcomes:
                                if not isinstance(outcome, dict):
                                    continue
                                price_obj = outcome.get("price") or {}
                                raw_price = price_obj.get("american")
                                if raw_price is None:
                                    raw_price = price_obj.get("handicap")
                                price = _number(raw_price)
                                if outcome.get("description") == home_name:
                                    moneyline_home = price
                                elif outcome.get("description") == away_name:
                                    moneyline_away = price
                line = _line(
                    source="bovada",
                    bookmaker="Bovada",
                    home=home_name,
                    away=away_name,
                    week=week,
                    game_id=event.get("id"),
                    spread_home=spread_home,
                    spread_away=spread_away,
                    total=total,
                    moneyline_home=moneyline_home,
                    moneyline_away=moneyline_away,
                )
                if line is not None:
                    lines.append(line)
    return ok_result(
        source,
        BOVADA_URL,
        {"week": week, "lines": lines, "count": len(lines)},
        source_week=week,
    )


def bookmaker_lines_from_schedule(
    games: list[dict[str, Any]],
    week: int,
) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for game in games:
        if int(game.get("week") or week) != week:
            continue
        raw_spread = _number(game.get("spread_line"))
        spread_home = -raw_spread if raw_spread is not None else None
        total = _number(game.get("total_line"))
        if spread_home is None and total is None:
            continue
        line = _line(
            source="nflverse",
            bookmaker="nflverse_consensus",
            home=game.get("home"),
            away=game.get("away"),
            week=week,
            game_id=game.get("game_id"),
            spread_home=spread_home,
            spread_away=-spread_home if spread_home is not None else None,
            total=total,
        )
        if line is not None:
            lines.append(line)
    return lines


def fetch_all_bookmakers(
    http: HttpClient,
    season: int,
    week: int,
) -> dict[str, SourceResult]:
    return {
        "bookmakers_actionnetwork": fetch_actionnetwork_odds(http, season, week),
        "bookmakers_espn": fetch_espn_odds(http, season, week),
        "bookmakers_odds_api": fetch_odds_api(http, season, week),
        "bookmakers_bovada": fetch_bovada_odds(http, week),
    }
