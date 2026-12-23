from __future__ import annotations

from collections.abc import Sequence

import pytest

from ffkb.decide.points_draft import rank_points_draft_candidates
from ffkb.domain.models import LeagueRules, Player, PlayerWeekProjection, Position
from ffkb.domain.points import PlayoffRoundInput, evaluate_playoff_points

ROSTER = ["QB1", "RB1", "WR1", "TE1", "WR2"]
WEEK_MEANS = {
    "QB1": 20.0,
    "RB1": 15.0,
    "WR1": 14.0,
    "TE1": 12.0,
    "WR2": 10.0,
}
WEEKS = [19, 20, 21, 22]


def make_rules() -> LeagueRules:
    return LeagueRules(
        season=2026,
        league_id="points-draft-test",
        num_teams=12,
        roster_positions=["QB", "RB", "WR", "TE", "FLEX"],
        scoring_settings={"pass_yd": 0.04, "pass_td": 4.0},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
    )


def make_player(player_id: str, position: Position) -> Player:
    return Player(
        player_id=player_id,
        name=player_id,
        team="T1",
        position=position,
        status="ACTIVE",
        bye_week=None,
    )


def make_projection(player_id: str, week: int, mean: float) -> PlayerWeekProjection:
    return PlayerWeekProjection(
        player_id=player_id,
        week=week,
        mean=mean,
        source_means={"p": mean},
        source_count=1,
        agreement_sd=None,
        availability_probability=1.0,
        projection_status="ok",
    )


def make_players() -> dict[str, Player]:
    return {
        "QB1": make_player("QB1", "QB"),
        "RB1": make_player("RB1", "RB"),
        "WR1": make_player("WR1", "WR"),
        "WR2": make_player("WR2", "WR"),
        "TE1": make_player("TE1", "TE"),
        "FA1": make_player("FA1", "WR"),
        "FA2": make_player("FA2", "WR"),
    }


def make_rounds(candidate_means: dict[str, Sequence[float]]) -> list[PlayoffRoundInput]:
    pool_ids = {"QB1", "RB1", "WR1", "WR2", "TE1", "FA1", "FA2"}
    rounds: list[PlayoffRoundInput] = []
    for round_index, week in enumerate(WEEKS):
        projections: dict[str, PlayerWeekProjection] = {
            pid: make_projection(pid, week, mean) for pid, mean in WEEK_MEANS.items()
        }
        for pid, means in candidate_means.items():
            projections[pid] = make_projection(pid, week, means[round_index])
        rounds.append(
            PlayoffRoundInput(
                round_index=round_index,
                week=week,
                eligible_player_ids=frozenset(pool_ids),
                projections=projections,
            )
        )
    return rounds


def baseline_cumulative(rounds: Sequence[PlayoffRoundInput]) -> float:
    evaluation = evaluate_playoff_points(ROSTER, make_players(), make_rules(), rounds)
    return sum(result.raw_expected_points for result in evaluation.round_results)


def test_candidate_improving_only_one_round() -> None:
    rounds = make_rounds({"FA1": [5.0, 5.0, 30.0, 5.0]})
    result = rank_points_draft_candidates(ROSTER, ["FA1"], make_players(), make_rules(), rounds)
    assert result.baseline_cumulative_points == baseline_cumulative(rounds)
    assert len(result.candidates) == 1
    row = result.candidates[0]
    assert row.player_id == "FA1"
    assert row.round_raw_deltas == (0.0, 0.0, 20.0, 0.0)
    assert row.delta_cumulative_points == pytest.approx(20.0)
    assert row.cumulative_after == pytest.approx(result.baseline_cumulative_points + 20.0)


def test_two_candidates_ranked_correctly() -> None:
    rounds = make_rounds({"FA1": [5.0, 5.0, 30.0, 5.0], "FA2": [5.0, 20.0, 5.0, 5.0]})
    result = rank_points_draft_candidates(
        ROSTER, ["FA2", "FA1"], make_players(), make_rules(), rounds
    )
    assert [row.player_id for row in result.candidates] == ["FA1", "FA2"]
    assert result.candidates[0].delta_cumulative_points == pytest.approx(20.0)
    assert result.candidates[1].delta_cumulative_points == pytest.approx(10.0)
    assert result.candidates[0].round_raw_deltas == (0.0, 0.0, 20.0, 0.0)
    assert result.candidates[1].round_raw_deltas == (0.0, 10.0, 0.0, 0.0)


def test_exact_tie_broken_by_player_id() -> None:
    rounds = make_rounds({"FA1": [5.0, 5.0, 20.0, 5.0], "FA2": [5.0, 5.0, 20.0, 5.0]})
    result = rank_points_draft_candidates(
        ROSTER, ["FA2", "FA1"], make_players(), make_rules(), rounds
    )
    assert [row.player_id for row in result.candidates] == ["FA1", "FA2"]
    assert result.candidates[0].delta_cumulative_points == pytest.approx(
        result.candidates[1].delta_cumulative_points
    )


def test_duplicate_candidate_evaluated_once() -> None:
    rounds = make_rounds({"FA1": [5.0, 5.0, 30.0, 5.0]})
    result = rank_points_draft_candidates(
        ROSTER, ["FA1", "FA1", "FA1"], make_players(), make_rules(), rounds
    )
    assert len(result.candidates) == 1
    assert result.candidates[0].player_id == "FA1"


def test_unknown_and_rostered_candidates_rejected() -> None:
    rounds = make_rounds({"FA1": [5.0, 5.0, 30.0, 5.0]})
    with pytest.raises(ValueError) as exc:
        rank_points_draft_candidates(
            ROSTER, ["FA1", "NOPE", "QB1"], make_players(), make_rules(), rounds
        )
    message = str(exc.value)
    assert "NOPE" in message
    assert "QB1" in message


def test_empty_candidate_pool() -> None:
    rounds = make_rounds({})
    result = rank_points_draft_candidates(ROSTER, [], make_players(), make_rules(), rounds)
    assert result.baseline_cumulative_points == baseline_cumulative(rounds)
    assert result.candidates == ()


def test_four_round_deltas_present() -> None:
    rounds = make_rounds({"FA1": [5.0, 5.0, 30.0, 5.0]})
    result = rank_points_draft_candidates(ROSTER, ["FA1"], make_players(), make_rules(), rounds)
    assert len(result.candidates[0].round_raw_deltas) == 4


def test_deterministic_output() -> None:
    rounds = make_rounds({"FA1": [5.0, 5.0, 30.0, 5.0], "FA2": [5.0, 20.0, 5.0, 5.0]})
    players = make_players()
    rules = make_rules()
    first = rank_points_draft_candidates(ROSTER, ["FA2", "FA1"], players, rules, rounds)
    second = rank_points_draft_candidates(ROSTER, ["FA2", "FA1"], players, rules, rounds)
    assert first == second


def test_fixed_roster_unchanged() -> None:
    rounds = make_rounds({"FA1": [5.0, 5.0, 30.0, 5.0]})
    roster = list(ROSTER)
    rank_points_draft_candidates(roster, ["FA1"], make_players(), make_rules(), rounds)
    assert roster == ROSTER


def test_tiny_raw_delta_difference_ranks_by_delta_not_player_id() -> None:
    ulp_step = 2.0**-40
    rounds = make_rounds({"FA1": [0.0, 0.0, 10.5, 0.0], "FA2": [0.0, 0.0, 10.5 + ulp_step, 0.0]})
    result = rank_points_draft_candidates(
        ROSTER, ["FA1", "FA2"], make_players(), make_rules(), rounds
    )
    larger = result.candidates[0]
    smaller = result.candidates[1]
    assert [row.player_id for row in result.candidates] == ["FA2", "FA1"]
    assert larger.delta_cumulative_points - smaller.delta_cumulative_points == ulp_step
    assert larger.delta_cumulative_points - smaller.delta_cumulative_points < 1e-6
    assert round(larger.delta_cumulative_points, 6) == round(smaller.delta_cumulative_points, 6)


def test_no_actual_points_in_result() -> None:
    rounds = make_rounds({"FA1": [5.0, 5.0, 30.0, 5.0]})
    result = rank_points_draft_candidates(ROSTER, ["FA1"], make_players(), make_rules(), rounds)
    row = result.candidates[0]
    assert set(type(row).model_fields) == {
        "player_id",
        "cumulative_after",
        "delta_cumulative_points",
        "round_raw_deltas",
    }
    assert set(type(result).model_fields) == {"baseline_cumulative_points", "candidates"}
