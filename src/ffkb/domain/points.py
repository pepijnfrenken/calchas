from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise

from pydantic import BaseModel, ConfigDict

from ffkb.domain.lineup import Lineup, legal_lineups
from ffkb.domain.models import LeagueRules, Player, PlayerWeekProjection


class PlayoffRoundInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    round_index: int
    week: int
    eligible_player_ids: frozenset[str]
    projections: Mapping[str, PlayerWeekProjection]


class PlayoffRoundResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    round_index: int
    week: int
    lineup: Lineup
    expected_points: float
    raw_expected_points: float


class PlayoffPointsEvaluation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    round_results: tuple[PlayoffRoundResult, ...]
    cumulative_points: float


def _availability_adjusted_points(
    projection: PlayerWeekProjection | None,
) -> float:
    if projection is None or projection.projection_status == "none":
        return 0.0
    return projection.mean * max(projection.availability_probability, 0.0)


def _raw_lineup_points(
    projections: Mapping[str, PlayerWeekProjection],
    lineup: Lineup,
) -> float:
    return sum(_availability_adjusted_points(projections.get(pid)) for pid in lineup.player_ids)


def evaluate_playoff_round(
    roster_player_ids: Iterable[str],
    players: Mapping[str, Player],
    rules: LeagueRules,
    round_input: PlayoffRoundInput,
) -> PlayoffRoundResult:
    roster_ids = list(roster_player_ids)
    if len(set(roster_ids)) != len(roster_ids):
        raise ValueError("roster_player_ids contains duplicate player IDs")
    for pid, projection in round_input.projections.items():
        if pid != projection.player_id:
            raise ValueError(
                f"projection key {pid!r} does not match projection.player_id "
                f"{projection.player_id!r}"
            )
        if projection.week != round_input.week:
            raise ValueError(
                f"projection for {pid!r} has week {projection.week}, "
                f"expected round week {round_input.week}"
            )

    fixed_roster = frozenset(roster_ids)
    round_eligible_ids = sorted(
        pid
        for pid in fixed_roster
        if pid in round_input.eligible_player_ids
        and pid in round_input.projections
        and pid in players
        and round_input.projections[pid].projection_status != "none"
        and round_input.projections[pid].availability_probability > 0.0
    )

    candidates = legal_lineups(round_eligible_ids, players, rules)
    if not candidates:
        msg = (
            f"no legal lineup for playoff round {round_input.round_index} (week {round_input.week})"
        )
        raise ValueError(msg)

    best_lineup = min(
        candidates,
        key=lambda cand, projections=round_input.projections: (
            -_raw_lineup_points(projections, cand),
            tuple(sorted(cand.player_ids)),
        ),
    )

    round_points = _raw_lineup_points(round_input.projections, best_lineup)
    return PlayoffRoundResult(
        round_index=round_input.round_index,
        week=round_input.week,
        lineup=best_lineup,
        expected_points=round(round_points, 6),
        raw_expected_points=round_points,
    )


def validate_playoff_schedule(rounds: Sequence[PlayoffRoundInput]) -> None:
    if len(rounds) != 4:
        raise ValueError(f"expected exactly 4 playoff rounds, got {len(rounds)}")
    for index, round_input in enumerate(rounds):
        if round_input.round_index != index:
            raise ValueError(f"expected round_index {index}, got {round_input.round_index}")
    weeks = [round_input.week for round_input in rounds]
    if any(later <= earlier for earlier, later in pairwise(weeks)):
        raise ValueError(f"round weeks must be strictly increasing and unique, got {weeks}")


def evaluate_playoff_points(
    roster_player_ids: Iterable[str],
    players: Mapping[str, Player],
    rules: LeagueRules,
    rounds: Sequence[PlayoffRoundInput],
) -> PlayoffPointsEvaluation:
    roster_ids = list(roster_player_ids)
    if len(set(roster_ids)) != len(roster_ids):
        raise ValueError("roster_player_ids contains duplicate player IDs")
    validate_playoff_schedule(rounds)

    results: list[PlayoffRoundResult] = []
    cumulative_total = 0.0
    for round_input in rounds:
        result = evaluate_playoff_round(roster_player_ids, players, rules, round_input)
        results.append(result)
        cumulative_total += result.raw_expected_points

    return PlayoffPointsEvaluation(
        round_results=tuple(results),
        cumulative_points=round(cumulative_total, 6),
    )
