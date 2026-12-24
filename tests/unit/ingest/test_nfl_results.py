from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from ffkb.ingest.nfl_results import build_nfl_field, build_nfl_field_replay, parse_nfl_schedule

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "fixtures" / "nfl_results"


def _csv(rows: list[dict[str, str]], columns: list[str]) -> str:
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def _base_inputs() -> tuple[str, str, str]:
    schedule = (FIXTURE / "schedule.csv").read_text()
    teams = (FIXTURE / "teams.csv").read_text()
    standings = (FIXTURE / "standings.csv").read_text()
    return schedule, teams, standings


def _parse(text: str, season: int = 2025):
    return parse_nfl_schedule(text, season)


def test_real_fixture_builds_complete_replay_and_seattle_championship() -> None:
    schedule, teams, standings = _base_inputs()
    built = build_nfl_field_replay(schedule, teams, standings, 2025)
    assert built.replay is not None
    assert built.pending_game_ids == ()
    assert built.replay.champion == "SEA"
    assert [entry.round for entry in built.rounds] == [
        "wild_card",
        "divisional",
        "conference",
        "big_game",
    ]
    standings_rows = list(csv.DictReader(io.StringIO(standings)))
    seattle = next(row for row in standings_rows if row["team"] == "SEA")
    assert seattle["playoff"] == ""
    assert "SEA" in built.field.draft_pool


def test_blank_score_stays_pending_and_stops_before_later_rounds() -> None:
    schedule, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    rows[0]["home_score"] = ""
    updated = _csv(rows, list(rows[0]))
    built = build_nfl_field_replay(updated, teams, standings, 2025)
    assert built.replay is None
    assert built.pending_game_ids == (rows[0]["game_id"],)
    assert built.pending_reasons == (f"{rows[0]['game_id']}: score is pending",)
    assert built.rounds == ()


def test_tied_game_stays_pending_without_winner() -> None:
    schedule, _, _ = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    rows[0]["home_score"] = rows[0]["away_score"]
    parsed = _parse(_csv(rows, list(rows[0])))
    assert parsed[0].winner is None


@pytest.mark.parametrize("column", ["away_score", "home_score"])
def test_negative_score_is_rejected(column: str) -> None:
    schedule, _, _ = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    rows[0][column] = "-1"
    with pytest.raises(ValueError, match="must not be negative"):
        _parse(_csv(rows, list(rows[0])))


@pytest.mark.parametrize("season", [0, -1, True, 2025.0])
def test_public_adapter_functions_reject_invalid_season(season: int) -> None:
    schedule, teams, standings = _base_inputs()
    with pytest.raises(ValueError, match="season must be a positive integer"):
        parse_nfl_schedule(schedule, season)
    with pytest.raises(ValueError, match="season must be a positive integer"):
        build_nfl_field(teams, standings, season)
    with pytest.raises(ValueError, match="season must be a positive integer"):
        build_nfl_field_replay(schedule, teams, standings, season)


def test_extra_schedule_column_is_ignored() -> None:
    schedule, _, _ = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    for row in rows:
        row["extra"] = "ignored"
    parsed = _parse(_csv(rows, list(rows[0])))
    assert len(parsed) == 13


def test_renamed_required_schedule_column_is_rejected() -> None:
    schedule, _, _ = _base_inputs()
    with pytest.raises(ValueError, match=r"missing required columns.*away_team"):
        _parse(schedule.replace("away_team", "visitor", 1))


def test_duplicate_game_id_is_rejected() -> None:
    schedule, _, _ = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    rows.append(dict(rows[0]))
    with pytest.raises(ValueError, match="duplicate game_id"):
        _parse(_csv(rows, list(rows[0])))


def test_wrong_week_for_round_is_rejected() -> None:
    schedule, _, _ = _base_inputs()
    with pytest.raises(ValueError, match="week 19"):
        _parse(schedule.replace(",WC,19,", ",WC,18,", 1))


def test_unknown_postseason_type_is_rejected() -> None:
    schedule, _, _ = _base_inputs()
    with pytest.raises(ValueError, match="unknown postseason game_type"):
        _parse(schedule.replace(",WC,19,", ",POST,19,", 1))


def test_missing_conference_is_rejected() -> None:
    _, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(teams)))
    rows[0]["team_conf"] = ""
    with pytest.raises(ValueError, match="team_conf"):
        build_nfl_field(_csv(rows, list(rows[0])), standings, 2025)


def test_missing_seed_is_rejected() -> None:
    _, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(standings)))
    rows[0]["seed"] = ""
    with pytest.raises(ValueError, match="integer seed"):
        build_nfl_field(teams, _csv(rows, list(rows[0])), 2025)


def test_unknown_team_code_is_rejected() -> None:
    _, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(standings)))
    rows[0]["team"] = "ZZZ"
    with pytest.raises(ValueError, match="unknown team code"):
        build_nfl_field(teams, _csv(rows, list(rows[0])), 2025)


def test_conference_mismatch_is_rejected() -> None:
    _, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(teams)))
    rows[0]["team_conf"] = "NFC"
    with pytest.raises(ValueError, match="conference mismatch"):
        build_nfl_field(_csv(rows, list(rows[0])), standings, 2025)


def test_wrong_round_game_count_is_pending() -> None:
    schedule, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    rows = [row for row in rows if row["game_type"] != "WC"]
    built = build_nfl_field_replay(_csv(rows, list(rows[0])), teams, standings, 2025)
    assert built.rounds == ()
    assert built.replay is None
    assert "expected 6 games, found 0" in built.pending_reasons[0]


def test_early_round_cross_conference_pairing_is_rejected() -> None:
    schedule, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    rows[0]["home_team"] = "JAX"
    with pytest.raises(ValueError, match="same conference"):
        build_nfl_field_replay(_csv(rows, list(rows[0])), teams, standings, 2025)


def test_big_game_requires_cross_conference_pairing() -> None:
    schedule, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    rows[-1]["home_team"] = "LA"
    with pytest.raises(ValueError, match="one AFC and one NFC"):
        build_nfl_field_replay(_csv(rows, list(rows[0])), teams, standings, 2025)


def test_team_cannot_participate_twice_in_one_round() -> None:
    schedule, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    rows[1]["away_team"] = rows[0]["away_team"]
    with pytest.raises(ValueError, match="team plays more than once"):
        build_nfl_field_replay(_csv(rows, list(rows[0])), teams, standings, 2025)


def test_partial_round_with_decided_and_unresolved_games_is_not_built() -> None:
    schedule, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    unresolved_id = rows[0]["game_id"]
    rows[0]["home_score"] = ""
    built = build_nfl_field_replay(_csv(rows, list(rows[0])), teams, standings, 2025)
    assert built.rounds == ()
    assert built.replay is None
    assert built.pending_game_ids == (unresolved_id,)


def test_ineligible_team_is_hard_error() -> None:
    schedule, teams, standings = _base_inputs()
    rows = list(csv.DictReader(io.StringIO(schedule)))
    rows[0]["away_team"] = "SEA"
    with pytest.raises(ValueError, match="ineligible team"):
        build_nfl_field_replay(_csv(rows, list(rows[0])), teams, standings, 2025)


def test_build_field_requires_schema_columns() -> None:
    _, teams, standings = _base_inputs()
    with pytest.raises(ValueError, match=r"missing required columns.*team_conf"):
        build_nfl_field(teams.replace("team_conf", "conf"), standings, 2025)


def test_actual_points_column_is_rejected() -> None:
    _, teams, standings = _base_inputs()
    changed = teams.replace("team_conf", "team_conf,actual_points", 1)
    changed = changed.replace("BUF,AFC", "BUF,AFC,0", 1)
    with pytest.raises(ValueError, match="actual_points"):
        build_nfl_field(changed, standings, 2025)
