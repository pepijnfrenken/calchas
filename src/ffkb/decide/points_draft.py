from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from pydantic import BaseModel, ConfigDict

from ffkb.domain.models import LeagueRules, Player
from ffkb.domain.points import PlayoffRoundInput, evaluate_playoff_points


class PointsDraftCandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    player_id: str
    cumulative_after: float
    delta_cumulative_points: float
    round_raw_deltas: tuple[float, ...]


class PointsDraftEvaluation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    baseline_cumulative_points: float
    candidates: tuple[PointsDraftCandidate, ...]


def rank_points_draft_candidates(
    roster_player_ids: Iterable[str],
    candidate_player_ids: Iterable[str],
    players: Mapping[str, Player],
    rules: LeagueRules,
    rounds: Sequence[PlayoffRoundInput],
) -> PointsDraftEvaluation:
    roster = list(roster_player_ids)
    candidates = list(dict.fromkeys(candidate_player_ids))
    baseline = evaluate_playoff_points(roster, players, rules, rounds)
    baseline_cumulative = sum(result.raw_expected_points for result in baseline.round_results)
    roster_set = set(roster)
    offending = sorted({pid for pid in candidates if pid not in players or pid in roster_set})
    if offending:
        raise ValueError(f"candidate_player_ids contains non-draft candidates: {offending}")
    rows: list[PointsDraftCandidate] = []
    for pid in candidates:
        after = evaluate_playoff_points([*roster, pid], players, rules, rounds)
        after_cumulative = sum(result.raw_expected_points for result in after.round_results)
        round_deltas = tuple(
            after_result.raw_expected_points - before_result.raw_expected_points
            for before_result, after_result in zip(
                baseline.round_results, after.round_results, strict=True
            )
        )
        rows.append(
            PointsDraftCandidate(
                player_id=pid,
                cumulative_after=after_cumulative,
                delta_cumulative_points=after_cumulative - baseline_cumulative,
                round_raw_deltas=round_deltas,
            )
        )
    rows.sort(key=lambda row: (-row.delta_cumulative_points, row.player_id))
    return PointsDraftEvaluation(
        baseline_cumulative_points=baseline_cumulative,
        candidates=tuple(rows),
    )
