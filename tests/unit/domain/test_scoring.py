from __future__ import annotations

import json
from pathlib import Path

import pytest

from ffkb.domain.models import LeagueRules
from ffkb.domain.scoring import score_stat_line

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def load_rules() -> LeagueRules:
    raw = json.loads((FIXTURES / "league.json").read_text())
    return LeagueRules(
        season=int(raw["season"]),
        league_id=str(raw["league_id"]),
        num_teams=int(raw["settings"]["num_teams"]),
        roster_positions=list(raw["roster_positions"]),
        scoring_settings={k: float(v) for k, v in raw["scoring_settings"].items()},
        playoff_teams=int(raw["settings"]["playoff_teams"]),
        playoff_week_start=int(raw["settings"]["playoff_week_start"]),
        trade_deadline=(
            int(raw["settings"]["trade_deadline"])
            if raw["settings"].get("trade_deadline") is not None
            else None
        ),
        waiver_type=str(raw["settings"]["waiver_type"]),
    )


def test_historical_sleeper_stat_lines_match_league_actuals() -> None:
    rules = load_rules()
    payload = json.loads((FIXTURES / "scoring_actuals.json").read_text())
    positions = {case["position"] for case in payload["cases"]}
    assert positions == {"QB", "RB", "WR", "TE", "K", "DEF"}
    for case in payload["cases"]:
        scored = score_stat_line(case["stats"], rules)
        assert abs(scored - case["expected_points"]) <= 0.02, case["position"]


def test_every_league_scoring_key_is_exercised() -> None:
    rules = load_rules()
    stats = {key: 1.0 for key in rules.scoring_settings}
    expected = sum(rules.scoring_settings.values())
    assert abs(score_stat_line(stats, rules) - expected) < 1e-6


def test_aggregate_columns_are_ignored() -> None:
    rules = load_rules()
    stats = {"rec": 5.0, "rec_yd": 50.0, "pts_ppr": 999.0, "pts_half_ppr": 999.0}
    assert score_stat_line(stats, rules) == pytest.approx(10.0)


def test_missing_stat_keys_are_zero() -> None:
    rules = load_rules()
    assert score_stat_line({}, rules) == 0.0
