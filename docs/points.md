# Playoff Points Cumulative Lineup Evaluation

## Overview

Playoff Points contests evaluate a single fixed roster over four explicit NFL playoff rounds (Wild Card, Divisional, Conference Championship, and Super Bowl).
Unlike regular season weekly leagues or playoff tournaments with re-drafting, waiver claims, or trades, the roster is frozen at the beginning of the playoffs.
The optimal cumulative expected score is the sum of the independent optimal weekly starting lineups for each round.

## Contracts and Types

Module: `src/ffkb/domain/points.py`

### `PlayoffRoundInput`
- `round_index: int`: Index of the playoff round (`0`, `1`, `2`, `3`).
- `week: int`: NFL week number corresponding to the playoff round (e.g. 19 through 22).
- `eligible_player_ids: frozenset[str]`: Explicit set of active, non-eliminated, non-bye player IDs eligible to score in this round.
- `projections: Mapping[str, PlayerWeekProjection]`: Projections for players in this round.

### `PlayoffRoundResult`
- `round_index: int`: Playoff round index.
- `week: int`: NFL week number.
- `lineup: Lineup`: Chosen starting lineup maximizing availability-adjusted expected points.
- `expected_points: float`: Sum of availability-adjusted expected points for starters in this round, rounded to 6 decimal places for reporting only.
- `raw_expected_points: float`: The unrounded sum (the exact optimal weekly score) that `expected_points` is rounded from. Kept so bracket advancement can rank on the full precision rather than the reporting value.

### `evaluate_playoff_round`
`evaluate_playoff_round(roster_player_ids, players, rules, round_input)` is the public single-round evaluator. It validates one roster and one round's projections, applies the same eligibility exclusions, selects the same raw-score-optimal lineup with the same tie-break, and returns a single `PlayoffRoundResult` without touching actual points. `evaluate_playoff_points` validates the four-round schedule and delegates each round to it.

### `PlayoffPointsEvaluation`
- `round_results: tuple[PlayoffRoundResult, ...]`: Sequence of 4 round outcomes.
- `cumulative_points: float`: Sum of the 4 round expected points.

## Lineup Selection Rules

For each round:
1. **Eligible Pool Intersection**: Only players present in the fixed roster, `eligible_player_ids`, `projections`, and the player registry with `projection_status != "none"` and `availability_probability > 0.0` are eligible.
2. **Legal Lineups**: Feasible starting lineups are generated via `legal_lineups` using league starting slot definitions.
3. **Missing Lineup Handling**: If no legal lineup can be formed for any round, `evaluate_playoff_points` raises `ValueError`. It never silently scores zero.
4. **Scoring Objective**: Lineup expected points equal $\sum_{p \in \text{lineup}} \text{mean}(p) \times \max(\text{availability\_probability}(p), 0.0)$.
5. **Optimality and Tie-Break**: Candidates are compared on their unrounded raw scores. Ties in raw score are broken by choosing, with `min`, the lexicographically smallest `tuple(sorted(player_ids))` sequence (preferring smaller player IDs; a sequence that is a proper prefix of another compares as smaller).
6. **Rounding Arithmetic**: Each `PlayoffRoundResult.expected_points` is the unrounded weekly optimum rounded to 6 decimal places for reporting only; the same value is carried unrounded as `raw_expected_points`. The accumulation across rounds uses the unrounded weekly optima; `cumulative_points` is `round(sum of the four unrounded weekly optima, 6)`. It is therefore not, in general, the sum of the four rounded weekly values.

## Input Validation

Before any scoring, `evaluate_playoff_points` validates its inputs and raises `ValueError` when:

- `roster_player_ids` contains a duplicate player ID (it is materialized as a list, never silently deduplicated).
- `rounds` does not contain exactly four entries.
- `round_index` is not exactly `0, 1, 2, 3` in order (missing, repeated, or reordered indices are rejected).
- The `week` values are not strictly increasing (duplicate or out-of-order weeks are rejected).
- Any `projections` key differs from its projection's `player_id`.
- Any projection's `week` differs from the round's `week`.

## Invariants and Boundaries

- No transaction mutation: Roster players cannot be dropped, added, or traded across rounds.
- No actual points: The evaluation functions do not accept or read actual points or real-time game stats.
- Unrounded accumulation: Weekly optima are summed without intermediate rounding; rounding to 6 decimal places happens only on reported weekly values and on the final cumulative value.
- Explicit eligibility: NFL advancement and byes are external inputs; the domain model does not predict or infer NFL bracket progression.
- No comments or docstrings: Implemented per repo rules in `src/` and `tests/`. Explanations reside exclusively in `docs/`.

## Single-Add Draft Value

`ffkb.decide.points_draft.rank_points_draft_candidates(roster_player_ids, candidate_player_ids, players, rules, rounds)` ranks free-agent picks by their marginal impact on the already-fixed playoff roster. It is a single-add marginal value tool, not a draft optimizer: it evaluates each candidate alone in a roster of `roster + [candidate]`, never combinations, multi-pick package swaps, cut decisions, or transactions. It performs no transactions and touches no actual points or game stats.

For the given roster each candidate contributes one `PointsDraftCandidate` row:

- `player_id`: The candidate.
- `cumulative_after`: The cumulative for `roster + [candidate]` across all four rounds, kept raw as the unrounded sum of the four weekly `raw_expected_points` optima.
- `delta_cumulative_points`: `cumulative_after` minus the baseline roster's raw cumulative.
- `round_raw_deltas`: A tuple of four deltas, one per round, of `raw_expected_points` (before to after). This is the unrounded weekly marginal value so a pick that helps one round specifically is visible.

The enclosing `PointsDraftEvaluation` carries `baseline_cumulative_points` (the unexpanded roster's raw cumulative, again the unrounded sum of weekly `raw_expected_points` optima) and the `candidates` tuple, sorted by descending `delta_cumulative_points` then ascending `player_id` for ties. All cumulative values and deltas are raw: no rounding to reporting precision, matching the domain's unrounded accumulation rule, so ranking preserves sub-1e-6 delta differences instead of letting a rounded tie fall to `player_id`. Candidate IDs are deduplicated deterministically, preserving first-seen order before the final sort; an empty candidate pool returns the baseline with an empty `candidates` tuple.

Validation raises `ValueError` listing every offending ID (deduplicated and sorted) when a candidate is unknown to the player registry or already on the roster; offenders are never silently filtered out.

Consistency note: the draft values stay raw end to end so ranking and deltas agree with `evaluate_playoff_points`' raw weekly optima. A sub-1e-6 difference between two candidates' raw deltas must rank the larger first; rounding the cumulative deltas to 6 decimal places would collapse such a tie and fall through to `player_id`, which is wrong.

Because each candidate triggers a full four-round `evaluate_playoff_points` run, the cost is one baseline evaluation plus one evaluation per distinct candidate. Ranks are exact marginal values under the fixed roster's cup (a candidate's value ignores that two picks can cannibalize the same slot), and tie-breaks to raw lineup optima follow `evaluate_playoff_points` exactly. `round_raw_deltas` is likewise raw. Read `evaluate_playoff_points` for the underlying unrounded accumulation; its reported `cumulative_points` is the rounding of this same raw sum and is not used here.

## Greedy Draft Sequence

`ffkb.decide.points_draft_sequence.build_points_draft_sequence(roster_player_ids, candidate_player_ids, players, rules, rounds, max_picks)` applies the single-add evaluator repeatedly. At each step it evaluates the remaining candidates against the current roster, selects the largest positive raw cumulative delta, and breaks exact ties by ascending `player_id`. Candidate IDs are deduplicated before evaluation. The result records the frozen baseline and final raw cumulative totals, the stop reason, and each pick's step, marginal delta, cumulative total after the pick, and four raw round deltas.

The sequence is greedy and order-dependent. Earlier picks change later marginal values through slot competition, so each step is re-ranked against the expanded roster. It does not search for a globally optimal multi-pick combination and does not model roster capacity or which players would need to be dropped. It stops at `max_picks`, when the best remaining delta is zero or negative, or when no candidates remain. It uses projected raw expected points only and does not read actual points.
