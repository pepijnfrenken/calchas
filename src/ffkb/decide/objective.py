from __future__ import annotations

from functools import lru_cache

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel
from ffkb.model.simulate import (
    SeasonSimulation,
    simulate_season,
    simulate_week,
)


class LineupPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    lineup_player_ids: tuple[str, ...]
    opponent_player_ids: tuple[str, ...] | None = None
    label: str = "lineup"


class RosterPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    roster_overrides: dict[int, list[str]] = Field(default_factory=dict)
    subject_roster_ids: tuple[int, ...] = ()


type Policy = LineupPolicy | RosterPolicy


class DeltaMetric(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    mean: float
    ci95: tuple[float, float]
    samples: int


class DecisionDelta(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    primary_metric: str
    primary: DeltaMetric
    secondary: dict[str, DeltaMetric] = Field(default_factory=dict)
    by_roster: dict[str, dict[str, DeltaMetric]] = Field(default_factory=dict)


@lru_cache(maxsize=4)
def _bootstrap_indices(n: int, seed: int, count: int) -> np.ndarray:
    rng = np.random.default_rng(seed ^ 0x5EED5EED)
    return rng.integers(0, n, size=(count, n), dtype=np.int32)


def bootstrap_metric(
    deltas: np.ndarray,
    seed: int,
    bootstrap_samples: int = 500,
) -> DeltaMetric:
    mean = float(np.mean(deltas))
    n = len(deltas)
    if n == 0:
        return DeltaMetric(mean=0.0, ci95=(0.0, 0.0), samples=0)
    indices = _bootstrap_indices(n, int(seed), int(bootstrap_samples))
    boot_means = deltas[indices].mean(axis=1)
    low = float(np.quantile(boot_means, 0.025))
    high = float(np.quantile(boot_means, 0.975))
    return DeltaMetric(mean=mean, ci95=(low, high), samples=n)


def delta_from_simulations(
    baseline: SeasonSimulation,
    alternative: SeasonSimulation,
    subject_roster_ids: list[int],
    seed: int,
    bootstrap_samples: int = 500,
) -> DecisionDelta:
    by_roster: dict[str, dict[str, DeltaMetric]] = {}
    for roster_id in subject_roster_ids:
        if roster_id not in baseline.wins or roster_id not in alternative.wins:
            continue
        wins_delta = alternative.wins[roster_id] - baseline.wins[roster_id]
        playoff_delta = alternative.playoffs[roster_id].astype(np.float64) - baseline.playoffs[
            roster_id
        ].astype(np.float64)
        title_delta = alternative.title[roster_id].astype(np.float64) - baseline.title[
            roster_id
        ].astype(np.float64)
        wins_metric = bootstrap_metric(wins_delta, seed, bootstrap_samples)
        playoff_metric = bootstrap_metric(playoff_delta, seed, bootstrap_samples)
        title_metric = bootstrap_metric(title_delta, seed, bootstrap_samples)
        by_roster[str(roster_id)] = {
            "delta_expected_wins": wins_metric,
            "delta_playoff_probability": playoff_metric,
            "delta_title_probability": title_metric,
        }
    if by_roster:
        first_key = str(subject_roster_ids[0])
        primary = by_roster[first_key]["delta_expected_wins"]
        secondary = {
            "delta_playoff_probability": by_roster[first_key]["delta_playoff_probability"],
            "delta_title_probability": by_roster[first_key]["delta_title_probability"],
        }
    else:
        primary = DeltaMetric(mean=0.0, ci95=(0.0, 0.0), samples=0)
        secondary = {}
    return DecisionDelta(
        primary_metric="delta_expected_wins",
        primary=primary,
        secondary=secondary,
        by_roster=by_roster,
    )


def _compare_lineups(
    snapshot: Snapshot,
    model: DistributionModel,
    baseline: LineupPolicy,
    alternative: LineupPolicy,
    n: int,
    seed: int,
    bootstrap_samples: int,
) -> DecisionDelta:
    lineups: dict[str, object] = {
        "baseline": _LineupStub(baseline.lineup_player_ids),
        "alternative": _LineupStub(alternative.lineup_player_ids),
    }
    if baseline.opponent_player_ids is not None:
        lineups["opponent"] = _LineupStub(baseline.opponent_player_ids)
    simulation = simulate_week(snapshot, model, lineups, n, seed)
    base_scores = simulation.team_scores["baseline"]
    alt_scores = simulation.team_scores["alternative"]
    points_delta = alt_scores - base_scores
    points_metric = bootstrap_metric(points_delta, seed, bootstrap_samples)
    secondary: dict[str, DeltaMetric] = {}
    if "opponent" in simulation.team_scores:
        opponent_scores = simulation.team_scores["opponent"]
        base_win = (base_scores > opponent_scores).astype(np.float64) + 0.5 * (
            base_scores == opponent_scores
        ).astype(np.float64)
        alt_win = (alt_scores > opponent_scores).astype(np.float64) + 0.5 * (
            alt_scores == opponent_scores
        ).astype(np.float64)
        win_delta = alt_win - base_win
        primary_metric = "delta_win_probability"
        primary = bootstrap_metric(win_delta, seed, bootstrap_samples)
        secondary["delta_expected_points"] = points_metric
    else:
        primary_metric = "delta_expected_points"
        primary = points_metric
    return DecisionDelta(
        primary_metric=primary_metric,
        primary=primary,
        secondary=secondary,
    )


class _LineupStub:
    def __init__(self, player_ids: tuple[str, ...]) -> None:
        self.player_ids = player_ids


def compare_policies(
    snapshot: Snapshot,
    model: DistributionModel,
    baseline: Policy,
    alternative: Policy,
    n: int,
    seed: int,
    bootstrap_samples: int = 500,
    draws_by_week: dict[int, np.ndarray] | None = None,
    baseline_simulation: SeasonSimulation | None = None,
) -> DecisionDelta:
    if isinstance(baseline, LineupPolicy) and isinstance(alternative, LineupPolicy):
        return _compare_lineups(snapshot, model, baseline, alternative, n, seed, bootstrap_samples)
    if isinstance(baseline, RosterPolicy) and isinstance(alternative, RosterPolicy):
        subject_ids = list(
            dict.fromkeys(
                [
                    *baseline.subject_roster_ids,
                    *alternative.subject_roster_ids,
                    *baseline.roster_overrides.keys(),
                    *alternative.roster_overrides.keys(),
                ]
            )
        )
        baseline_sim = baseline_simulation or simulate_season(
            snapshot,
            model,
            baseline.roster_overrides,
            "optimal",
            n,
            seed,
            draws_by_week=draws_by_week,
        )
        alternative_sim = simulate_season(
            snapshot,
            model,
            alternative.roster_overrides,
            "optimal",
            n,
            seed,
            draws_by_week=draws_by_week,
        )
        return delta_from_simulations(
            baseline_sim, alternative_sim, subject_ids, seed, bootstrap_samples
        )
    raise TypeError("baseline and alternative must be the same policy type")
