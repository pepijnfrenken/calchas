from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
from pydantic import BaseModel, ConfigDict

from ffkb.domain.chopped_faab import ChoppedFaabState, apply_chopped_faab_add
from ffkb.domain.lineup import Lineup, legal_lineups
from ffkb.domain.models import LeagueRules, Player
from ffkb.domain.playoffs import chop_counts
from ffkb.domain.points import PlayoffRoundInput
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel


class ChoppedBidWhatIfResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    samples: int
    paired_samples: int
    ambiguous_samples: int
    survival_probability_before: float | None
    survival_probability_after: float | None
    delta_survival_probability: float | None
    delta_expected_points: float
    remaining_budget: int


def _legal_roster_lineups(
    roster: Sequence[str],
    players: Mapping[str, Player],
    rules: LeagueRules,
    round_input: PlayoffRoundInput,
) -> tuple[Lineup, ...]:
    eligible = [
        player_id
        for player_id in roster
        if player_id in round_input.eligible_player_ids
        and player_id in round_input.projections
        and player_id in players
        and round_input.projections[player_id].projection_status != "none"
        and round_input.projections[player_id].availability_probability > 0.0
    ]
    lineups = legal_lineups(eligible, players, rules)
    if not lineups:
        raise ValueError(f"no legal lineup for playoff round {round_input.round_index}")
    return tuple(lineups)


def _best_draw_scores(
    lineups_by_team: Mapping[str, Sequence[Lineup]],
    player_ids: Sequence[str],
    draws: np.ndarray,
) -> dict[str, np.ndarray]:
    columns = {player_id: index for index, player_id in enumerate(player_ids)}
    scores: dict[str, np.ndarray] = {}
    for team_id, lineups in lineups_by_team.items():
        best = np.full(draws.shape[0], -np.inf, dtype=np.float64)
        for lineup in lineups:
            lineup_score = np.zeros(draws.shape[0], dtype=np.float64)
            for player_id in lineup.player_ids:
                lineup_score += draws[:, columns[player_id]]
            np.maximum(best, lineup_score, out=best)
        scores[team_id] = best
    return scores


def _subject_survives(scores: Mapping[str, float], team_id: str, chop_count: int) -> bool | None:
    ordered_scores = sorted(scores.values(), reverse=True)
    survivor_count = len(ordered_scores) - chop_count
    if ordered_scores[survivor_count - 1] == ordered_scores[survivor_count]:
        return None
    return scores[team_id] > ordered_scores[survivor_count]


def evaluate_chopped_bid_what_if(
    state: ChoppedFaabState,
    team_id: str,
    add_player_id: str,
    drop_player_id: str,
    bid: int,
    assumed_winner: str,
    rules: LeagueRules,
    round_input: PlayoffRoundInput,
    snapshot: Snapshot,
    model: DistributionModel,
    n: int,
    seed: int,
) -> ChoppedBidWhatIfResult:
    if assumed_winner != team_id:
        raise ValueError("assumed winner must match the subject team")
    if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
        raise ValueError("n must be positive")
    if snapshot.week != round_input.week:
        raise ValueError("snapshot and round input weeks must match")
    if rules != snapshot.league:
        raise ValueError("rules must match snapshot league")
    if rules.num_teams != len(state.rosters):
        raise ValueError("rules team count must match FAAB state")
    for roster in state.rosters.values():
        for player_id in roster:
            if player_id not in snapshot.players:
                raise ValueError(f"roster player {player_id} is missing from snapshot.players")
    for player_id in (add_player_id, drop_player_id):
        if player_id not in snapshot.players:
            raise ValueError(f"player {player_id} is missing from snapshot.players")

    post_state = apply_chopped_faab_add(
        state,
        team_id,
        add_player_id,
        drop_player_id,
        bid,
        snapshot.players,
        rules,
        round_input,
    )
    lineups_before = {
        survivor: _legal_roster_lineups(
            state.rosters[survivor], snapshot.players, rules, round_input
        )
        for survivor in state.survivors
    }
    lineups_after = {
        survivor: _legal_roster_lineups(
            post_state.rosters[survivor], snapshot.players, rules, round_input
        )
        for survivor in state.survivors
    }
    sampling_snapshot = snapshot.model_copy(update={"actual_points": {}})
    projections = dict(round_input.projections)
    draws = model.sample(sampling_snapshot, projections, n, seed)
    player_ids = sorted(sampling_snapshot.players)
    scores_before = _best_draw_scores(lineups_before, player_ids, draws)
    scores_after = _best_draw_scores(lineups_after, player_ids, draws)
    chop_count = chop_counts(len(state.rosters))[state.rounds_played]
    paired_before = 0
    paired_after = 0
    ambiguous = 0
    paired_samples = 0
    expected_point_deltas = scores_after[team_id] - scores_before[team_id]
    for draw_index in range(n):
        before_scores = {team: values[draw_index] for team, values in scores_before.items()}
        after_scores = {team: values[draw_index] for team, values in scores_after.items()}
        before_survives = _subject_survives(before_scores, team_id, chop_count)
        after_survives = _subject_survives(after_scores, team_id, chop_count)
        if before_survives is None or after_survives is None:
            ambiguous += 1
            continue
        paired_samples += 1
        paired_before += int(before_survives)
        paired_after += int(after_survives)

    if paired_samples:
        probability_before = paired_before / paired_samples
        probability_after = paired_after / paired_samples
        probability_delta = probability_after - probability_before
    else:
        probability_before = None
        probability_after = None
        probability_delta = None
    return ChoppedBidWhatIfResult(
        samples=n,
        paired_samples=paired_samples,
        ambiguous_samples=ambiguous,
        survival_probability_before=probability_before,
        survival_probability_after=probability_after,
        delta_survival_probability=probability_delta,
        delta_expected_points=float(np.mean(expected_point_deltas)),
        remaining_budget=post_state.remaining_budget_by_team[team_id],
    )
