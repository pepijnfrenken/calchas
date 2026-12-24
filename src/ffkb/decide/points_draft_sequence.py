from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from ffkb.decide.points_draft import rank_points_draft_candidates
from ffkb.domain.models import LeagueRules, Player
from ffkb.domain.points import PlayoffRoundInput


class PointsDraftSequencePick(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    step: int
    player_id: str
    delta_at_pick: float
    cumulative_after: float
    round_raw_deltas: tuple[float, ...]


class PointsDraftSequence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    baseline_cumulative_points: float
    final_cumulative_points: float
    stopped_reason: Literal["pick_limit", "no_positive_value", "no_candidates"]
    picks: tuple[PointsDraftSequencePick, ...]


def build_points_draft_sequence(
    roster_player_ids: Iterable[str],
    candidate_player_ids: Iterable[str],
    players: Mapping[str, Player],
    rules: LeagueRules,
    rounds: Sequence[PlayoffRoundInput],
    max_picks: int,
) -> PointsDraftSequence:
    if isinstance(max_picks, bool) or not isinstance(max_picks, int) or max_picks <= 0:
        raise ValueError("max_picks must be a positive integer")

    roster = list(roster_player_ids)
    remaining = list(dict.fromkeys(candidate_player_ids))
    picks: list[PointsDraftSequencePick] = []
    evaluation = rank_points_draft_candidates(roster, remaining, players, rules, rounds)
    baseline = evaluation.baseline_cumulative_points
    cumulative = baseline

    while True:
        if not remaining:
            stopped_reason: Literal["pick_limit", "no_positive_value", "no_candidates"] = (
                "no_candidates"
            )
            break
        candidate = evaluation.candidates[0]
        if candidate.delta_cumulative_points <= 0.0:
            stopped_reason = "no_positive_value"
            break
        picks.append(
            PointsDraftSequencePick(
                step=len(picks) + 1,
                player_id=candidate.player_id,
                delta_at_pick=candidate.delta_cumulative_points,
                cumulative_after=candidate.cumulative_after,
                round_raw_deltas=candidate.round_raw_deltas,
            )
        )
        roster.append(candidate.player_id)
        remaining.remove(candidate.player_id)
        cumulative = candidate.cumulative_after
        if len(picks) == max_picks:
            stopped_reason = "pick_limit"
            break
        if remaining:
            evaluation = rank_points_draft_candidates(roster, remaining, players, rules, rounds)

    return PointsDraftSequence(
        baseline_cumulative_points=baseline,
        final_cumulative_points=cumulative,
        stopped_reason=stopped_reason,
        picks=tuple(picks),
    )
