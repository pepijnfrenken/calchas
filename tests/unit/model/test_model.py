from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import numpy as np
import pytest

from ffkb.domain.models import (
    LeagueRules,
    Matchup,
    Player,
    Position,
    ProviderProjection,
    Roster,
    SnapshotManifest,
)
from ffkb.ingest.snapshot import Snapshot, scoring_note_for_rules
from ffkb.model.calibrate import CalibrationArtifact, SigmaPower
from ffkb.model.distribution import DistributionModel
from ffkb.model.projection import build_projections, source_weights
from ffkb.model.simulate import (
    UnsupportedLeagueFormat,
    simulate_season,
    simulate_week,
)

POSITIONS = ["QB", "RB", "WR", "TE", "K", "DEF"]


def make_rules(**updates: Any) -> LeagueRules:
    base: dict[str, Any] = {
        "season": 2026,
        "league_id": "L",
        "num_teams": 2,
        "roster_positions": ["QB", "RB", "WR", "TE", "FLEX", "K", "DEF", "BN"],
        "scoring_settings": {
            "rec": 1.0,
            "rec_yd": 0.1,
            "rec_td": 6.0,
            "rush_yd": 0.1,
            "rush_td": 6.0,
            "pass_yd": 0.04,
            "pass_td": 4.0,
            "pass_int": -1.0,
        },
        "playoff_teams": 2,
        "playoff_week_start": 2,
        "trade_deadline": None,
        "waiver_type": "faab",
    }
    base.update(updates)
    return LeagueRules.model_validate(base)


def make_artifact(
    *,
    pools: dict[str, list[float]] | None = None,
    sigma_default: float = 1.0,
    source_mae: dict[str, dict[str, float]] | None = None,
    source_mae_obs: dict[str, int] | None = None,
    thresholds: dict[str, list[float]] | None = None,
) -> CalibrationArtifact:
    sigma_power = {
        position: SigmaPower(
            a=sigma_default,
            b=0.0,
            r2=1.0,
            n=10,
            season_min=2025,
            season_max=2026,
        )
        for position in POSITIONS
    }
    return CalibrationArtifact(
        source_mae=source_mae or {},
        source_mae_obs=source_mae_obs or {},
        sigma_power=sigma_power,
        residual_pools=pools if pools is not None else {"default": [0.0]},
        mean_thresholds=thresholds or {},
        pair_correlations={a: {b: 1.0 if a == b else 0.0 for b in POSITIONS} for a in POSITIONS},
        scoring_hash="test",
        train_seasons=[2026],
        through_week=6,
    )


def make_player(player_id: str, position: Position, team: str) -> Player:
    return Player(
        player_id=player_id,
        name=player_id,
        team=team,
        position=position,
        status="ACTIVE",
        bye_week=None,
    )


def make_snapshot(
    *,
    rules: LeagueRules | None = None,
    team1_points: float = 20.0,
    team2_points: float = 10.0,
    extra_projection: bool = True,
    def_mean: float = 2.0,
) -> Snapshot:
    rules = rules or make_rules()
    players: dict[str, Player] = {}
    rosters: list[Roster] = []
    projections: list[ProviderProjection] = []
    now = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
    scoring_note = scoring_note_for_rules(rules)
    for team_number, base_points in ((1, team1_points), (2, team2_points)):
        team_name = "SEA" if team_number == 1 else "DEN"
        ids: list[str] = []
        layout: list[tuple[Position, float]] = [
            ("QB", 1.0),
            ("RB", 0.6),
            ("RB", 0.55),
            ("WR", 1.0),
            ("WR", 0.9),
            ("TE", 0.6),
            ("K", 0.4),
            ("DEF", 0.4),
        ]
        for index, (position, factor) in enumerate(layout):
            pid = f"t{team_number}_{position}{index}"
            players[pid] = make_player(pid, position, team_name)
            ids.append(pid)
            points = def_mean if position == "DEF" else base_points * factor
            for provider in ("sleeper", "fantasypros"):
                projections.append(
                    ProviderProjection(
                        provider=provider,
                        provider_id=pid,
                        name=pid,
                        team=team_name,
                        position=position,
                        week=7,
                        points=points,
                        scoring_note=scoring_note,
                        fetched_at=now,
                    )
                )
        starters = ids[:5] + ids[6:]
        rosters.append(
            Roster(
                roster_id=team_number,
                owner_id=f"owner{team_number}",
                player_ids=ids,
                starters=starters,
                wins=0,
                losses=0,
                points_for=0.0,
            )
        )
    matchups = [
        Matchup(
            week=7,
            roster_id=1,
            matchup_id=1,
            players=rosters[0].player_ids,
            starters=rosters[0].starters,
            players_points={},
        ),
        Matchup(
            week=7,
            roster_id=2,
            matchup_id=1,
            players=rosters[1].player_ids,
            starters=rosters[1].starters,
            players_points={},
        ),
    ]
    if not extra_projection:
        projections = []
    manifest = SnapshotManifest(
        snapshot_id="test",
        season=2026,
        week=7,
        created_at=now,
        league=rules,
        source_files={},
        complete=True,
        blocked_reasons=[],
    )
    return Snapshot(
        manifest=manifest,
        players=players,
        rosters=rosters,
        matchups=matchups,
        kickoffs={"SEA": datetime(2026, 10, 25, 18, 0, tzinfo=UTC)},
        state_week=7,
        state_season=2026,
        projections=projections,
    )


def test_build_projections_consensus_mean_and_weights() -> None:
    snapshot = make_snapshot()
    artifact = make_artifact()
    projections = build_projections(snapshot, artifact)
    qb = projections["t1_QB0"]
    assert qb.projection_status == "consensus"
    assert qb.source_count == 2
    assert qb.mean == pytest.approx(20.0 * 0.6 + 20.0 * 0.4)
    assert qb.source_means["sleeper"] == pytest.approx(qb.source_means["fantasypros"])
    assert qb.availability_probability == 1.0
    missing = build_projections(make_snapshot(extra_projection=False), artifact)
    assert missing["t1_QB0"].projection_status == "none"
    assert missing["t1_QB0"].mean == 0.0


def test_source_weights_shift_with_calibrated_mae() -> None:
    artifact = make_artifact(
        source_mae={"sleeper": {"WR": 4.0}, "fantasypros": {"WR": 1.0}},
        source_mae_obs={"WR": 100},
    )
    weights = source_weights(["sleeper", "fantasypros"], "WR", artifact)
    assert sum(weights.values()) == pytest.approx(1.0)
    assert weights["fantasypros"] > weights["sleeper"]
    empty_history = source_weights(["sleeper", "fantasypros"], "WR", make_artifact())
    assert empty_history["sleeper"] == pytest.approx(0.5)
    assert empty_history["fantasypros"] == pytest.approx(0.5)


def test_availability_probability_from_status_and_bye() -> None:
    snapshot = make_snapshot()
    artifact = make_artifact()
    players = dict(snapshot.players)
    players["t1_QB0"] = players["t1_QB0"].model_copy(update={"status": "OUT"})
    players["t1_RB1"] = players["t1_RB1"].model_copy(update={"status": "QUESTIONABLE"})
    players["t1_WR3"] = players["t1_WR3"].model_copy(update={"status": "DOUBTFUL"})
    players["t1_WR4"] = players["t1_WR4"].model_copy(update={"bye_week": 7})
    altered = snapshot.model_copy(update={"players": players})
    projections = build_projections(altered, artifact)
    assert projections["t1_QB0"].availability_probability == 0.0
    assert projections["t1_RB1"].availability_probability == 0.75
    assert projections["t1_WR3"].availability_probability == 0.0
    assert projections["t1_WR4"].availability_probability == 0.0


def test_sample_is_deterministic_and_respects_availability() -> None:
    snapshot = make_snapshot()
    artifact = make_artifact(pools={"default": [-1.0, 0.0, 1.0]}, sigma_default=1.0)
    model = DistributionModel(artifact)
    projections = build_projections(snapshot, artifact)
    altered = dict(projections)
    altered["t1_QB0"] = altered["t1_QB0"].model_copy(update={"availability_probability": 0.0})
    altered["t1_RB1"] = altered["t1_RB1"].model_copy(update={"availability_probability": 0.75})
    first = model.sample(snapshot, altered, 2000, 42)
    second = model.sample(snapshot, altered, 2000, 42)
    assert np.array_equal(first, second)
    ids = sorted(snapshot.players)
    qb_index = ids.index("t1_QB0")
    rb_index = ids.index("t1_RB1")
    assert np.all(first[:, qb_index] == 0.0)
    active_fraction = float(np.mean(first[:, rb_index] != 0.0))
    assert 0.70 <= active_fraction <= 0.80


def test_negative_defense_scores_are_possible() -> None:
    snapshot = make_snapshot(def_mean=2.0)
    artifact = make_artifact(pools={"default": [-3.0, 0.0, 3.0]}, sigma_default=2.0)
    model = DistributionModel(artifact)
    projections = build_projections(snapshot, artifact)
    draws = model.sample(snapshot, projections, 1000, 7)
    ids = sorted(snapshot.players)
    def_index = ids.index("t1_DEF7")
    assert float(np.min(draws[:, def_index])) < 0.0


def test_simulate_week_and_season_are_deterministic() -> None:
    snapshot = make_snapshot()
    artifact = make_artifact(pools={"default": [0.0]}, sigma_default=0.0)
    model = DistributionModel(artifact)
    projections = build_projections(snapshot, artifact)
    team_lineup: dict[str, object] = {
        "a": type(
            "L",
            (),
            {"player_ids": ("t1_QB0", "t1_RB1", "t1_WR3", "t1_TE5", "t1_K6", "t1_DEF7")},
        )(),
        "b": type(
            "L",
            (),
            {"player_ids": ("t2_QB0", "t2_RB1", "t2_WR3", "t2_TE5", "t2_K6", "t2_DEF7")},
        )(),
    }
    week = simulate_week(snapshot, model, team_lineup, 50, 3)
    assert week.team_scores["a"].shape == (50,)
    assert np.all(week.team_scores["a"] > week.team_scores["b"])
    season_a = simulate_season(snapshot, model, {}, "optimal", 100, 5)
    season_b = simulate_season(snapshot, model, {}, "optimal", 100, 5)
    assert np.array_equal(season_a.wins[1], season_b.wins[1])
    assert float(np.mean(season_a.wins[1])) == pytest.approx(1.0)
    assert float(np.mean(season_a.playoffs[1])) == pytest.approx(1.0)
    assert float(np.mean(season_a.title[1])) == pytest.approx(1.0)
    assert projections["t1_QB0"].projection_status == "consensus"


def test_later_week_tie_uses_updated_simulated_points_for() -> None:
    snapshot = make_snapshot()
    rosters = [
        snapshot.rosters[0].model_copy(update={"points_for": 0.0}),
        snapshot.rosters[1].model_copy(update={"points_for": 100.0}),
    ]
    week_eight = [
        Matchup(
            week=8,
            roster_id=roster.roster_id,
            matchup_id=2,
            players=roster.player_ids,
            starters=roster.starters,
            players_points={},
        )
        for roster in rosters
    ]
    snapshot = snapshot.model_copy(
        update={"rosters": rosters, "matchups": [*snapshot.matchups, *week_eight]}
    )
    artifact = make_artifact(pools={"default": [0.0]}, sigma_default=0.0)
    model = DistributionModel(artifact)
    ids = sorted(snapshot.players)
    week_seven_draws = np.zeros((1, len(ids)), dtype=np.float64)
    week_seven_draws[0, ids.index("t1_QB0")] = 200.0
    draws = {
        7: week_seven_draws,
        8: np.zeros_like(week_seven_draws),
        -1: np.zeros_like(week_seven_draws),
    }
    result = simulate_season(snapshot, model, n=1, draws_by_week=draws)
    assert result.wins[1][0] == 2.0
    assert result.wins[2][0] == 0.0


def test_unpaired_roster_does_not_accumulate_standings_points_for() -> None:
    snapshot = make_snapshot()
    roster_one = snapshot.rosters[0].model_copy(update={"points_for": 0.0})
    roster_two = snapshot.rosters[1].model_copy(update={"points_for": 100.0})
    roster_three = roster_one.model_copy(update={"roster_id": 3, "points_for": 0.0})
    roster_three_week_eight = Matchup(
        week=8,
        roster_id=3,
        matchup_id=2,
        players=roster_three.player_ids,
        starters=roster_three.starters,
        players_points={},
    )
    roster_two_week_eight = Matchup(
        week=8,
        roster_id=2,
        matchup_id=2,
        players=roster_two.player_ids,
        starters=roster_two.starters,
        players_points={},
    )
    snapshot = snapshot.model_copy(
        update={
            "rosters": [roster_one, roster_two, roster_three],
            "matchups": [*snapshot.matchups, roster_two_week_eight, roster_three_week_eight],
        }
    )
    artifact = make_artifact(pools={"default": [0.0]}, sigma_default=0.0)
    model = DistributionModel(artifact)
    ids = sorted(snapshot.players)
    week_seven_draws = np.zeros((1, len(ids)), dtype=np.float64)
    week_seven_draws[0, ids.index("t1_QB0")] = 200.0
    draws = {
        7: week_seven_draws,
        8: np.zeros_like(week_seven_draws),
        -1: np.zeros_like(week_seven_draws),
    }
    result = simulate_season(snapshot, model, n=1, draws_by_week=draws)
    assert result.wins[2][0] == 1.0
    assert result.wins[3][0] == 0.0


def test_simulate_season_rejects_unsupported_playoff_count() -> None:
    rules = make_rules(num_teams=3, playoff_teams=3)
    snapshot = make_snapshot(rules=rules)
    third_roster = snapshot.rosters[0].model_copy(update={"roster_id": 3})
    snapshot = snapshot.model_copy(update={"rosters": [*snapshot.rosters, third_roster]})
    model = DistributionModel(make_artifact())
    with pytest.raises(UnsupportedLeagueFormat, match="unsupported playoff team count: 3"):
        simulate_season(snapshot, model, n=1)


def test_simulate_season_rejects_unknown_scoring_keys() -> None:
    bad_rules = make_rules(
        scoring_settings={"rec": 1.0, "mystery_stat": 3.0},
    )
    snapshot = make_snapshot(rules=bad_rules)
    artifact = make_artifact()
    model = DistributionModel(artifact)
    with pytest.raises(UnsupportedLeagueFormat):
        simulate_season(snapshot, model, {}, "optimal", 10, 1)
