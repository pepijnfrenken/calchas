from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from ffkb.domain.models import LeagueRules, ProviderProjection
from ffkb.ingest.providers import injuries, projections, schedule, sleeper
from ffkb.ingest.providers.historical import extract_actual_points
from ffkb.ingest.snapshot import projection_eligible, scoring_note_for_rules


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


def test_sleeper_endpoints_preserved() -> None:
    fake = FakeHttpClient({"state/nfl": {"week": 7}, "matchups/7": [{"roster_id": 1}]})
    state = sleeper.fetch_state(fake)
    assert state.status == "ok"
    assert state.source == "sleeper_state"
    assert fake.calls[0][1] == "https://api.sleeper.app/v1/state/nfl"
    matchup = sleeper.fetch_matchups(fake, "L1", 7)
    assert matchup.source_week == 7
    assert fake.calls[-1][1] == "https://api.sleeper.app/v1/league/L1/matchups/7"
    projections_result = sleeper.fetch_weekly_projections(fake, 2026, 7)
    assert "api.sleeper.com/projections/nfl/2026/7?season_type=regular" in projections_result.url


def test_fantasypros_requires_environment_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FANTASYPROS_API_KEY", raising=False)
    fake = FakeHttpClient()
    result = projections.fetch_fantasypros_weekly(fake, 2026, 7)
    assert result.status == "error"
    assert result.reason == "missing_credential:FANTASYPROS_API_KEY"
    assert result.payload is None


def test_fantasypros_uses_header_and_params(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FANTASYPROS_API_KEY", "test-key")
    fake = FakeHttpClient(
        {
            "projections?week=7&position=QB": {
                "players": [
                    {
                        "fpid": 1,
                        "name": "QB One",
                        "position_id": "QB",
                        "team_id": "SEA",
                        "stats": {
                            "pass_yds": 300,
                            "pass_tds": 2,
                            "pass_ints": 1,
                            "points_ppr": 24.0,
                        },
                    }
                ]
            }
        }
    )
    result = projections.fetch_fantasypros_weekly(fake, 2026, 7)
    assert result.status == "ok"
    assert result.source_week == 7
    stats = result.payload["players"][0]["stats"]
    assert stats["pass_yd"] == 300.0
    assert stats["pass_td"] == 2.0
    assert stats["pass_int"] == 1.0
    call = fake.calls[0]
    assert call[2]["headers"]["x-api-key"] == "test-key"
    assert call[2]["params"] == {"week": 7, "position": "QB", "scoring": "PPR"}


def test_rotowire_endpoint_and_ppr_note() -> None:
    fake = FakeHttpClient(
        {"weekly-projections.php": [{"id": 9, "player": "WR One", "ppr": 13.5, "team": "SEA"}]}
    )
    result = projections.fetch_rotowire_weekly(fake, 7)
    assert result.status == "ok"
    assert result.payload["players"][0]["points"] == 13.5
    assert result.payload["players"][0]["scoring_note"] == "PPR"
    assert fake.calls[0][1].startswith(
        "https://www.rotowire.com/football/tables/weekly-projections.php"
    )


def test_firefantasy_flight_parser() -> None:
    board = {
        "week": 7,
        "providers": [{"name": "CBS"}],
        "rows": [{"name": "WR Two", "team": "SEA", "avgPoints": 11.2}],
    }
    html = f"self.__next_f.push([1,{json.dumps(json.dumps(board))}])"
    fake = FakeHttpClient(text_payloads={"alexandria/fantasy": html})
    result = projections.fetch_firefantasy(fake, "PPR")
    assert result.status == "ok"
    assert result.source_week == 7
    assert result.payload["players"][0]["name"] == "WR Two"
    assert result.payload["players"][0]["points"] == 11.2
    assert result.payload["players"][0]["scoring_note"] == "PPR"


def test_rotoballer_endpoint() -> None:
    fake = FakeHttpClient(
        {
            "rankings": {
                "data": [
                    {
                        "id": 4,
                        "position": "RB",
                        "team": "SEA",
                        "rank": 3,
                        "player": {"name": "RB One"},
                    }
                ]
            }
        }
    )
    result = projections.fetch_rotoballer(fake)
    assert result.status == "ok"
    assert result.payload["players"][0]["name"] == "RB One"
    assert "rotoballer.com/wp-json/rb/v1/rankings" in result.url


def test_nflverse_schedule_parser_and_byes() -> None:
    csv_text = (
        "game_id,season,game_type,week,gameday,gametime,home_team,away_team,status\n"
        "g1,2026,REG,7,2026-10-25,18:00:00,SEA,DEN,scheduled\n"
        "g2,2026,REG,8,2026-11-01,18:00:00,BUF,MIA,scheduled\n"
    )
    fake = FakeHttpClient(
        json_payloads={"timestamp": {"built": "x"}},
        text_payloads={"games.csv": csv_text},
    )
    result = schedule.fetch_nflverse_schedule(fake, 2026, 7)
    assert result.status == "ok"
    assert len(result.payload["games"]) == 1
    assert result.payload["games"][0]["home"] == "SEA"
    assert result.payload["bye_teams"] == ["BUF", "MIA"]
    all_games = schedule.parse_nflverse_games(csv_text, 2026)
    assert schedule.bye_teams_for_week(all_games, 8) == ["DEN", "SEA"]
    game = result.payload["games"][0]
    kickoff = schedule.kickoff_datetime(game)
    assert kickoff is not None
    assert kickoff.hour == 22
    assert schedule.kickoff_datetime({"gameday": "NA", "gametime": "NA"}) is None
    na_time = schedule.kickoff_datetime({"gameday": "2026-10-25", "gametime": "NA"})
    assert na_time is not None
    assert na_time.hour == 0


def test_injury_status_normalization_and_parsers() -> None:
    assert injuries.normalize_status("Questionable", "Active") == "QUESTIONABLE"
    assert injuries.normalize_status(None, "Injured Reserve") == "IR"
    assert injuries.normalize_status("Weird", None) == "UNKNOWN"
    assert injuries.normalize_status(None, None) == "ACTIVE"
    payload = {
        "injuries": [
            {
                "displayName": "Seattle Seahawks",
                "abbreviation": "SEA",
                "injuries": [
                    {
                        "status": "Out",
                        "athlete": {
                            "id": 5,
                            "displayName": "Player Five",
                            "position": {"abbreviation": "RB"},
                            "team": {"abbreviation": "SEA"},
                        },
                    }
                ],
            }
        ]
    }
    records = injuries.parse_espn_injuries(payload)
    assert len(records) == 1
    assert records[0].status == "OUT"
    assert records[0].team == "SEA"
    sleeper_records = injuries.parse_sleeper_injuries(
        {
            "7": {
                "full_name": "Player Seven",
                "team": "DEN",
                "position": "WR",
                "injury_status": "Doubtful",
                "status": "Active",
            }
        }
    )
    assert sleeper_records[0].status == "DOUBTFUL"


def test_historical_extract_actual_points() -> None:
    rows = [
        {"player_id": "1", "stats": {"gp": 1, "rec": 5}},
        {"player_id": "2", "stats": {"gp": 0, "rec": 5}},
    ]
    points = extract_actual_points(rows, lambda stats: float(stats.get("rec", 0)))
    assert points == {"1": 5.0}


def test_projection_eligibility_rules() -> None:
    from datetime import UTC, datetime

    raw_league = json.loads(
        (Path(__file__).resolve().parents[2] / "fixtures" / "league.json").read_text()
    )
    rules = LeagueRules(
        season=2026,
        league_id="L",
        num_teams=8,
        roster_positions=list(raw_league["roster_positions"]),
        scoring_settings={k: float(v) for k, v in raw_league["scoring_settings"].items()},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=99,
        waiver_type="faab",
    )
    now = datetime.now(UTC)
    full = ProviderProjection(
        provider="sleeper",
        provider_id="1",
        name="A",
        team="SEA",
        position="WR",
        week=7,
        stats={"rec": 5.0},
        fetched_at=now,
    )
    points_ppr = ProviderProjection(
        provider="rotowire",
        provider_id="1",
        name="A",
        team="SEA",
        position="WR",
        week=7,
        points=11.0,
        scoring_note="PPR",
        fetched_at=now,
    )
    points_exact = points_ppr.model_copy(update={"scoring_note": scoring_note_for_rules(rules)})
    assert projection_eligible(full, rules)[0]
    assert not projection_eligible(points_ppr, rules)[0]
    assert projection_eligible(points_exact, rules)[0]


def test_sleeper_nested_projection_payload_normalizes() -> None:
    from datetime import UTC, datetime

    from ffkb.ingest.snapshot import normalize_projections_payload

    payload = [
        {
            "player_id": "4984",
            "player": {
                "full_name": "Josh Allen",
                "position": "QB",
                "team": "BUF",
                "fantasy_positions": ["QB"],
            },
            "team": "BUF",
            "stats": {"pass_yd": 250.0, "pass_td": 2.0, "pts_ppr": 20.0},
        }
    ]
    records = normalize_projections_payload(
        "sleeper", payload, 15, datetime(2026, 12, 16, tzinfo=UTC)
    )
    assert len(records) == 1
    assert records[0].provider_id == "4984"
    assert records[0].name == "Josh Allen"
    assert records[0].position == "QB"
    assert records[0].stats is not None
    assert records[0].stats["pass_yd"] == 250.0
