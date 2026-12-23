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
