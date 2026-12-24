from __future__ import annotations

import inspect

import pytest

from ffkb.domain.models import LeagueRules, Player, PlayerWeekProjection, Position
from ffkb.domain.points import (
    PlayoffRoundInput,
    evaluate_playoff_points,
    evaluate_playoff_round,
)


def make_rules() -> LeagueRules:
    return LeagueRules(
        season=2024,
        league_id="test_playoffs",
        num_teams=12,
        roster_positions=["QB", "RB", "WR", "TE", "FLEX"],
        scoring_settings={"pass_yd": 0.04, "pass_td": 4.0},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
    )


def make_player(
    player_id: str,
    position: Position,
    team: str = "T1",
) -> Player:
    return Player(
        player_id=player_id,
        name=player_id,
        team=team,
        position=position,
        status="ACTIVE",
        bye_week=None,
    )


def make_projection(
    player_id: str,
    week: int,
    mean: float,
    avail: float = 1.0,
    status: str = "ok",
) -> PlayerWeekProjection:
    return PlayerWeekProjection(
        player_id=player_id,
        week=week,
        mean=mean,
        source_means={"p": mean},
        source_count=1,
        agreement_sd=None,
        availability_probability=avail,
        projection_status=status,
    )


def make_standard_pool() -> dict[str, Player]:
    return {
        "QB1": make_player("QB1", "QB", team="KC"),
        "QB2": make_player("QB2", "QB", team="BUF"),
        "RB1": make_player("RB1", "RB", team="SF"),
        "RB2": make_player("RB2", "RB", team="BAL"),
        "WR1": make_player("WR1", "WR", team="DET"),
        "WR2": make_player("WR2", "WR", team="PHI"),
        "TE1": make_player("TE1", "TE", team="KC"),
        "TE2": make_player("TE2", "TE", team="DET"),
    }


def reindexed_round(
    base: PlayoffRoundInput,
    round_index: int,
    week: int,
) -> PlayoffRoundInput:
    return PlayoffRoundInput(
        round_index=round_index,
        week=week,
        eligible_player_ids=base.eligible_player_ids,
        projections={
            pid: proj.model_copy(update={"week": week}) for pid, proj in base.projections.items()
        },
    )


def valid_rounds(base: PlayoffRoundInput) -> list[PlayoffRoundInput]:
    return [reindexed_round(base, i, 19 + i) for i in range(4)]


def test_four_round_fixture_and_cumulative_arithmetic() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "QB2", "RB1", "RB2", "WR1", "WR2", "TE1", "TE2"]

    rounds = [
        PlayoffRoundInput(
            round_index=0,
            week=19,
            eligible_player_ids=frozenset(roster_ids),
            projections={
                "QB1": make_projection("QB1", 19, 20.0),
                "QB2": make_projection("QB2", 19, 15.0),
                "RB1": make_projection("RB1", 19, 12.0),
                "RB2": make_projection("RB2", 19, 10.0),
                "WR1": make_projection("WR1", 19, 14.0),
                "WR2": make_projection("WR2", 19, 8.0),
                "TE1": make_projection("TE1", 19, 11.0),
                "TE2": make_projection("TE2", 19, 7.0),
            },
        ),
        PlayoffRoundInput(
            round_index=1,
            week=20,
            eligible_player_ids=frozenset(roster_ids),
            projections={
                "QB1": make_projection("QB1", 20, 22.0),
                "QB2": make_projection("QB2", 20, 18.0),
                "RB1": make_projection("RB1", 20, 10.0),
                "RB2": make_projection("RB2", 20, 16.0),
                "WR1": make_projection("WR1", 20, 15.0),
                "WR2": make_projection("WR2", 20, 9.0),
                "TE1": make_projection("TE1", 20, 13.0),
                "TE2": make_projection("TE2", 20, 8.0),
            },
        ),
        PlayoffRoundInput(
            round_index=2,
            week=21,
            eligible_player_ids=frozenset(roster_ids),
            projections={
                "QB1": make_projection("QB1", 21, 25.0),
                "QB2": make_projection("QB2", 21, 20.0),
                "RB1": make_projection("RB1", 21, 15.0),
                "RB2": make_projection("RB2", 21, 14.0),
                "WR1": make_projection("WR1", 21, 18.0),
                "WR2": make_projection("WR2", 21, 12.0),
                "TE1": make_projection("TE1", 21, 10.0),
                "TE2": make_projection("TE2", 21, 9.0),
            },
        ),
        PlayoffRoundInput(
            round_index=3,
            week=22,
            eligible_player_ids=frozenset(roster_ids),
            projections={
                "QB1": make_projection("QB1", 22, 28.0),
                "QB2": make_projection("QB2", 22, 21.0),
                "RB1": make_projection("RB1", 22, 18.0),
                "RB2": make_projection("RB2", 22, 11.0),
                "WR1": make_projection("WR1", 22, 20.0),
                "WR2": make_projection("WR2", 22, 10.0),
                "TE1": make_projection("TE1", 22, 12.0),
                "TE2": make_projection("TE2", 22, 6.0),
            },
        ),
    ]

    result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=rounds,
    )

    assert len(result.round_results) == 4
    expected_r0 = 20.0 + 12.0 + 14.0 + 11.0 + 10.0
    expected_r1 = 22.0 + 16.0 + 15.0 + 13.0 + 10.0
    expected_r2 = 25.0 + 15.0 + 18.0 + 10.0 + 14.0
    expected_r3 = 28.0 + 18.0 + 20.0 + 12.0 + 11.0

    assert result.round_results[0].expected_points == round(expected_r0, 6)
    assert result.round_results[1].expected_points == round(expected_r1, 6)
    assert result.round_results[2].expected_points == round(expected_r2, 6)
    assert result.round_results[3].expected_points == round(expected_r3, 6)

    expected_total = round(expected_r0 + expected_r1 + expected_r2 + expected_r3, 6)
    assert result.cumulative_points == expected_total


def test_weekly_lineup_changes_with_projections() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]

    round0 = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 14.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    round1 = PlayoffRoundInput(
        round_index=1,
        week=20,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 20, 20.0),
            "RB1": make_projection("RB1", 20, 15.0),
            "RB2": make_projection("RB2", 20, 5.0),
            "WR1": make_projection("WR1", 20, 12.0),
            "WR2": make_projection("WR2", 20, 16.0),
            "TE1": make_projection("TE1", 20, 10.0),
        },
    )
    eval_result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=[
            reindexed_round(round0, 0, 19),
            reindexed_round(round1, 1, 20),
            reindexed_round(round0, 2, 21),
            reindexed_round(round1, 3, 22),
        ],
    )
    starters_r0 = set(eval_result.round_results[0].lineup.player_ids)
    starters_r1 = set(eval_result.round_results[1].lineup.player_ids)
    assert "RB2" in starters_r0
    assert "WR2" not in starters_r0
    assert "WR2" in starters_r1
    assert "RB2" not in starters_r1


def test_deterministic_tie_break() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]

    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 10.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    eval_result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    starters = eval_result.round_results[0].lineup.player_ids
    assert "RB2" in starters
    assert "WR2" not in starters


def test_bye_player_excluded() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]

    eligible = frozenset(roster_ids) - {"RB1"}
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=eligible,
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 30.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    eval_result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    starters = set(eval_result.round_results[0].lineup.player_ids)
    assert "RB1" not in starters
    assert "WR2" in starters


def test_eliminated_player_excluded() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]

    eligible = frozenset(roster_ids) - {"WR1"}
    round_in = PlayoffRoundInput(
        round_index=1,
        week=20,
        eligible_player_ids=eligible,
        projections={
            "QB1": make_projection("QB1", 20, 20.0),
            "RB1": make_projection("RB1", 20, 15.0),
            "RB2": make_projection("RB2", 20, 10.0),
            "WR1": make_projection("WR1", 20, 25.0),
            "WR2": make_projection("WR2", 20, 8.0),
            "TE1": make_projection("TE1", 20, 10.0),
        },
    )
    eval_result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    starters = set(eval_result.round_results[0].lineup.player_ids)
    assert "WR1" not in starters
    assert "WR2" in starters


def test_unavailable_player_excluded() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]

    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 25.0, avail=0.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    eval_result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    starters = set(eval_result.round_results[0].lineup.player_ids)
    assert "RB1" not in starters
    assert "WR2" in starters


def test_no_transaction_mutation() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]
    roster_copy = list(roster_ids)

    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    eval_result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    assert roster_ids == roster_copy
    for r in eval_result.round_results:
        for pid in r.lineup.player_ids:
            assert pid in roster_ids


def test_no_actual_point_argument() -> None:
    sig_eval = inspect.signature(evaluate_playoff_points)
    param_names = set(sig_eval.parameters.keys())
    assert "actual_points" not in param_names
    assert "actuals" not in param_names
    assert "stats" not in param_names
    assert "actual_stats" not in param_names

    sig_input = inspect.signature(PlayoffRoundInput)
    input_params = set(sig_input.parameters.keys())
    assert "actual_points" not in input_params
    assert "actuals" not in input_params
    assert "stats" not in input_params


def test_missing_legal_lineup_raises() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]

    round_broken = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids) - {"QB1"},
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    round_ok = PlayoffRoundInput(
        round_index=1,
        week=20,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 20, 20.0),
            "RB1": make_projection("RB1", 20, 15.0),
            "RB2": make_projection("RB2", 20, 10.0),
            "WR1": make_projection("WR1", 20, 12.0),
            "WR2": make_projection("WR2", 20, 8.0),
            "TE1": make_projection("TE1", 20, 10.0),
        },
    )

    with pytest.raises(ValueError, match="no legal lineup for playoff round 0"):
        evaluate_playoff_points(
            roster_player_ids=roster_ids,
            players=players,
            rules=rules,
            rounds=[
                reindexed_round(round_broken, 0, 19),
                reindexed_round(round_ok, 1, 20),
                reindexed_round(round_ok, 2, 21),
                reindexed_round(round_ok, 3, 22),
            ],
        )


def test_requires_four_rounds() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]
    round_ok = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    with pytest.raises(ValueError, match="expected exactly 4 playoff rounds"):
        evaluate_playoff_points(
            roster_player_ids=roster_ids,
            players=players,
            rules=rules,
            rounds=[round_ok, round_ok],
        )


def test_rejects_duplicate_roster_ids() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    with pytest.raises(ValueError, match="duplicate"):
        evaluate_playoff_points(
            roster_player_ids=roster_ids,
            players=players,
            rules=rules,
            rounds=valid_rounds(round_in),
        )


def test_rejects_projection_key_mismatch() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RBX": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    with pytest.raises(ValueError, match=r"does not match projection\.player_id"):
        evaluate_playoff_points(
            roster_player_ids=roster_ids,
            players=players,
            rules=rules,
            rounds=valid_rounds(round_in),
        )


def test_rejects_projection_week_mismatch() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 18, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    rounds = [round_in] + [reindexed_round(round_in, i, 19 + i) for i in range(1, 4)]
    with pytest.raises(ValueError, match="expected round week 19"):
        evaluate_playoff_points(
            roster_player_ids=roster_ids,
            players=players,
            rules=rules,
            rounds=rounds,
        )


def test_rejects_repeated_round_index() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    rounds = [
        reindexed_round(round_in, 0, 19),
        reindexed_round(round_in, 1, 20),
        reindexed_round(round_in, 1, 21),
        reindexed_round(round_in, 3, 22),
    ]
    with pytest.raises(ValueError, match="expected round_index 2"):
        evaluate_playoff_points(
            roster_player_ids=roster_ids,
            players=players,
            rules=rules,
            rounds=rounds,
        )


def test_rejects_duplicate_week() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    rounds = [
        reindexed_round(round_in, 0, 19),
        reindexed_round(round_in, 1, 20),
        reindexed_round(round_in, 2, 20),
        reindexed_round(round_in, 3, 22),
    ]
    with pytest.raises(ValueError, match="strictly increasing"):
        evaluate_playoff_points(
            roster_player_ids=roster_ids,
            players=players,
            rules=rules,
            rounds=rounds,
        )


def test_rejects_out_of_order_weeks() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    rounds = [
        reindexed_round(round_in, 0, 19),
        reindexed_round(round_in, 1, 21),
        reindexed_round(round_in, 2, 20),
        reindexed_round(round_in, 3, 22),
    ]
    with pytest.raises(ValueError, match="strictly increasing"):
        evaluate_playoff_points(
            roster_player_ids=roster_ids,
            players=players,
            rules=rules,
            rounds=rounds,
        )


def test_tie_break_prefers_lexicographically_smallest_sequence() -> None:
    rules = LeagueRules(
        season=2024,
        league_id="test_tiebreak",
        num_teams=12,
        roster_positions=["QB", "WR", "WR", "WR"],
        scoring_settings={"pass_yd": 0.04, "pass_td": 4.0},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
    )
    players = {
        "a": make_player("a", "QB"),
        "b": make_player("b", "WR"),
        "z": make_player("z", "WR"),
        "za": make_player("za", "WR"),
        "zz": make_player("zz", "WR"),
    }
    roster_ids = list(players)
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={pid: make_projection(pid, 19, 5.0) for pid in roster_ids},
    )
    result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    assert sorted(result.round_results[0].lineup.player_ids) == ["a", "b", "z", "za"]


def test_near_tie_uses_unrounded_scores() -> None:
    rules = LeagueRules(
        season=2024,
        league_id="test_near_tie",
        num_teams=12,
        roster_positions=["QB", "FLEX"],
        scoring_settings={"pass_yd": 0.04, "pass_td": 4.0},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
    )
    players = {
        "q": make_player("q", "QB"),
        "m": make_player("m", "WR"),
        "z": make_player("z", "WR"),
    }
    roster_ids = list(players)
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "q": make_projection("q", 19, 1.0),
            "m": make_projection("m", 19, 9.0),
            "z": make_projection("z", 19, 9.0000000000001),
        },
    )
    result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    assert sorted(result.round_results[0].lineup.player_ids) == ["q", "z"]


def test_cumulative_rounds_only_the_sum() -> None:
    rules = LeagueRules(
        season=2024,
        league_id="test_fractional",
        num_teams=12,
        roster_positions=["QB", "WR"],
        scoring_settings={"pass_yd": 0.04, "pass_td": 4.0},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
    )
    players = {
        "QB1": make_player("QB1", "QB"),
        "WR1": make_player("WR1", "WR"),
    }
    roster_ids = ["QB1", "WR1"]
    mean = 1 / 3
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, mean),
            "WR1": make_projection("WR1", 19, mean),
        },
    )
    result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    weekly_raw = 2 * mean
    assert all(r.expected_points == round(weekly_raw, 6) for r in result.round_results)
    assert result.cumulative_points == round(4 * weekly_raw, 6)
    assert result.cumulative_points != sum(r.expected_points for r in result.round_results)


def test_raw_expected_points_is_unrounded_optimum() -> None:
    rules = LeagueRules(
        season=2024,
        league_id="test_raw_fractional",
        num_teams=12,
        roster_positions=["QB", "WR"],
        scoring_settings={"pass_yd": 0.04, "pass_td": 4.0},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
    )
    players = {
        "QB1": make_player("QB1", "QB"),
        "WR1": make_player("WR1", "WR"),
    }
    roster_ids = ["QB1", "WR1"]
    mean = 1 / 3
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, mean),
            "WR1": make_projection("WR1", 19, mean),
        },
    )
    result = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    raw = 2 * mean
    assert result.round_results[0].raw_expected_points == raw
    assert result.round_results[0].expected_points == round(raw, 6)
    assert result.round_results[0].raw_expected_points != result.round_results[0].expected_points


def test_evaluate_playoff_round_matches_playoff_points_round_zero() -> None:
    rules = make_rules()
    players = make_standard_pool()
    roster_ids = ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1"]
    round_in = PlayoffRoundInput(
        round_index=0,
        week=19,
        eligible_player_ids=frozenset(roster_ids),
        projections={
            "QB1": make_projection("QB1", 19, 20.0),
            "RB1": make_projection("RB1", 19, 15.0),
            "RB2": make_projection("RB2", 19, 10.0),
            "WR1": make_projection("WR1", 19, 12.0),
            "WR2": make_projection("WR2", 19, 8.0),
            "TE1": make_projection("TE1", 19, 10.0),
        },
    )
    full = evaluate_playoff_points(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        rounds=valid_rounds(round_in),
    )
    single = evaluate_playoff_round(
        roster_player_ids=roster_ids,
        players=players,
        rules=rules,
        round_input=reindexed_round(round_in, 0, 19),
    )
    assert single.lineup == full.round_results[0].lineup
    assert single.raw_expected_points == full.round_results[0].raw_expected_points
    assert single.expected_points == full.round_results[0].expected_points
