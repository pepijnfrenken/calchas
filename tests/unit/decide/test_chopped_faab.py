from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import numpy as np
import pytest

from ffkb.decide.chopped_faab import evaluate_chopped_bid_what_if
from ffkb.domain.chopped import init_chopped_league
from ffkb.domain.chopped_faab import init_chopped_faab_state
from ffkb.domain.models import LeagueRules, Player, PlayerWeekProjection, SnapshotManifest
from ffkb.domain.points import PlayoffRoundInput
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel


class FixedDrawModel:
    def __init__(self, values: dict[str, list[float]]) -> None:
        self.values = values
        self.calls: list[tuple[int, int, dict[str, float]]] = []

    def sample(
        self,
        snapshot: Snapshot,
        projections: dict[str, PlayerWeekProjection],
        n: int,
        seed: int,
    ) -> np.ndarray:
        self.calls.append((n, seed, dict(snapshot.actual_points)))
        ids = sorted(snapshot.players)
        return np.array(
            [[self.values[pid][i % len(self.values[pid])] for pid in ids] for i in range(n)],
            dtype=np.float64,
        )


class SeededDrawModel:
    def sample(
        self,
        snapshot: Snapshot,
        projections: dict[str, PlayerWeekProjection],
        n: int,
        seed: int,
    ) -> np.ndarray:
        return np.random.default_rng(seed).normal(size=(n, len(snapshot.players)))


def make_case(
    values: dict[str, list[float]] | None = None,
    actual_points: dict[str, float] | None = None,
) -> tuple[Any, Any, Any, Any, Any]:
    rules = LeagueRules(
        season=2026,
        league_id="chopped",
        num_teams=5,
        roster_positions=["QB"],
        scoring_settings={"pass_td": 4.0},
        playoff_teams=5,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
    )
    rosters = {team: (f"{team}-QB",) for team in "ABCDE"}
    league = init_chopped_league(rosters)
    state = init_chopped_faab_state(league, {team: 100 for team in rosters}, 1, 1)
    state = state.model_copy(update={"waiver_players": ("ADD",)})
    players = {
        pid: Player(
            player_id=pid,
            name=pid,
            team="SEA",
            position="QB",
            status="ACTIVE",
            bye_week=None,
        )
        for pid in [*(f"{team}-QB" for team in "ABCDE"), "ADD"]
    }
    player_values = values or {
        "A-QB": [5.0, 5.0],
        "B-QB": [10.0, 10.0],
        "C-QB": [11.0, 11.0],
        "D-QB": [12.0, 12.0],
        "E-QB": [13.0, 13.0],
        "ADD": [15.0, 15.0],
    }
    round_input = PlayoffRoundInput(
        round_index=0,
        week=15,
        eligible_player_ids=frozenset(players),
        projections={
            pid: PlayerWeekProjection(
                player_id=pid,
                week=15,
                mean=10.0,
                source_means={"provider": 10.0},
                source_count=1,
                agreement_sd=None,
                availability_probability=1.0,
                projection_status="ok",
            )
            for pid in players
        },
    )
    manifest = SnapshotManifest(
        snapshot_id="what-if",
        season=2026,
        week=15,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        league=rules,
        source_files={},
        complete=True,
        blocked_reasons=[],
    )
    snapshot = Snapshot(manifest=manifest, players=players, actual_points=actual_points or {})
    model = FixedDrawModel(player_values)
    return state, rules, round_input, snapshot, model


def run_what_if(case: tuple[Any, Any, Any, Any, Any], n: int = 2) -> Any:
    state, rules, round_input, snapshot, model = case
    return evaluate_chopped_bid_what_if(
        state, "A", "ADD", "A-QB", 20, "A", rules, round_input, snapshot, model, n, 7
    )


def test_known_survival_increase_and_expected_points_delta() -> None:
    result = run_what_if(make_case())
    assert result.samples == 2
    assert result.paired_samples == 2
    assert result.ambiguous_samples == 0
    assert result.survival_probability_before == 0.0
    assert result.survival_probability_after == 1.0
    assert result.delta_survival_probability == 1.0
    assert result.delta_expected_points == 10.0
    assert result.remaining_budget == 80


def test_ambiguous_boundary_draw_is_excluded_from_both_arms() -> None:
    values = {
        "A-QB": [5.0, 5.0],
        "B-QB": [10.0, 10.0],
        "C-QB": [11.0, 11.0],
        "D-QB": [12.0, 12.0],
        "E-QB": [13.0, 14.0],
        "ADD": [15.0, 10.0],
    }
    result = run_what_if(make_case(values), n=2)
    assert result.ambiguous_samples == 1
    assert result.paired_samples == 1
    assert result.survival_probability_before == 0.0
    assert result.survival_probability_after == 1.0


def test_all_ambiguous_returns_not_shown_probabilities() -> None:
    values = {
        "A-QB": [5.0],
        "B-QB": [5.0],
        "C-QB": [10.0],
        "D-QB": [12.0],
        "E-QB": [13.0],
        "ADD": [15.0],
    }
    result = run_what_if(make_case(values), n=1)
    assert result.paired_samples == 0
    assert result.ambiguous_samples == 1
    assert result.survival_probability_before is None
    assert result.survival_probability_after is None
    assert result.delta_survival_probability is None


def test_sampling_is_repeatable_and_receives_no_actual_points() -> None:
    case = make_case(actual_points={"ADD": 999.0, "A-QB": -100.0})
    first = run_what_if(case)
    second = run_what_if(case)
    assert first == second
    assert [call[1] for call in case[4].calls] == [7, 7]
    assert all(call[2] == {} for call in case[4].calls)


def test_different_seeds_can_change_expected_points_delta() -> None:
    case = make_case()
    state, rules, round_input, snapshot, _ = case
    seeded_model = cast(DistributionModel, SeededDrawModel())
    seeded_case = (state, rules, round_input, snapshot, seeded_model)
    first = run_what_if(seeded_case, n=32)
    repeated = run_what_if(seeded_case, n=32)
    second = evaluate_chopped_bid_what_if(
        state,
        "A",
        "ADD",
        "A-QB",
        20,
        "A",
        rules,
        round_input,
        snapshot,
        cast(DistributionModel, SeededDrawModel()),
        32,
        8,
    )
    assert first == repeated
    assert first.delta_expected_points != second.delta_expected_points


def test_rules_team_count_mismatch_is_rejected_before_sampling() -> None:
    state, rules, round_input, snapshot, model = make_case()
    mismatched_rules = rules.model_copy(update={"num_teams": 6})
    mismatched_manifest = snapshot.manifest.model_copy(update={"league": mismatched_rules})
    mismatched_snapshot = snapshot.model_copy(update={"manifest": mismatched_manifest})
    with pytest.raises(ValueError, match="rules team count must match FAAB state"):
        evaluate_chopped_bid_what_if(
            state,
            "A",
            "ADD",
            "A-QB",
            20,
            "A",
            mismatched_rules,
            round_input,
            mismatched_snapshot,
            model,
            2,
            7,
        )
    assert model.calls == []


def test_missing_roster_player_is_rejected() -> None:
    state, rules, round_input, snapshot, model = make_case()
    reduced_players = {key: value for key, value in snapshot.players.items() if key != "E-QB"}
    reduced = snapshot.model_copy(update={"players": reduced_players})
    with pytest.raises(ValueError, match="roster player E-QB"):
        evaluate_chopped_bid_what_if(
            state, "A", "ADD", "A-QB", 20, "A", rules, round_input, reduced, model, 2, 7
        )


def test_invalid_context_and_transition_inputs_are_rejected() -> None:
    state, rules, round_input, snapshot, model = make_case()
    call = evaluate_chopped_bid_what_if
    args = (state, "A", "ADD", "A-QB", 20, "A", rules, round_input, snapshot, model)
    with pytest.raises(ValueError, match="assumed winner"):
        call(*args[:5], "B", *args[6:], 2, 7)
    with pytest.raises(ValueError, match="n must be positive"):
        call(*args, 0, 7)
    with pytest.raises(ValueError, match="week"):
        call(*args[:7], round_input.model_copy(update={"week": 16}), snapshot, model, 2, 7)
    with pytest.raises(ValueError, match="league"):
        call(*args[:6], rules.model_copy(update={"league_id": "other"}), *args[7:], 2, 7)
    with pytest.raises(ValueError, match="exceeds remaining budget"):
        call(state, "A", "ADD", "A-QB", 101, "A", rules, round_input, snapshot, model, 2, 7)
    with pytest.raises(ValueError, match="not owned"):
        call(state, "A", "ADD", "B-QB", 20, "A", rules, round_input, snapshot, model, 2, 7)


def test_small_draw_run_and_exact_budget() -> None:
    result = run_what_if(make_case(), n=32)
    assert result.samples == 32
    assert result.remaining_budget == 80
