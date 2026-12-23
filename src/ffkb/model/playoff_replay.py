from __future__ import annotations

from collections.abc import Mapping, Sequence

from ffkb.domain.chopped import ChoppedLeague, ChoppedRound
from ffkb.domain.models import FrozenModel, LeagueRules, Player
from ffkb.domain.points import (
    PlayoffPointsEvaluation,
    PlayoffRoundInput,
    evaluate_playoff_points,
    evaluate_playoff_round,
    validate_playoff_schedule,
)


class ChoppedReplayResult(FrozenModel):
    rounds: tuple[ChoppedRound, ...]
    league: ChoppedLeague


class PointsLeaderboardRow(FrozenModel):
    team: str
    cumulative_points: float


class PointsReplayResult(FrozenModel):
    evaluations: Mapping[str, PlayoffPointsEvaluation]
    leaderboard: tuple[PointsLeaderboardRow, ...]
    leaders: tuple[str, ...]


def replay_chopped(
    league: ChoppedLeague,
    players: Mapping[str, Player],
    rules: LeagueRules,
    rounds: Sequence[PlayoffRoundInput],
) -> ChoppedReplayResult:
    validate_playoff_schedule(rounds)
    current = league
    round_states: list[ChoppedRound] = []
    while not current.finished:
        round_index = current.rounds_played
        scores = {
            team: evaluate_playoff_round(
                league.teams[team],
                players,
                rules,
                rounds[round_index],
            ).raw_expected_points
            for team in current.survivors
        }
        state = current.advance_round(scores)
        round_states.append(state)
        current = state.league
    return ChoppedReplayResult(rounds=tuple(round_states), league=current)


def replay_points(
    rosters: Mapping[str, Sequence[str]],
    players: Mapping[str, Player],
    rules: LeagueRules,
    rounds: Sequence[PlayoffRoundInput],
) -> PointsReplayResult:
    if len(rounds) != 4:
        raise ValueError(f"expected exactly 4 playoff rounds, got {len(rounds)}")
    if not rosters:
        raise ValueError("rosters must contain at least one team")
    owner: dict[str, str] = {}
    for team, roster in rosters.items():
        for player_id in roster:
            if player_id in owner:
                raise ValueError(
                    f"player {player_id} is owned more than once: {owner[player_id]}, {team}"
                )
            owner[player_id] = team
    evaluations = {
        team: evaluate_playoff_points(roster, players, rules, rounds)
        for team, roster in rosters.items()
    }
    ranked = sorted(
        evaluations,
        key=lambda team: (-evaluations[team].cumulative_points, team),
    )
    leaderboard = tuple(
        PointsLeaderboardRow(
            team=team,
            cumulative_points=evaluations[team].cumulative_points,
        )
        for team in ranked
    )
    top = evaluations[ranked[0]].cumulative_points
    leaders = tuple(team for team in ranked if evaluations[team].cumulative_points == top)
    return PointsReplayResult(
        evaluations=evaluations,
        leaderboard=leaderboard,
        leaders=leaders,
    )
