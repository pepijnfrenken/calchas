from __future__ import annotations

from collections.abc import Sequence

import pytest

from ffkb.decide import points_draft_sequence
from ffkb.decide.points_draft import PointsDraftCandidate, PointsDraftEvaluation
from ffkb.domain.models import LeagueRules, Player, PlayerWeekProjection, Position
from ffkb.domain.points import PlayoffRoundInput, evaluate_playoff_points

ROSTER = ["QB1", "RB1", "WR1", "TE1", "WR2"]
WEEK_MEANS = {"QB1": 20.0, "RB1": 15.0, "WR1": 14.0, "TE1": 12.0, "WR2": 10.0}
WEEKS = [19, 20, 21, 22]


def make_rules() -> LeagueRules:
    return LeagueRules(
        season=2026,
        league_id="points-draft-sequence-test",
        num_teams=12,
        roster_positions=["QB", "RB", "WR", "TE", "FLEX"],
        scoring_settings={"pass_yd": 0.04, "pass_td": 4.0},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
    )


def make_players(candidate_ids: Sequence[str]) -> dict[str, Player]:
    positions: dict[str, Position] = {
        "QB1": "QB",
        "RB1": "RB",
        "WR1": "WR",
        "WR2": "WR",
        "TE1": "TE",
    }
    positions.update({player_id: "WR" for player_id in candidate_ids})
    return {
        player_id: Player(
            player_id=player_id,
            name=player_id,
            team="T1",
            position=position,
            status="ACTIVE",
            bye_week=None,
        )
        for player_id, position in positions.items()
    }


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


def make_rounds(candidate_means: dict[str, Sequence[float]]) -> list[PlayoffRoundInput]:
    pool_ids = set(ROSTER) | set(candidate_means)
    rounds: list[PlayoffRoundInput] = []
    for round_index, week in enumerate(WEEKS):
        projections = {
            player_id: make_projection(player_id, week, mean)
            for player_id, mean in WEEK_MEANS.items()
        }
        projections.update(
            {
                player_id: make_projection(player_id, week, means[round_index])
                for player_id, means in candidate_means.items()
            }
        )
        rounds.append(
            PlayoffRoundInput(
                round_index=round_index,
                week=week,
                eligible_player_ids=frozenset(pool_ids),
                projections=projections,
            )
        )
    return rounds


def test_revalues_each_pick_and_changes_second_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
    responses = [
        PointsDraftEvaluation(
            baseline_cumulative_points=100.0,
            candidates=(
                PointsDraftCandidate(
                    player_id="A",
                    cumulative_after=110.0,
                    delta_cumulative_points=10.0,
                    round_raw_deltas=(1.0, 2.0, 3.0, 4.0),
                ),
                PointsDraftCandidate(
                    player_id="B",
                    cumulative_after=109.0,
                    delta_cumulative_points=9.0,
                    round_raw_deltas=(0.0, 0.0, 0.0, 9.0),
                ),
                PointsDraftCandidate(
                    player_id="C",
                    cumulative_after=108.0,
                    delta_cumulative_points=8.0,
                    round_raw_deltas=(0.0, 0.0, 0.0, 8.0),
                ),
            ),
        ),
        PointsDraftEvaluation(
            baseline_cumulative_points=110.0,
            candidates=(
                PointsDraftCandidate(
                    player_id="C",
                    cumulative_after=117.0,
                    delta_cumulative_points=7.0,
                    round_raw_deltas=(1.0, 2.0, 1.0, 3.0),
                ),
                PointsDraftCandidate(
                    player_id="B",
                    cumulative_after=116.0,
                    delta_cumulative_points=6.0,
                    round_raw_deltas=(1.0, 1.0, 2.0, 2.0),
                ),
            ),
        ),
        PointsDraftEvaluation(
            baseline_cumulative_points=120.0,
            candidates=(
                PointsDraftCandidate(
                    player_id="B",
                    cumulative_after=120.0,
                    delta_cumulative_points=0.0,
                    round_raw_deltas=(0.0, 0.0, 0.0, 0.0),
                ),
            ),
        ),
    ]

    def rank(roster, candidates, players, rules, rounds):
        calls.append((tuple(roster), tuple(candidates)))
        return responses[len(calls) - 1]

    monkeypatch.setattr(points_draft_sequence, "rank_points_draft_candidates", rank)
    result = points_draft_sequence.build_points_draft_sequence(
        ROSTER, ["A", "B", "C"], {}, make_rules(), [], 4
    )

    assert [row.player_id for row in result.picks] == ["A", "C"]
    assert [row.delta_at_pick for row in result.picks] == [10.0, 7.0]
    assert [row.cumulative_after for row in result.picks] == [110.0, 117.0]
    assert calls == [
        (tuple(ROSTER), ("A", "B", "C")),
        (tuple([*ROSTER, "A"]), ("B", "C")),
        (tuple([*ROSTER, "A", "C"]), ("B",)),
    ]
    assert result.stopped_reason == "no_positive_value"


def test_exact_tie_uses_player_id_and_duplicate_is_evaluated_once() -> None:
    candidates = ["B", "A", "A"]
    players = make_players(candidates)
    rounds = make_rounds({"A": [20.0] * 4, "B": [20.0] * 4})
    result = points_draft_sequence.build_points_draft_sequence(
        ROSTER, candidates, players, make_rules(), rounds, 2
    )

    assert [pick.player_id for pick in result.picks] == ["A", "B"]


def test_nonpositive_candidate_stops_without_picks() -> None:
    players = make_players(["A"])
    rounds = make_rounds({"A": [5.0] * 4})
    result = points_draft_sequence.build_points_draft_sequence(
        ROSTER, ["A"], players, make_rules(), rounds, 2
    )

    assert result.picks == ()
    assert result.stopped_reason == "no_positive_value"


def test_pick_limit_and_raw_totals_match_selected_roster() -> None:
    players = make_players(["A", "B"])
    rounds = make_rounds({"A": [30.0] * 4, "B": [25.0] * 4})
    result = points_draft_sequence.build_points_draft_sequence(
        ROSTER, ["A", "B"], players, make_rules(), rounds, 1
    )
    expected = evaluate_playoff_points([*ROSTER, "A"], players, make_rules(), rounds)
    expected_raw = sum(row.raw_expected_points for row in expected.round_results)

    assert result.stopped_reason == "pick_limit"
    assert result.final_cumulative_points == expected_raw
    assert result.picks[0].cumulative_after == expected_raw
    assert result.picks[0].step == 1
    assert len(result.picks[0].round_raw_deltas) == 4


def test_no_candidates_stops_without_picks() -> None:
    result = points_draft_sequence.build_points_draft_sequence(
        ROSTER, [], make_players([]), make_rules(), make_rounds({}), 2
    )

    assert result.stopped_reason == "no_candidates"
    assert result.picks == ()


@pytest.mark.parametrize("max_picks", [0, -1, True, False])
def test_max_picks_requires_positive_non_bool_integer(max_picks: int) -> None:
    with pytest.raises(ValueError, match="max_picks"):
        points_draft_sequence.build_points_draft_sequence(
            ROSTER, [], make_players([]), make_rules(), make_rounds({}), max_picks
        )


def test_output_is_deterministic() -> None:
    players = make_players(["A", "B"])
    rounds = make_rounds({"A": [30.0] * 4, "B": [25.0] * 4})
    first = points_draft_sequence.build_points_draft_sequence(
        ROSTER, ["B", "A"], players, make_rules(), rounds, 2
    )
    second = points_draft_sequence.build_points_draft_sequence(
        ROSTER, ["B", "A"], players, make_rules(), rounds, 2
    )

    assert first == second
    assert set(type(first).model_fields) == {
        "baseline_cumulative_points",
        "final_cumulative_points",
        "stopped_reason",
        "picks",
    }
