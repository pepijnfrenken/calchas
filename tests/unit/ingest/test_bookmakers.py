from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from ffkb.ingest.providers import bookmakers, schedule
from ffkb.ingest.providers.bookmakers import bookmaker_lines_from_schedule
from ffkb.ingest.snapshot import normalize_bookmaker_payload


class FakeHttpClient:
    def __init__(
        self,
        json_payloads: dict[str, Any] | None = None,
        text_payloads: dict[str, str] | None = None,
    ) -> None:
        self.json_payloads = json_payloads or {}
        self.text_payloads = text_payloads or {}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def get_json(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        self.calls.append(("json", url, {"params": params, "headers": headers, "timeout": timeout}))
        for key, value in self.json_payloads.items():
            if key in url:
                return value
        return {}

    def get_text(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> str:
        self.calls.append(("text", url, {"params": params, "headers": headers, "timeout": timeout}))
        for key, value in self.text_payloads.items():
            if key in url:
                return value
        return ""


def test_espn_odds_parse_spread_and_total() -> None:
    payload = {
        "events": [
            {
                "id": "401",
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"abbreviation": "SF"}},
                            {"homeAway": "away", "team": {"abbreviation": "DAL"}},
                        ],
                        "odds": [
                            {
                                "provider": {"name": "DraftKings"},
                                "details": "SF -10.5",
                                "overUnder": 50.5,
                                "spread": 10.5,
                            }
                        ],
                    }
                ],
            }
        ]
    }
    fake = FakeHttpClient({"scoreboard": payload})
    result = bookmakers.fetch_espn_odds(fake, 2026, 15)
    assert result.status == "ok"
    lines = result.payload["lines"]
    assert len(lines) == 1
    line = lines[0]
    assert line["source"] == "espn"
    assert line["bookmaker"] == "DraftKings"
    assert line["home"] == "SF"
    assert line["away"] == "DAL"
    assert line["spread_home"] == -10.5
    assert line["spread_away"] == 10.5
    assert line["total"] == 50.5
    assert line["home_implied"] == 30.5
    assert line["away_implied"] == 20.0
    assert fake.calls[0][2]["params"] == {"seasontype": 2, "week": 15, "dates": 2026}


def test_actionnetwork_odds_parse_multiple_books() -> None:
    payload = {
        "games": [
            {
                "id": 99,
                "league_name": "nfl",
                "away_team_id": 1,
                "home_team_id": 2,
                "teams": [
                    {"id": 1, "abbr": "BUF"},
                    {"id": 2, "abbr": "CHI"},
                ],
                "odds": [
                    {
                        "type": "game",
                        "book_id": 15,
                        "spread_away": 3.0,
                        "spread_home": -3.0,
                        "total": 48.5,
                        "away_total": 22.75,
                        "home_total": 25.75,
                        "ml_away": 140,
                        "ml_home": -165,
                        "inserted": "2026-12-16T12:00:00Z",
                    },
                    {
                        "type": "game",
                        "book_id": 30,
                        "spread_away": 2.5,
                        "spread_home": -2.5,
                        "total": 47.5,
                    },
                ],
            }
        ]
    }
    fake = FakeHttpClient({"actionnetwork": payload})
    result = bookmakers.fetch_actionnetwork_odds(fake, 2026, 15)
    assert result.status == "ok"
    lines = result.payload["lines"]
    assert len(lines) == 2
    assert {line["bookmaker"] for line in lines} == {"actionnetwork:15", "actionnetwork:30"}
    first = next(line for line in lines if line["bookmaker"] == "actionnetwork:15")
    assert first["home"] == "CHI"
    assert first["away"] == "BUF"
    assert first["spread_home"] == -3.0
    assert first["total"] == 48.5
    assert first["home_implied"] == 25.75
    assert first["away_implied"] == 22.75
    assert fake.calls[0][2]["params"] == {"week": 15, "season": 2026, "bookIds": "15,30"}


def test_bovada_odds_parse_markets() -> None:
    payload = [
        {
            "events": [
                {
                    "id": "evt-1",
                    "description": "Dallas Cowboys @ Philadelphia Eagles",
                    "displayGroups": [
                        {
                            "markets": [
                                {
                                    "description": "Total",
                                    "outcomes": [
                                        {"description": "Over", "price": {"handicap": 45.5}}
                                    ],
                                },
                                {
                                    "description": "Point Spread",
                                    "outcomes": [
                                        {
                                            "description": "Philadelphia Eagles",
                                            "price": {"handicap": -3.0},
                                        },
                                        {
                                            "description": "Dallas Cowboys",
                                            "price": {"handicap": 3.0},
                                        },
                                    ],
                                },
                            ]
                        }
                    ],
                }
            ]
        }
    ]
    fake = FakeHttpClient({"bovada": payload})
    result = bookmakers.fetch_bovada_odds(fake, 15)
    assert result.status == "ok"
    line = result.payload["lines"][0]
    assert line["bookmaker"] == "Bovada"
    assert line["home"] == "PHI"
    assert line["away"] == "DAL"
    assert line["spread_home"] == -3.0
    assert line["spread_away"] == 3.0
    assert line["total"] == 45.5


def test_odds_api_requires_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    fake = FakeHttpClient()
    result = bookmakers.fetch_odds_api(fake, 2026, 15)
    assert result.status == "error"
    assert result.reason == "missing_credential:ODDS_API_KEY"
    assert fake.calls == []


def test_odds_api_parses_bookmakers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODDS_API_KEY", "test-key")
    payload = [
        {
            "id": "game-1",
            "home_team": "Buffalo Bills",
            "away_team": "Chicago Bears",
            "bookmakers": [
                {
                    "title": "DraftKings",
                    "last_update": "2026-12-16T12:00:00Z",
                    "markets": [
                        {
                            "key": "spreads",
                            "outcomes": [
                                {"name": "Buffalo Bills", "point": -2.5},
                                {"name": "Chicago Bears", "point": 2.5},
                            ],
                        },
                        {
                            "key": "totals",
                            "outcomes": [{"name": "Over", "point": 49.5}],
                        },
                        {
                            "key": "h2h",
                            "outcomes": [
                                {"name": "Buffalo Bills", "price": -140},
                                {"name": "Chicago Bears", "price": 120},
                            ],
                        },
                    ],
                },
                {
                    "title": "FanDuel",
                    "markets": [
                        {
                            "key": "totals",
                            "outcomes": [{"name": "Over", "point": 48.5}],
                        }
                    ],
                },
            ],
        }
    ]
    fake = FakeHttpClient({"the-odds-api": payload})
    result = bookmakers.fetch_odds_api(fake, 2026, 15)
    assert result.status == "ok"
    lines = result.payload["lines"]
    assert {line["bookmaker"] for line in lines} == {"DraftKings", "FanDuel"}
    dk = next(line for line in lines if line["bookmaker"] == "DraftKings")
    assert dk["home"] == "BUF"
    assert dk["away"] == "CHI"
    assert dk["spread_home"] == -2.5
    assert dk["spread_away"] == 2.5
    assert dk["total"] == 49.5
    assert dk["moneyline_home"] == -140
    assert dk["moneyline_away"] == 120
    assert fake.calls[0][2]["params"]["markets"] == "spreads,totals,h2h"


def test_nflverse_schedule_reference_line() -> None:
    csv_text = (
        "game_id,season,game_type,week,gameday,gametime,home_team,away_team,status,spread_line,total_line\n"
        "g1,2026,REG,15,2026-12-20,18:00:00,BUF,CHI,scheduled,2.5,48.5\n"
    )
    fake = FakeHttpClient(
        json_payloads={"timestamp": {"built": "x"}},
        text_payloads={"games.csv": csv_text},
    )
    result = schedule.fetch_nflverse_schedule(fake, 2026, 15)
    assert result.status == "ok"
    game = result.payload["games"][0]
    assert game["spread_line"] == 2.5
    assert game["total_line"] == 48.5
    lines = bookmaker_lines_from_schedule(result.payload["games"], 15)
    assert len(lines) == 1
    assert lines[0]["source"] == "nflverse"
    assert lines[0]["bookmaker"] == "nflverse_consensus"
    assert lines[0]["spread_home"] == -2.5
    assert lines[0]["spread_away"] == 2.5
    assert lines[0]["total"] == 48.5


def test_snapshot_normalizes_bookmaker_lines() -> None:
    lines = normalize_bookmaker_payload(
        {
            "status": "ok",
            "lines": [
                {
                    "source": "espn",
                    "bookmaker": "DraftKings",
                    "week": 15,
                    "home": "BUF",
                    "away": "CHI",
                    "spread_home": -2.5,
                    "spread_away": 2.5,
                    "total": 49.5,
                    "home_implied": 26.0,
                    "away_implied": 23.5,
                    "updated_at": "2026-12-16T12:00:00Z",
                }
            ],
        },
        15,
    )
    assert len(lines) == 1
    assert lines[0].bookmaker == "DraftKings"
    assert lines[0].source == "espn"
    assert lines[0].home_implied == 26.0
    assert lines[0].updated_at is not None


def test_team_abbr_avoids_short_substring_collisions() -> None:
    assert bookmakers.team_abbr("New Orleans Saints") == "NO"
    assert bookmakers.team_abbr("New Orleans") == "NO"
    assert bookmakers.team_abbr("Tennessee Titans") == "TEN"
    assert bookmakers.team_abbr("Tennessee") == "TEN"
    assert bookmakers.team_abbr("New York Giants") == "NYG"
    assert bookmakers.team_abbr("New York Jets") == "NYJ"
    assert bookmakers.team_abbr("New England Patriots") == "NE"


def test_bovada_moneyline_reads_american_price() -> None:
    payload = [
        {
            "events": [
                {
                    "id": "evt-ml",
                    "description": "Buffalo Bills @ Kansas City Chiefs",
                    "displayGroups": [
                        {
                            "markets": [
                                {
                                    "description": "Moneyline",
                                    "outcomes": [
                                        {
                                            "description": "Kansas City Chiefs",
                                            "price": {"american": "-145"},
                                        },
                                        {
                                            "description": "Buffalo Bills",
                                            "price": {"american": "+125"},
                                        },
                                    ],
                                }
                            ]
                        }
                    ],
                }
            ]
        }
    ]
    fake = FakeHttpClient({"bovada.lv": payload})
    result = bookmakers.fetch_bovada_odds(fake, 15)
    assert result.status == "ok"
    line = result.payload["lines"][0]
    assert line["moneyline_home"] == -145.0
    assert line["moneyline_away"] == 125.0
