from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest

from ffkb.domain.chopped import (
    ChoppedAmbiguityError,
    init_chopped_league,
)
from ffkb.domain.models import LeagueRules, Player, PlayerWeekProjection, Position
from ffkb.domain.points import (
    PlayoffRoundInput,
    evaluate_playoff_points,
)
from ffkb.model.playoff_replay import (
    replay_chopped,
    replay_points,
)

CHOPPED_POSITIONS = ("SF", "RB", "WR", "FLEX", "FLEX", "FLEX", "BN")
POINTS_POSITIONS = ("SF", "RB", "WR", "FLEX", "FLEX", "BN")

FIVE_TEAMS: dict[str, tuple[str, ...]] = {
    "alpha": ("a-qb", "a-rb1", "a-wr1", "a-rb2", "a-wr2", "a-te"),
    "bravo": ("b-qb", "b-rb1", "b-wr1", "b-rb2", "b-wr2", "b-te"),
    "charlie": ("c-qb", "c-rb1", "c-wr1", "c-rb2", "c-wr2", "c-te"),
    "delta": ("d-qb", "d-rb1", "d-wr1", "d-rb2", "d-wr2", "d-te"),
    "echo": ("e-qb", "e-rb1", "e-wr1", "e-rb2", "e-wr2", "e-te"),
}

TWELVE_TEAMS: dict[str, tuple[str, ...]] = {
    f"team-{n:02d}": (
        f"t{n:02d}-qb",
        f"t{n:02d}-rb1",
        f"t{n:02d}-wr1",
        f"t{n:02d}-rb2",
        f"t{n:02d}-wr2",
        f"t{n:02d}-te",
    )
    for n in range(1, 13)
}


def make_rules(positions: Sequence[str], num_teams: int) -> LeagueRules:
    return LeagueRules(
        season=2024,
        league_id="test_replay",
        num_teams=num_teams,
        roster_positions=list(positions),
        scoring_settings={"pass_yd": 0.04, "pass_td": 4.0},
        playoff_teams=num_teams,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
        playoff_format="standard",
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


POSITION_BY_INDEX: tuple[Position, ...] = (
    "QB",
    "RB",
    "WR",
    "RB",
    "WR",
    "TE",
)


def team_players(roster: Sequence[str]) -> dict[str, Player]:
    starters = roster[:6]
    positions = {pid: POSITION_BY_INDEX[index] for index, pid in enumerate(starters)}
    return {pid: make_player(pid, positions[pid]) for pid in starters}


def all_players(rosters: Mapping[str, Sequence[str]]) -> dict[str, Player]:
    players: dict[str, Player] = {}
    for roster in rosters.values():
        players.update(team_players(roster))
    return players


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


def round_projections(
    rosters: Mapping[str, Sequence[str]],
    round_index: int,
    week: int,
    scores: Mapping[str, float],
) -> Mapping[str, PlayerWeekProjection]:
    projections: dict[str, PlayerWeekProjection] = {}
    for team, roster in rosters.items():
        target = scores.get(team, 0.0)
        starters = roster[:6]
        dominant = target - float(len(starters) - 1)
        projections[starters[0]] = make_projection(starters[0], week, dominant)
        for pid in starters[1:]:
            projections[pid] = make_projection(pid, week, 1.0)
    return projections


def build_rounds(
    rosters: Mapping[str, Sequence[str]],
    per_round_scores: Sequence[Mapping[str, float]],
) -> list[PlayoffRoundInput]:
    weeks = [19, 20, 21, 22]
    all_ids = frozenset(pid for roster in rosters.values() for pid in roster)
    return [
        PlayoffRoundInput(
            round_index=index,
            week=weeks[index],
            eligible_player_ids=all_ids,
            projections=round_projections(rosters, index, weeks[index], scores),
        )
        for index, scores in enumerate(per_round_scores)
    ]


def scored_survivors(survivors: Sequence[str]) -> dict[str, float]:
    return {team: float(100 - 5 * index) for index, team in enumerate(survivors)}


FIVE_ROUND_SCORES: list[dict[str, float]] = [
    {"alpha": 100.0, "bravo": 90.0, "charlie": 80.0, "delta": 70.0, "echo": 60.0},
    {"alpha": 101.0, "bravo": 95.0, "charlie": 88.0, "delta": 65.0},
    {"alpha": 99.0, "bravo": 96.0, "charlie": 90.0},
    {"alpha": 120.0, "bravo": 110.0},
]


def test_chopped_5_team_crowns_champion_with_exact_survivors() -> None:
    rules = make_rules(CHOPPED_POSITIONS, len(FIVE_TEAMS))
    players = all_players(FIVE_TEAMS)
    rounds = build_rounds(FIVE_TEAMS, FIVE_ROUND_SCORES)
    result = replay_chopped(init_chopped_league(FIVE_TEAMS), players, rules, rounds)
    assert len(result.rounds) == 4
    assert result.rounds[0].eliminated == ("echo",)
    assert result.rounds[0].survivors == ("alpha", "bravo", "charlie", "delta")
    assert result.rounds[1].eliminated == ("delta",)
    assert result.rounds[2].eliminated == ("charlie",)
    assert result.rounds[3].eliminated == ("bravo",)
    assert result.rounds[3].survivors == ("alpha",)
    assert result.rounds[3].champion == "alpha"
    assert result.league.champion == "alpha"
    assert result.league.finished


def test_chopped_per_round_scores_match_expected_domain_scores() -> None:
    rules = make_rules(CHOPPED_POSITIONS, len(FIVE_TEAMS))
    players = all_players(FIVE_TEAMS)
    rounds = build_rounds(FIVE_TEAMS, FIVE_ROUND_SCORES)
    result = replay_chopped(init_chopped_league(FIVE_TEAMS), players, rules, rounds)
    expected_round_scores = [
        "echo",
        "delta",
        "charlie",
        "bravo",
    ]
    for index, eliminated in enumerate(expected_round_scores):
        round_scores = FIVE_ROUND_SCORES[index]
        assert result.rounds[index].eliminated == (eliminated,)
        for team in result.rounds[index].survivors:
            eval_ = evaluate_playoff_points(FIVE_TEAMS[team], players, rules, rounds)
            assert eval_.round_results[index].expected_points == round_scores[team]


def test_chopped_12_team_crowns_one_champion() -> None:
    rules = make_rules(CHOPPED_POSITIONS, len(TWELVE_TEAMS))
    players = all_players(TWELVE_TEAMS)
    ordered = list(TWELVE_TEAMS)
    rounds = build_rounds(
        TWELVE_TEAMS,
        [
            scored_survivors(ordered),
            scored_survivors(ordered[:8]),
            scored_survivors(ordered[:4]),
            scored_survivors(ordered[:2]),
        ],
    )
    result = replay_chopped(init_chopped_league(TWELVE_TEAMS), players, rules, rounds)
    assert result.rounds[0].eliminated == tuple(ordered[8:])
    assert result.rounds[1].eliminated == tuple(ordered[4:8])
    assert result.rounds[2].eliminated == tuple(ordered[2:4])
    assert result.rounds[3].eliminated == (ordered[1],)
    assert result.league.champion == ordered[0]
    assert result.league.finished


def test_chopped_waiver_players_accumulate_once_and_faab_unchanged() -> None:
    rules = make_rules(CHOPPED_POSITIONS, len(FIVE_TEAMS))
    players = all_players(FIVE_TEAMS)
    rounds = build_rounds(FIVE_TEAMS, FIVE_ROUND_SCORES)
    result = replay_chopped(init_chopped_league(FIVE_TEAMS), players, rules, rounds)
    expected_waiver = (
        *FIVE_TEAMS["echo"],
        *FIVE_TEAMS["delta"],
        *FIVE_TEAMS["charlie"],
        *FIVE_TEAMS["bravo"],
    )
    assert result.league.waiver_players == expected_waiver
    assert all(round_.league.faab_budget == 1000 for round_ in result.rounds)
    assert result.league.faab_budget == 1000


def test_chopped_ambiguity_propagates() -> None:
    rules = make_rules(CHOPPED_POSITIONS, len(FIVE_TEAMS))
    players = all_players(FIVE_TEAMS)
    pre = init_chopped_league(FIVE_TEAMS)
    for scores in FIVE_ROUND_SCORES[:3]:
        pre = pre.advance_round(scores).league
    assert pre.survivors == ("alpha", "bravo")
    tied_round = {**FIVE_ROUND_SCORES[3], "alpha": 110.0, "bravo": 110.0}
    rounds = build_rounds(FIVE_TEAMS, [*FIVE_ROUND_SCORES[:3], tied_round])
    with pytest.raises(ChoppedAmbiguityError, match=r"round 4 champion boundary.*alpha.*bravo"):
        replay_chopped(pre, players, rules, rounds)


def test_chopped_never_evaluates_eliminated_team_without_later_lineup() -> None:
    rules = make_rules(CHOPPED_POSITIONS, len(FIVE_TEAMS))
    players = all_players(FIVE_TEAMS)
    rounds = build_rounds(FIVE_TEAMS, FIVE_ROUND_SCORES)
    echo_ids = set(FIVE_TEAMS["echo"])
    rounds[1] = rounds[1].model_copy(
        update={
            "projections": {
                pid: proj.model_copy(update={"projection_status": "none"})
                if pid in echo_ids
                else proj
                for pid, proj in rounds[1].projections.items()
            }
        }
    )
    result = replay_chopped(init_chopped_league(FIVE_TEAMS), players, rules, rounds)
    assert result.rounds[0].eliminated == ("echo",)
    assert "echo" not in result.rounds[1].survivors
    assert result.league.finished


def test_points_leaderboard_descending_and_fixed_rosters() -> None:
    rosters: dict[str, tuple[str, ...]] = {
        "team-a": ("a1", "a2", "a3", "a4", "a5"),
        "team-b": ("b1", "b2", "b3", "b4", "b5"),
        "team-c": ("c1", "c2", "c3", "c4", "c5"),
    }
    rules = make_rules(POINTS_POSITIONS, len(rosters))
    players = all_players(rosters)
    scores_by_round = [
        {"team-a": 100.0, "team-b": 80.0, "team-c": 110.0},
        {"team-a": 80.0, "team-b": 70.0, "team-c": 60.0},
        {"team-a": 70.0, "team-b": 60.0, "team-c": 120.0},
        {"team-a": 60.0, "team-b": 90.0, "team-c": 40.0},
    ]
    rounds = build_rounds(rosters, scores_by_round)
    result = replay_points(rosters, players, rules, rounds)
    assert [row.team for row in result.leaderboard] == ["team-c", "team-a", "team-b"]
    assert sorted(result.leaderboard, key=lambda row: -row.cumulative_points) == list(
        result.leaderboard
    )
    cumulative = {team: sum(scores[team] for scores in scores_by_round) for team in rosters}
    for row in result.leaderboard:
        assert row.cumulative_points == cumulative[row.team]
    assert set(result.evaluations) == set(rosters)
    assert rosters["team-a"] == ("a1", "a2", "a3", "a4", "a5")


def test_points_returns_all_tied_leaders_together() -> None:
    rosters: dict[str, tuple[str, ...]] = {
        "team-a": ("a1", "a2", "a3", "a4", "a5"),
        "team-b": ("b1", "b2", "b3", "b4", "b5"),
    }
    rules = make_rules(POINTS_POSITIONS, len(rosters))
    players = all_players(rosters)
    scores = [{"team-a": 100.0, "team-b": 100.0}] * 4
    rounds = build_rounds(rosters, scores)
    result = replay_points(rosters, players, rules, rounds)
    assert set(result.leaders) == {"team-a", "team-b"}
    top = max(result.leaderboard, key=lambda row: row.cumulative_points).cumulative_points
    assert all(result.evaluations[team].cumulative_points == top for team in result.leaders)


def test_points_rejects_empty_rosters() -> None:
    rules = make_rules(POINTS_POSITIONS, 0)
    players: dict[str, Player] = {}
    rounds = build_rounds({}, [{}] * 4)
    with pytest.raises(ValueError, match="at least one team"):
        replay_points({}, players, rules, rounds)


def test_points_rejects_duplicate_ownership() -> None:
    rosters: dict[str, tuple[str, ...]] = {
        "team-a": ("a1", "a2", "a3", "a4", "a5"),
        "team-b": ("a1", "b2", "b3", "b4", "b5"),
    }
    rules = make_rules(POINTS_POSITIONS, len(rosters))
    players = all_players(rosters)
    rounds = build_rounds(rosters, [{"team-a": 1.0, "team-b": 1.0}] * 4)
    with pytest.raises(ValueError, match=r"a1"):
        replay_points(rosters, players, rules, rounds)


def test_replay_points_no_actual_points_or_inferred_advancement_signature() -> None:
    import inspect

    sig = inspect.signature(replay_points)
    params = set(sig.parameters)
    assert "stats" not in params and "draft" not in params
