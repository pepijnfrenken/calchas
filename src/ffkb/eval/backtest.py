from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from ffkb.config import Policy, load_policy
from ffkb.decide.lineup import decide_lineup, select_lineup
from ffkb.domain.lineup import legal_lineups
from ffkb.domain.models import LeagueRules
from ffkb.eval.metrics import (
    brier_score,
    crps,
    empirical_crps_rows,
    expected_calibration_error,
    fit_logistic_margin,
    interval_coverage,
    mae,
    predict_logistic,
    rmse,
)
from ffkb.ingest.snapshot import Snapshot, SnapshotStore
from ffkb.model.calibrate import CalibrationRow, calibrate, sigma_for
from ffkb.model.distribution import DistributionModel, standard_normal_ppf
from ffkb.model.projection import availability_probability, build_projections

BACKTEST_SAMPLES = 600
REALIZED_POLICIES = (
    "legacy_point_policy",
    "live_selector",
    "written_rule",
    "sleeper_raw",
    "live_decision",
)
REALIZED_KEYS = (
    "realized_wins",
    "realized_losses",
    "realized_ties",
    "forgone_win_regret",
    "win_evaluated_rosters",
    "forgone_win_evaluated_rosters",
)


@dataclass
class GateResult:
    name: str
    passed: bool
    detail: str


@dataclass
class LiveDecisionResult:
    regrets: dict[int, float] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    executed: dict[int, list[str]] = field(default_factory=dict)
    blocked_rosters: list[int] = field(default_factory=list)


@dataclass
class BacktestResult:
    gates: list[GateResult] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    report_path: str | None = None

    @property
    def passed(self) -> bool:
        return all(gate.passed for gate in self.gates)


def _dataset_json(dataset_dir: Path) -> dict[str, Any]:
    path = dataset_dir / "dataset.json"
    return json.loads(path.read_text())


def _load_history(payload: dict[str, Any]) -> list[CalibrationRow]:
    return [CalibrationRow.model_validate(row) for row in payload.get("history", [])]


def _pre_kickoff_projections(snapshot: Snapshot) -> Snapshot:
    eligible = []
    for record in snapshot.projections:
        if record.team is None:
            continue
        kickoff = snapshot.kickoffs.get(record.team)
        if kickoff is None:
            continue
        if record.fetched_at >= kickoff:
            continue
        eligible.append(record)
    if len(eligible) == len(snapshot.projections):
        return snapshot
    return snapshot.model_copy(update={"projections": eligible})


def _lineup_cost(
    lineup_player_ids: tuple[str, ...],
    values: dict[str, float],
) -> float:
    return sum(values.get(pid, 0.0) for pid in lineup_player_ids)


def _eligible_player_ids(
    snapshot: Snapshot,
    roster: Any,
    projections: dict[str, Any],
) -> list[str]:
    eligible: list[str] = []
    for player_id in roster.player_ids:
        projection = projections.get(player_id)
        if projection is None or projection.projection_status == "none":
            continue
        if projection.availability_probability <= 0.0:
            continue
        player = snapshot.players.get(player_id)
        if player is None or availability_probability(player, snapshot) <= 0.0:
            continue
        eligible.append(player_id)
    return eligible


def _projection_values(
    projections: dict[str, Any],
    source: str | None = None,
) -> dict[str, float]:
    values: dict[str, float] = {}
    for player_id, projection in projections.items():
        if projection.projection_status == "none":
            continue
        availability = max(float(projection.availability_probability), 0.0)
        if availability <= 0.0:
            continue
        base = float(projection.mean)
        if source is not None and projection.source_means:
            base = float(projection.source_means.get(source, projection.mean))
        values[player_id] = base * availability
    return values


def _pick_legacy_point_policy(lineups: list[Any], values: dict[str, float]) -> Any:
    return max(lineups, key=lambda lineup: _lineup_cost(lineup.player_ids, values))


def _written_rule_value(mu: float) -> float:
    if mu > 15.0:
        return 1.0
    if mu < 7.0:
        return -1.0
    return 0.0


def _pick_written_rule(
    lineups: list[Any],
    means: dict[str, float],
    current_starters: tuple[str, ...],
    availability: dict[str, float] | None = None,
) -> Any:
    current = set(current_starters)

    def score(lineup: Any) -> tuple[float, int]:
        rule = sum(
            _written_rule_value(means.get(pid, 0.0))
            * (availability.get(pid, 0.0) if availability is not None else 1.0)
            for pid in lineup.player_ids
        )
        overlap = len(current.intersection(lineup.player_ids))
        return (rule, overlap)

    return max(lineups, key=score)


def _pick_sleeper_raw(lineups: list[Any], sleeper_values: dict[str, float]) -> Any:
    return max(
        lineups,
        key=lambda lineup: sum(sleeper_values.get(pid, 0.0) for pid in lineup.player_ids),
    )


def _team_score_draws(
    draws: np.ndarray,
    starter_ids: list[str],
    player_ids: list[str],
) -> np.ndarray:
    index = {pid: i for i, pid in enumerate(player_ids)}
    columns = [index[pid] for pid in starter_ids if pid in index]
    if not columns:
        return np.zeros(draws.shape[0], dtype=np.float64)
    return draws[:, columns].sum(axis=1)


def _league_from_dataset(payload: dict[str, Any], snapshot: Snapshot) -> LeagueRules:
    scoring = payload.get("scoring_settings")
    if isinstance(scoring, dict):
        return snapshot.league.model_copy(
            update={"scoring_settings": {k: float(v) for k, v in scoring.items()}}
        )
    return snapshot.league


def _check_gate(gates: list[GateResult], name: str, passed: bool, detail: str) -> None:
    gates.append(GateResult(name=name, passed=passed, detail=detail))


def _evaluate_player_rows(
    snapshot: Snapshot,
    artifact: Any,
    projections: dict[str, Any],
    model: DistributionModel,
    seed: int,
) -> dict[str, Any]:
    player_ids = sorted(snapshot.players)
    draws = model.sample(snapshot, projections, BACKTEST_SAMPLES, seed)
    index = {pid: i for i, pid in enumerate(player_ids)}
    sample_rows: list[np.ndarray] = []
    normal_rows: list[np.ndarray] = []
    actuals: list[float] = []
    positions: list[str] = []
    predicted: list[float] = []
    quantile_grid = standard_normal_ppf(
        (np.arange(BACKTEST_SAMPLES, dtype=np.float64) + 0.5) / BACKTEST_SAMPLES
    )
    for pid in player_ids:
        projection = projections.get(pid)
        if projection is None or projection.projection_status == "none":
            continue
        if pid not in snapshot.actual_points:
            continue
        actual = float(snapshot.actual_points[pid])
        samples = draws[:, index[pid]]
        sample_rows.append(samples)
        mu = projection.mean
        position = snapshot.players[pid].position
        sigma = sigma_for(artifact, position, mu)
        normal = np.maximum(0.0, mu + sigma * quantile_grid)
        normal_rows.append(normal)
        actuals.append(actual)
        positions.append(position)
        predicted.append(mu)
    if not sample_rows:
        return {}
    sample_matrix = np.stack(sample_rows, axis=0)
    normal_matrix = np.stack(normal_rows, axis=0)
    actual_array = np.array(actuals, dtype=np.float64)
    coverage = interval_coverage(sample_matrix, actual_array)
    position_coverage: dict[str, float] = {}
    for position in sorted(set(positions)):
        mask = np.array([p == position for p in positions])
        position_coverage[position] = interval_coverage(sample_matrix[mask], actual_array[mask])
    level_coverage = {
        round(float(level), 1): interval_coverage(sample_matrix, actual_array, float(level))
        for level in np.linspace(0.1, 0.9, 9)
    }
    return {
        "coverage": coverage,
        "position_coverage": position_coverage,
        "level_coverage": level_coverage,
        "row_count": len(actuals),
        "crps": crps(sample_matrix, actual_array),
        "normal_crps": crps(normal_matrix, actual_array),
        "normal_crps_rows": empirical_crps_rows(normal_matrix, actual_array),
        "sample_crps_rows": empirical_crps_rows(sample_matrix, actual_array),
        "mae": mae(np.array(predicted), actual_array),
        "rmse": rmse(np.array(predicted), actual_array),
        "predicted": predicted,
        "actuals": actuals,
        "positions": positions,
    }


def _pair_matchups(snapshot: Snapshot) -> list[tuple[int, int, list[str], list[str]]]:
    by_matchup: dict[int, list[Any]] = {}
    for matchup in snapshot.matchups:
        if matchup.matchup_id is None:
            continue
        by_matchup.setdefault(matchup.matchup_id, []).append(matchup)
    pairs: list[tuple[int, int, list[str], list[str]]] = []
    for key in sorted(by_matchup):
        entries = sorted(by_matchup[key], key=lambda item: item.roster_id)
        if len(entries) >= 2:
            pairs.append(
                (
                    entries[0].roster_id,
                    entries[1].roster_id,
                    list(entries[0].starters),
                    list(entries[1].starters),
                )
            )
    return pairs


def _evaluate_games(
    snapshot: Snapshot,
    projections: dict[str, Any],
    model: DistributionModel,
    seed: int,
) -> list[dict[str, Any]]:
    player_ids = sorted(snapshot.players)
    draws = model.sample(snapshot, projections, BACKTEST_SAMPLES, seed)
    expected = _projection_values(projections)
    rows: list[dict[str, Any]] = []
    for roster_a, roster_b, starters_a, starters_b in _pair_matchups(snapshot):
        if not starters_a or not starters_b:
            continue
        scores_a = _team_score_draws(draws, starters_a, player_ids)
        scores_b = _team_score_draws(draws, starters_b, player_ids)
        win_prob = float(np.mean(scores_a > scores_b) + 0.5 * np.mean(scores_a == scores_b))
        actual_a = sum(snapshot.actual_points.get(pid, 0.0) for pid in starters_a)
        actual_b = sum(snapshot.actual_points.get(pid, 0.0) for pid in starters_b)
        if actual_a == actual_b:
            continue
        outcome = 1.0 if actual_a > actual_b else 0.0
        mean_a = sum(expected.get(pid, 0.0) for pid in starters_a)
        mean_b = sum(expected.get(pid, 0.0) for pid in starters_b)
        rows.append(
            {
                "week": snapshot.week,
                "roster_a": roster_a,
                "roster_b": roster_b,
                "prob": win_prob,
                "outcome": outcome,
                "margin": mean_a - mean_b,
            }
        )
    return rows


def _opponent_score_draws(
    snapshot: Snapshot,
    opponent: Any,
    projections: dict[str, Any],
    policy_values: dict[str, float],
    draws: np.ndarray,
    index: dict[str, int],
) -> np.ndarray | None:
    opponent_roster = next(
        (item for item in snapshot.rosters if item.roster_id == opponent.roster_id), None
    )
    if opponent_roster is None:
        return None
    opponent_eligible = set(_eligible_player_ids(snapshot, opponent_roster, projections))
    opponent_lineups = legal_lineups(opponent_roster.player_ids, snapshot.players, snapshot.league)
    available_opponent_lineups = [
        lineup
        for lineup in opponent_lineups
        if all(pid in opponent_eligible for pid in lineup.player_ids)
    ]
    if available_opponent_lineups:
        opponent_lineups = available_opponent_lineups
    if not opponent_lineups:
        return None
    opponent_lineup = max(
        opponent_lineups,
        key=lambda lineup: _lineup_cost(lineup.player_ids, policy_values),
    )
    columns = [index[pid] for pid in opponent_lineup.player_ids if pid in index]
    return draws[:, columns].sum(axis=1)


def _opponent_matchup(snapshot: Snapshot, roster_id: int) -> Any | None:
    matchup = next(
        (
            item
            for item in snapshot.matchups
            if item.roster_id == roster_id and item.week == snapshot.week
        ),
        None,
    )
    if matchup is None or matchup.matchup_id is None:
        return None
    return next(
        (
            item
            for item in snapshot.matchups
            if item.week == snapshot.week
            and item.matchup_id == matchup.matchup_id
            and item.roster_id != roster_id
        ),
        None,
    )


def _evaluate_realized_wins(
    snapshot: Snapshot,
    projections: dict[str, Any],
    model: DistributionModel,
    seed: int,
    live: LiveDecisionResult | None = None,
) -> dict[str, dict[str, float]]:
    counts: dict[str, dict[str, float]] = {
        key: {policy: 0.0 for policy in REALIZED_POLICIES} for key in REALIZED_KEYS
    }
    player_ids = sorted(snapshot.players)
    index = {pid: i for i, pid in enumerate(player_ids)}
    draws = model.sample(snapshot, projections, BACKTEST_SAMPLES, seed)
    means = {pid: projection.mean for pid, projection in projections.items()}
    policy_values = _projection_values(projections)
    sleeper = _projection_values(projections, source="sleeper")
    availability = {
        pid: max(float(projection.availability_probability), 0.0)
        for pid, projection in projections.items()
    }
    executed = dict(live.executed) if live is not None else {}
    selections: list[tuple[Any, dict[str, tuple[str, ...]], Any, list[Any]]] = []
    for roster in snapshot.rosters:
        opponent = _opponent_matchup(snapshot, roster.roster_id)
        if opponent is None or not roster.starters or not opponent.starters:
            continue
        chosen: dict[str, tuple[str, ...]] = {}
        all_lineups = legal_lineups(roster.player_ids, snapshot.players, snapshot.league)
        if not all_lineups:
            continue
        eligible = set(_eligible_player_ids(snapshot, roster, projections))
        lineups = [
            lineup for lineup in all_lineups if all(pid in eligible for pid in lineup.player_ids)
        ]
        if lineups:
            opponent_scores = _opponent_score_draws(
                snapshot, opponent, projections, policy_values, draws, index
            )
            chosen["legacy_point_policy"] = _pick_legacy_point_policy(
                lineups, policy_values
            ).player_ids
            chosen["live_selector"] = select_lineup(
                lineups, draws, player_ids, opponent_scores
            ).player_ids
            chosen["written_rule"] = _pick_written_rule(
                lineups, means, tuple(roster.starters), availability
            ).player_ids
            chosen["sleeper_raw"] = _pick_sleeper_raw(lineups, sleeper).player_ids
        if roster.roster_id in executed:
            chosen["live_decision"] = tuple(executed[roster.roster_id])
        selections.append((roster, chosen, opponent, all_lineups))
    actual = snapshot.actual_points
    for roster, chosen, opponent, all_lineups in selections:
        if any(pid not in actual for pid in opponent.starters):
            continue
        opponent_actual = sum(float(actual[pid]) for pid in opponent.starters)
        roster_complete = all(pid in actual for pid in roster.player_ids)
        for policy, chosen_ids in chosen.items():
            if any(pid not in actual for pid in chosen_ids):
                continue
            chosen_score = _lineup_cost(chosen_ids, actual)
            counts["win_evaluated_rosters"][policy] += 1
            if chosen_score > opponent_actual:
                counts["realized_wins"][policy] += 1
                continue
            if chosen_score < opponent_actual:
                counts["realized_losses"][policy] += 1
                regret_delta = 1.0
            else:
                counts["realized_ties"][policy] += 1
                regret_delta = 0.5
            if not roster_complete:
                continue
            counts["forgone_win_evaluated_rosters"][policy] += 1
            actual_optimal = max(_lineup_cost(lineup.player_ids, actual) for lineup in all_lineups)
            if actual_optimal > opponent_actual:
                counts["forgone_win_regret"][policy] += regret_delta
    return counts


def _evaluate_regret(
    snapshot: Snapshot,
    projections: dict[str, Any],
    model: DistributionModel,
    seed: int,
) -> dict[str, dict[int, float]]:
    actual = snapshot.actual_points
    player_ids = sorted(snapshot.players)
    draws = model.sample(snapshot, projections, BACKTEST_SAMPLES, seed)
    index = {pid: i for i, pid in enumerate(player_ids)}
    means = {pid: projection.mean for pid, projection in projections.items()}
    policy_values = _projection_values(projections)
    sleeper = _projection_values(projections, source="sleeper")
    availability = {
        pid: max(float(projection.availability_probability), 0.0)
        for pid, projection in projections.items()
    }
    regrets: dict[str, dict[int, float]] = {
        "legacy_point_policy": {},
        "live_selector": {},
        "written_rule": {},
        "sleeper_raw": {},
    }
    for roster in snapshot.rosters:
        all_lineups = legal_lineups(roster.player_ids, snapshot.players, snapshot.league)
        if not all_lineups:
            continue
        eligible = set(_eligible_player_ids(snapshot, roster, projections))
        lineups = [
            lineup for lineup in all_lineups if all(pid in eligible for pid in lineup.player_ids)
        ]
        if not lineups:
            continue
        actual_optimal = max(_lineup_cost(lineup.player_ids, actual) for lineup in all_lineups)
        matchup = next(
            (
                item
                for item in snapshot.matchups
                if item.roster_id == roster.roster_id and item.week == snapshot.week
            ),
            None,
        )
        opponent = next(
            (
                item
                for item in snapshot.matchups
                if matchup is not None
                and matchup.matchup_id is not None
                and item.week == snapshot.week
                and item.matchup_id == matchup.matchup_id
                and item.roster_id != roster.roster_id
            ),
            None,
        )
        opponent_scores = (
            _opponent_score_draws(snapshot, opponent, projections, policy_values, draws, index)
            if opponent is not None
            else None
        )
        legacy_point_lineup = _pick_legacy_point_policy(lineups, policy_values)
        live_lineup = select_lineup(lineups, draws, player_ids, opponent_scores)
        rule_lineup = _pick_written_rule(lineups, means, tuple(roster.starters), availability)
        raw_lineup = _pick_sleeper_raw(lineups, sleeper)
        regrets["legacy_point_policy"][roster.roster_id] = actual_optimal - _lineup_cost(
            legacy_point_lineup.player_ids, actual
        )
        regrets["live_selector"][roster.roster_id] = actual_optimal - _lineup_cost(
            live_lineup.player_ids, actual
        )
        regrets["written_rule"][roster.roster_id] = actual_optimal - _lineup_cost(
            rule_lineup.player_ids, actual
        )
        regrets["sleeper_raw"][roster.roster_id] = actual_optimal - _lineup_cost(
            raw_lineup.player_ids, actual
        )
    return regrets


def _evaluate_live_decision(
    snapshot: Snapshot,
    model: DistributionModel,
    seed: int,
) -> LiveDecisionResult:
    statuses: dict[int, str] = {}
    executed: dict[int, list[str]] = {}
    for roster in snapshot.rosters:
        live_snapshot = snapshot.model_copy(update={"user_roster_id": roster.roster_id})
        recs = decide_lineup(
            live_snapshot,
            model,
            as_of=snapshot.manifest.created_at,
            n=BACKTEST_SAMPLES,
            seed=seed,
        )
        rec = recs[0]
        statuses[roster.roster_id] = rec.status
        if rec.status == "BLOCKED":
            continue
        if rec.status == "RECOMMEND":
            executed[roster.roster_id] = list(rec.player_ids)
        else:
            executed[roster.roster_id] = list(rec.partner_player_ids)
    actual = snapshot.actual_points
    regrets: dict[int, float] = {}
    for roster_id, lineup_ids in executed.items():
        roster = next(item for item in snapshot.rosters if item.roster_id == roster_id)
        all_lineups = legal_lineups(roster.player_ids, snapshot.players, snapshot.league)
        actual_optimal = max(_lineup_cost(lineup.player_ids, actual) for lineup in all_lineups)
        regrets[roster_id] = actual_optimal - _lineup_cost(tuple(lineup_ids), actual)
    blocked = [roster_id for roster_id, status in statuses.items() if status == "BLOCKED"]
    return LiveDecisionResult(
        regrets=regrets,
        statuses=statuses,
        executed=executed,
        blocked_rosters=blocked,
    )


def _render_report(result: BacktestResult) -> str:
    lines = ["# Backtest report", ""]
    for gate in result.gates:
        status = "PASS" if gate.passed else "FAIL"
        lines.append(f"- {status} {gate.name}: {gate.detail}")
    lines.append("")
    lines.append("## Metrics")
    lines.append("")
    for key, value in sorted(result.metrics.items()):
        lines.append(f"- {key}: {value}")
    lines.append("")
    return "\n".join(lines)


def run_backtest(
    dataset_dir: Path | str,
    out_path: Path | str | None = None,
    policy: Policy | None = None,
) -> BacktestResult:
    dataset_path = Path(dataset_dir)
    payload = _dataset_json(dataset_path)
    history = _load_history(payload)
    seasons = [int(season) for season in payload.get("seasons", [])]
    evaluation_weeks = [int(week) for week in payload.get("evaluation_weeks", [])]
    scoring_settings = payload.get("scoring_settings")
    gates: list[GateResult] = []
    metrics: dict[str, Any] = {}
    all_samples_crps: list[float] = []
    all_normal_crps: list[float] = []
    all_actual: list[float] = []
    all_predicted: list[float] = []
    all_positions: list[str] = []
    per_position_coverage: dict[str, list[float]] = {}
    level_sum: dict[float, float] = {}
    level_rows = 0
    level_sum: dict[float, float] = {}
    level_rows = 0
    games: list[dict[str, Any]] = []
    regret_totals: dict[str, float] = {
        "legacy_point_policy": 0.0,
        "live_selector": 0.0,
        "live_decision": 0.0,
        "written_rule": 0.0,
        "sleeper_raw": 0.0,
    }
    weekly_regret: dict[int, dict[str, float]] = {}
    realized_totals: dict[str, dict[str, float]] = {
        key: {policy_key: 0.0 for policy_key in REALIZED_POLICIES} for key in REALIZED_KEYS
    }
    live_decision_blocked = 0
    snapshot_root_policy = policy or load_policy()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        store = SnapshotStore(tmp_root, snapshot_root_policy)
        for index, week in enumerate(evaluation_weeks):
            snapshot_rel = (payload.get("snapshots") or {}).get(str(week))
            if not snapshot_rel:
                continue
            snapshot_dir = dataset_path / snapshot_rel
            snapshot_id = f"bt-w{week}"
            store.import_dir(snapshot_dir, snapshot_id)
            snapshot = _pre_kickoff_projections(store.load(snapshot_id))
            artifact = calibrate(
                history,
                train_seasons=seasons,
                through_week=max(week - 1, 0),
                scoring_settings=scoring_settings,
            )
            model = DistributionModel(artifact)
            projections = build_projections(snapshot, artifact)
            seed = 4000 + index
            player_eval = _evaluate_player_rows(snapshot, artifact, projections, model, seed)
            if player_eval:
                metrics[f"week{week}_coverage"] = round(player_eval["coverage"], 4)
                metrics[f"week{week}_crps"] = round(player_eval["crps"], 4)
                all_actual.extend(player_eval["actuals"])
                all_predicted.extend(player_eval["predicted"])
                all_positions.extend(player_eval["positions"])
                all_samples_crps.extend(player_eval["sample_crps_rows"].tolist())
                all_normal_crps.extend(player_eval["normal_crps_rows"].tolist())
                per_position_coverage.setdefault("ALL", []).append(player_eval["coverage"])
                for position, value in player_eval["position_coverage"].items():
                    per_position_coverage.setdefault(position, []).append(value)
                count = int(player_eval["row_count"])
                level_rows += count
                for level_value, covered in player_eval["level_coverage"].items():
                    level_sum[level_value] = level_sum.get(level_value, 0.0) + covered * count
            games.extend(_evaluate_games(snapshot, projections, model, seed + 100))
            regrets = _evaluate_regret(snapshot, projections, model, seed + 200)
            live = _evaluate_live_decision(snapshot, model, seed + 300)
            regrets["live_decision"] = live.regrets
            live_decision_blocked += len(live.blocked_rosters)
            weekly_regret[week] = {
                method: round(sum(values.values()), 4) for method, values in regrets.items()
            }
            for method, values in regrets.items():
                regret_totals[method] += sum(values.values())
            realized = _evaluate_realized_wins(snapshot, projections, model, seed + 200, live)
            for key, per_policy in realized.items():
                for policy_key, value in per_policy.items():
                    realized_totals[key][policy_key] += value
    if not all_actual:
        _check_gate(gates, "G3_coverage", False, "no evaluation rows")
        _check_gate(gates, "G3_crps", False, "no evaluation rows")
    else:
        position_average = {
            position: float(np.mean(values))
            for position, values in sorted(per_position_coverage.items())
            if position != "ALL"
        }
        overall_cov = float(np.mean(per_position_coverage.get("ALL", [0.0])))
        min_position_cov = min(position_average.values()) if position_average else 0.0
        coverage_ok = 0.75 <= overall_cov <= 0.85 and min_position_cov >= 0.65
        metrics["player_coverage"] = round(overall_cov, 4)
        metrics["position_coverage"] = {
            key: round(value, 4) for key, value in position_average.items()
        }
        _check_gate(
            gates,
            "G3_coverage",
            coverage_ok,
            f"overall={overall_cov:.3f} min_position={min_position_cov:.3f}",
        )
        pooled_crps = float(np.mean(all_samples_crps))
        baseline_crps = float(np.mean(all_normal_crps))
        metrics["pooled_crps"] = round(pooled_crps, 4)
        metrics["normal_plus_floor_crps"] = round(baseline_crps, 4)
        _check_gate(
            gates,
            "G3_crps",
            pooled_crps < baseline_crps,
            f"model={pooled_crps:.4f} baseline={baseline_crps:.4f}",
        )
        metrics["projection_mae"] = round(mae(np.array(all_predicted), np.array(all_actual)), 4)
        metrics["projection_rmse"] = round(rmse(np.array(all_predicted), np.array(all_actual)), 4)
    if games:
        probs = np.array([game["prob"] for game in games], dtype=np.float64)
        outcomes = np.array([game["outcome"] for game in games], dtype=np.float64)
        model_brier = brier_score(probs, outcomes)
        logistic_probs = np.zeros_like(probs)
        for week in sorted({game["week"] for game in games}):
            train = [game for game in games if game["week"] != week]
            test_idx = [i for i, game in enumerate(games) if game["week"] == week]
            if not train:
                logistic_probs[test_idx] = 0.5
                continue
            train_margins = np.array([game["margin"] for game in train], dtype=np.float64)
            train_outcomes = np.array([game["outcome"] for game in train], dtype=np.float64)
            intercept, slope = fit_logistic_margin(train_margins, train_outcomes)
            test_margins = np.array([games[i]["margin"] for i in test_idx], dtype=np.float64)
            logistic_probs[test_idx] = predict_logistic(intercept, slope, test_margins)
        logistic_brier = brier_score(logistic_probs, outcomes)
        game_ece = expected_calibration_error(probs, outcomes)
        metrics["game_brier"] = round(model_brier, 4)
        metrics["logistic_baseline_brier"] = round(logistic_brier, 4)
        metrics["game_ece"] = round(game_ece, 4)
        metrics["game_count"] = len(games)
        _check_gate(
            gates,
            "G3_brier",
            model_brier <= logistic_brier + 0.005,
            f"model={model_brier:.4f} logistic_baseline={logistic_brier:.4f}",
        )
    else:
        _check_gate(gates, "G3_brier", False, "no evaluation games")
    if level_rows:
        interval_ece = float(
            np.mean(
                [abs(level - level_sum.get(level, 0.0) / level_rows) for level in sorted(level_sum)]
            )
        )
        metrics["interval_ece"] = round(interval_ece, 4)
        _check_gate(
            gates,
            "G3_ece",
            interval_ece <= 0.05,
            f"interval_ece={interval_ece:.4f} levels={len(level_sum)}",
        )
    else:
        _check_gate(gates, "G3_ece", False, "no interval rows")
    _check_gate(
        gates,
        "G4_regret_policy_vs_written",
        regret_totals["legacy_point_policy"] < regret_totals["written_rule"],
        (
            f"legacy_point_policy={regret_totals['legacy_point_policy']:.3f} "
            f"written_rule={regret_totals['written_rule']:.3f}"
        ),
    )
    _check_gate(
        gates,
        "G4_regret_policy_vs_sleeper",
        regret_totals["legacy_point_policy"] < regret_totals["sleeper_raw"],
        (
            f"legacy_point_policy={regret_totals['legacy_point_policy']:.3f} "
            f"sleeper_raw={regret_totals['sleeper_raw']:.3f}"
        ),
    )
    worst_week_penalty = max(
        (
            max(
                values["legacy_point_policy"] - values["written_rule"],
                values["legacy_point_policy"] - values["sleeper_raw"],
            )
            for values in weekly_regret.values()
        ),
        default=0.0,
    )
    _check_gate(
        gates,
        "G4_per_week_regret",
        worst_week_penalty <= 2.0,
        f"worst_week_legacy_point_policy_minus_baseline={worst_week_penalty:.3f}",
    )
    for key in (
        "realized_wins",
        "realized_losses",
        "realized_ties",
        "win_evaluated_rosters",
        "forgone_win_evaluated_rosters",
    ):
        metrics[key] = {
            policy_key: int(value) for policy_key, value in realized_totals[key].items()
        }
    metrics["forgone_win_regret"] = {
        policy_key: round(value, 4)
        for policy_key, value in realized_totals["forgone_win_regret"].items()
    }
    metrics["live_decision_blocked"] = live_decision_blocked
    metrics["regret_totals"] = {key: round(value, 4) for key, value in regret_totals.items()}
    metrics["weekly_regret"] = weekly_regret
    result = BacktestResult(gates=gates, metrics=metrics)
    if out_path is not None:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_render_report(result))
        result.report_path = str(path)
    return result
