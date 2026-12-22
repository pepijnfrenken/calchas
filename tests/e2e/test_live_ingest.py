from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.fake_http import ReplayHttpClient
from tests.e2e.helpers import ROOT, run_cli

pytestmark = pytest.mark.e2e

FIXTURES = ROOT / "tests" / "fixtures" / "snapshots" / "week7"


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def _build_client() -> ReplayHttpClient:
    state = _load("state.json")
    league = _load("league.json")
    players = _load("players.json")
    rosters = _load("rosters.json")
    matchups = _load("matchups.json")
    schedule = _load("schedule.json")
    sleeper_projections = _load("projections_sleeper.json")
    fantasypros_projections = _load("projections_fantasypros.json")
    league_id = str(league["league_id"])
    sleeper_payload = [
        {
            "player_id": row["provider_id"],
            "player": {"full_name": row["name"], "position": row["position"]},
            "team": row["team"],
            "stats": row["stats"],
        }
        for row in sleeper_projections
    ]
    fp_routes: list[tuple[str, Any]] = []
    for position in ("QB", "RB", "WR", "TE", "K", "DST"):
        fixture_position = "DEF" if position == "DST" else position
        rows = [row for row in fantasypros_projections if row["position"] == fixture_position]
        payload = {
            "players": [
                {
                    "fpid": row["provider_id"],
                    "name": row["name"],
                    "position_id": row["position"],
                    "team_id": row["team"],
                    "stats": row["stats"],
                }
                for row in rows
            ]
        }
        fp_routes.append((f"position={position}", payload))
    csv_lines = [
        "game_id,season,game_type,week,gameday,gametime,home_team,away_team,status,spread_line,total_line"
    ]
    for game in schedule["games"]:
        if int(game.get("week", 7)) != 7:
            continue
        csv_lines.append(
            f"{game['game_id']},2026,REG,7,{game['gameday']},{game['gametime']},"
            f"{game['home']},{game['away']},{game['status']},-3.0,45.5"
        )
    csv_text = "\n".join(csv_lines) + "\n"
    board = {"week": 7, "providers": [], "rows": []}
    board_json = json.dumps(board)
    firefantasy_html = f"self.__next_f.push([1,{json.dumps(board_json)}])"
    json_routes: list[tuple[str, Any]] = [
        ("/v1/state/nfl", state),
        (f"/v1/league/{league_id}/rosters", rosters),
        (f"/v1/league/{league_id}/matchups/7", matchups),
        (f"/v1/league/{league_id}", league),
        ("/v1/players/nfl", players),
        ("timestamp.json", {"built": "fixture"}),
        ("nfl/injuries", {"injuries": []}),
        ("scoreboard", _espn_scoreboard()),
        ("bovada.lv", _bovada_payload()),
        ("the-odds-api", _odds_api_payload()),
        ("projections/nfl/2026/7", sleeper_payload),
        ("rotoballer.com/wp-json/rb/v1/rankings", {"data": []}),
        ("weekly-projections.php", []),
        ("open-meteo.com", _open_meteo_payload()),
    ]
    json_routes.extend(fp_routes)
    text_routes = [
        ("games.csv", csv_text),
        ("alexandria/fantasy", firefantasy_html),
    ]
    return ReplayHttpClient(
        json_routes=json_routes,
        text_routes=text_routes,
        error_routes={"actionnetwork.com": "404 Not Found"},
    )


def _espn_scoreboard() -> dict[str, Any]:
    return {
        "events": [
            {
                "id": "401",
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"abbreviation": "SEA"}},
                            {"homeAway": "away", "team": {"abbreviation": "DEN"}},
                        ],
                        "odds": [
                            {
                                "provider": {"name": "DraftKings"},
                                "details": "SEA -3.0",
                                "overUnder": 45.5,
                            }
                        ],
                    }
                ],
            }
        ]
    }


def _bovada_payload() -> list[dict[str, Any]]:
    return [
        {
            "events": [
                {
                    "id": "evt-1",
                    "description": "Denver Broncos @ Seattle Seahawks",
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
                                            "description": "Seattle Seahawks",
                                            "price": {"handicap": -3.0},
                                        },
                                        {
                                            "description": "Denver Broncos",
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


def _open_meteo_payload() -> dict[str, Any]:
    return {
        "hourly": {
            "time": ["2026-10-25T17:00", "2026-10-25T18:00", "2026-10-25T22:00"],
            "temperature_2m": [60.0, 30.0, 30.0],
            "precipitation_probability": [0, 50, 50],
            "wind_speed_10m": [5.0, 20.0, 20.0],
        }
    }


def _odds_api_payload() -> list[dict[str, Any]]:
    return [
        {
            "id": "game-1",
            "home_team": "Seattle Seahawks",
            "away_team": "Denver Broncos",
            "bookmakers": [
                {
                    "title": "DraftKings",
                    "last_update": "2026-10-25T12:00:00Z",
                    "markets": [
                        {
                            "key": "spreads",
                            "outcomes": [
                                {"name": "Seattle Seahawks", "point": -3.0},
                                {"name": "Denver Broncos", "point": 3.0},
                            ],
                        },
                        {
                            "key": "totals",
                            "outcomes": [{"name": "Over", "point": 45.5}],
                        },
                        {
                            "key": "h2h",
                            "outcomes": [
                                {"name": "Seattle Seahawks", "price": -150},
                                {"name": "Denver Broncos", "price": 130},
                            ],
                        },
                    ],
                }
            ],
        }
    ]


def test_ingest_replays_providers_and_bookmakers(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _build_client()
    monkeypatch.setenv("FANTASYPROS_API_KEY", "fixture-key")
    monkeypatch.setenv("ODDS_API_KEY", "fixture-key")
    monkeypatch.setattr("ffkb.cli.HttpxClient", lambda: client)
    code, stdout, stderr = run_cli(workspace, "ingest", "--season", "2026", "--week", "7")
    assert code == 0, stderr
    snapshot_id = next(line for line in stdout.splitlines() if line.strip())
    assert snapshot_id
    derived_path = workspace / "data" / "derived" / f"{snapshot_id}.json"
    assert derived_path.exists()
    current = json.loads((workspace / "data" / "current.json").read_text())
    assert current["snapshot_id"] == snapshot_id
    assert current["by_season"]["2026"]["snapshot_id"] == snapshot_id
    derived = json.loads(derived_path.read_text())
    manifest = derived["manifest"]
    assert manifest["complete"] is True
    providers = {record["provider"] for record in derived["projections"]}
    assert {"sleeper", "fantasypros"}.issubset(providers)
    assert len(providers) >= 2
    source_files = manifest["source_files"]
    for source in (
        "projections_sleeper",
        "projections_fantasypros",
        "bookmakers_espn",
        "bookmakers_bovada",
        "bookmakers_odds_api",
    ):
        assert source_files[source]["status"] == "ok"
    action = source_files["bookmakers_actionnetwork"]
    assert action["status"] == "error"
    assert "404" in action["reason"]
    weather_record = source_files["weather"]
    assert weather_record["status"] == "ok"
    assert derived["weather"]
    assert (workspace / "data" / "raw" / snapshot_id / "weather.json").exists()
    for name in (
        "bookmakers_espn.json",
        "bookmakers_bovada.json",
        "bookmakers_odds_api.json",
        "bookmakers_actionnetwork.json",
    ):
        assert (workspace / "data" / "raw" / snapshot_id / name).exists()
    lines = derived["bookmaker_lines"]
    sources = {line["source"] for line in lines}
    assert {"espn", "bovada", "odds_api", "nflverse"}.issubset(sources)
    bookmakers = {line["bookmaker"] for line in lines}
    assert "DraftKings" in bookmakers
    assert "Bovada" in bookmakers
