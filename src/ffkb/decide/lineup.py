from __future__ import annotations

from datetime import datetime
from typing import Any

import numpy as np

from ffkb.decide.context import subset_snapshot
from ffkb.decide.objective import (
    LineupPolicy,
    compare_policies,
)
from ffkb.domain.lineup import legal_lineups
from ffkb.domain.models import Player, Recommendation
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel, sorted_player_ids
from ffkb.model.projection import build_projections

INACTIVE_STATUSES = frozenset({"OUT", "IR", "PUP", "SUSPENDED", "DOUBTFUL", "UNKNOWN"})


def select_lineup(
    lineups: list[Any],
    draws: np.ndarray,
    player_ids: list[str],
    opponent_scores: np.ndarray | None,
) -> Any:
    index = {pid: i for i, pid in enumerate(player_ids)}
    best_lineup = lineups[0]
    best_key = (-1.0, -1e18)
    for lineup in lineups:
        columns = [index[pid] for pid in lineup.player_ids if pid in index]
        scores = draws[:, columns].sum(axis=1) if columns else np.zeros(draws.shape[0])
        expected_points = float(scores.mean())
        if opponent_scores is None:
            win_probability = expected_points
        else:
            win_probability = float(
                np.mean(scores > opponent_scores) + 0.5 * np.mean(scores == opponent_scores)
            )
        key = (win_probability, expected_points)
        if key > best_key:
            best_key = key
            best_lineup = lineup
    return best_lineup


def user_roster_id(snapshot: Snapshot) -> int:
    if snapshot.user_roster_id is None:
        raise ValueError("snapshot has no user_roster_id")
    return snapshot.user_roster_id


def is_available(player: Player, snapshot: Snapshot, as_of: datetime) -> bool:
    if player.status in INACTIVE_STATUSES:
        return False
    if player.bye_week == snapshot.week or (
        player.team is not None and player.team in snapshot.bye_teams
    ):
        return False
    if player.team is not None:
        kickoff = snapshot.kickoffs.get(player.team)
        if kickoff is not None and kickoff <= as_of:
            return False
    return True


def opponent_roster_id(snapshot: Snapshot, roster_id: int) -> int | None:
    matchup = next(
        (m for m in snapshot.matchups if m.roster_id == roster_id and m.week == snapshot.week),
        None,
    )
    if matchup is None and snapshot.matchups:
        matchup = next((m for m in snapshot.matchups if m.roster_id == roster_id), None)
    if matchup is None or matchup.matchup_id is None:
        return None
    for other in snapshot.matchups:
        if (
            other.week == snapshot.week
            and other.matchup_id == matchup.matchup_id
            and other.roster_id != roster_id
        ):
            return other.roster_id
    return None


def decide_lineup(
    snapshot: Snapshot,
    model: DistributionModel,
    as_of: datetime,
    n: int,
    seed: int,
    run_id: str | None = None,
) -> list[Recommendation]:
    snapshot_id = snapshot.manifest.snapshot_id
    run = run_id or f"lineup-{snapshot_id}-s{seed}"
    user_id = user_roster_id(snapshot)
    roster = next((r for r in snapshot.rosters if r.roster_id == user_id), None)
    if roster is None:
        raise ValueError(f"user roster {user_id} not found")
    user_matchup = next(
        (m for m in snapshot.matchups if m.roster_id == user_id and m.week == snapshot.week),
        None,
    )
    as_set = (
        list(user_matchup.starters)
        if user_matchup and user_matchup.starters
        else list(roster.starters)
    )
    opponent_id = opponent_roster_id(snapshot, user_id)
    opponent_roster = (
        next((r for r in snapshot.rosters if r.roster_id == opponent_id), None)
        if opponent_id is not None
        else None
    )
    needed_ids = list(roster.player_ids)
    if opponent_roster is not None:
        needed_ids.extend(opponent_roster.player_ids)
    needed_ids.extend(as_set)
    decision_snapshot = subset_snapshot(snapshot, needed_ids)
    projections = build_projections(decision_snapshot, model.artifact)
    available_ids = [
        pid
        for pid in roster.player_ids
        if pid in decision_snapshot.players
        and is_available(decision_snapshot.players[pid], snapshot, as_of)
        and projections.get(pid) is not None
        and projections[pid].projection_status != "none"
    ]
    lineups = legal_lineups(available_ids, decision_snapshot.players, snapshot.league)
    if not lineups:
        return [
            Recommendation(
                decision_id=f"lineup-{snapshot_id}-w{snapshot.week}",
                kind="lineup",
                status="BLOCKED",
                action="NO_LEGAL_LINEUP",
                player_ids=[],
                partner_player_ids=list(roster.starters),
                expected_delta=0.0,
                ci95=(0.0, 0.0),
                rationale=["no legal lineup from available projected players"],
                snapshot_id=snapshot_id,
                run_id=run,
                evidence={"available_players": available_ids},
            )
        ]
    opponent_lineup_ids: tuple[str, ...] | None = None
    if opponent_id is not None and opponent_roster is not None:
        opponent_available = [
            pid
            for pid in opponent_roster.player_ids
            if pid in decision_snapshot.players
            and is_available(decision_snapshot.players[pid], snapshot, as_of)
            and projections.get(pid) is not None
            and projections[pid].projection_status != "none"
        ]
        opponent_lineups = legal_lineups(
            opponent_available, decision_snapshot.players, snapshot.league
        )
        if not opponent_lineups:
            opponent_lineups = legal_lineups(
                opponent_roster.player_ids, decision_snapshot.players, snapshot.league
            )
        if opponent_lineups:

            def expected_value(pid: str) -> float:
                projection = projections.get(pid)
                if projection is None:
                    return 0.0
                return projection.mean * projection.availability_probability

            best_opponent = max(
                opponent_lineups,
                key=lambda lineup: sum(expected_value(pid) for pid in lineup.player_ids),
            )
            opponent_lineup_ids = tuple(best_opponent.player_ids)
    draws = model.sample(decision_snapshot, projections, n, seed)
    all_ids = sorted_player_ids(decision_snapshot)
    index = {pid: i for i, pid in enumerate(all_ids)}
    opponent_scores = None
    if opponent_lineup_ids is not None:
        opponent_cols = [index[pid] for pid in opponent_lineup_ids if pid in index]
        opponent_scores = draws[:, opponent_cols].sum(axis=1)
    best_lineup = select_lineup(lineups, draws, all_ids, opponent_scores)
    as_set_cols = [index[pid] for pid in as_set if pid in index]
    as_set_scores = draws[:, as_set_cols].sum(axis=1) if as_set_cols else np.zeros(n)
    as_set_expected_points = float(as_set_scores.mean())
    best_scores = draws[:, [index[pid] for pid in best_lineup.player_ids if pid in index]].sum(
        axis=1
    )
    best_expected_points = float(best_scores.mean())
    win_probability_best: float | None = None
    win_probability_as_set: float | None = None
    if opponent_scores is not None:
        win_probability_best = float(
            np.mean(best_scores > opponent_scores) + 0.5 * np.mean(best_scores == opponent_scores)
        )
        win_probability_as_set = float(
            np.mean(as_set_scores > opponent_scores)
            + 0.5 * np.mean(as_set_scores == opponent_scores)
        )
    baseline_policy = LineupPolicy(
        lineup_player_ids=tuple(as_set),
        opponent_player_ids=opponent_lineup_ids,
        label="as_set",
    )
    alternative_policy = LineupPolicy(
        lineup_player_ids=tuple(best_lineup.player_ids),
        opponent_player_ids=opponent_lineup_ids,
        label="best",
    )
    delta = compare_policies(
        decision_snapshot,
        model,
        baseline_policy,
        alternative_policy,
        n,
        seed,
    )
    primary = delta.primary
    recommend = primary.mean > 0.0 and primary.ci95[0] > 0.0
    status = "RECOMMEND" if recommend else "HOLD"
    action = "SET_LINEUP" if recommend else "KEEP_CURRENT_LINEUP"
    availability_notes: list[str] = []
    for pid in sorted(set(best_lineup.player_ids) | set(as_set)):
        projection = projections.get(pid)
        if projection is not None and 0.0 < projection.availability_probability < 1.0:
            availability_notes.append(f"{pid}:{projection.availability_probability:.2f}")
    points_metric = delta.secondary.get("delta_expected_points")
    projection_means = [
        f"{pid}:{projections[pid].mean:.6f}"
        for pid in sorted(set(best_lineup.player_ids) | set(as_set))
        if pid in projections
    ]
    evidence: dict[str, float | str | list[str]] = {
        "as_set_lineup": as_set,
        "best_lineup": list(best_lineup.player_ids),
        "availability_probabilities": availability_notes,
        "primary_metric": delta.primary_metric,
        "projection_means": projection_means,
        "expected_points_best": best_expected_points,
        "expected_points_as_set": as_set_expected_points,
    }
    if win_probability_best is not None:
        evidence["win_probability_best"] = win_probability_best
        evidence["win_probability_as_set"] = win_probability_as_set or 0.0
    if points_metric is not None:
        evidence["delta_expected_points"] = points_metric.mean
    if opponent_id is not None:
        evidence["opponent_roster_id"] = str(opponent_id)
    rationale = [
        f"as-set lineup: {','.join(as_set)}",
        f"best lineup: {','.join(best_lineup.player_ids)}",
        (
            f"{delta.primary_metric} delta={primary.mean:.6f} "
            f"ci95=[{primary.ci95[0]:.6f},{primary.ci95[1]:.6f}]"
        ),
    ]
    if points_metric is not None:
        rationale.append(
            f"delta_expected_points={points_metric.mean:.6f} "
            f"ci95=[{points_metric.ci95[0]:.6f},{points_metric.ci95[1]:.6f}]"
        )
    if availability_notes:
        rationale.append(f"availability: {','.join(availability_notes)}")
    if any(projections[pid].matchup_factor != 1.0 for pid in available_ids):
        best_ids = set(best_lineup.player_ids)
        matchup_rows: list[str] = []
        for pid in sorted(
            available_ids,
            key=lambda item: (-projections[item].mean, item),
        ):
            projection = projections[pid]
            player = decision_snapshot.players[pid]
            factor = projection.matchup_factor
            grade = "tough" if factor < 0.95 else "soft" if factor > 1.05 else "neutral"
            verdict = "START" if pid in best_ids else "SIT"
            matchup_rows.append(
                f"{pid}|{player.name}|{player.position}|{player.team or '-'}|"
                f"{projection.matchup_opponent or '-'}|{projection.mean:.6f}|"
                f"{factor:.4f}|{grade}|{verdict}"
            )
        evidence["matchup_start_sit"] = matchup_rows
        rationale.append("matchup-adjusted projections applied")
    forecast_ids = [pid for pid in available_ids if projections[pid].weather_note is not None]
    if forecast_ids:
        best_ids = set(best_lineup.player_ids)
        weather_rows: list[str] = []
        for pid in sorted(forecast_ids, key=lambda item: (-projections[item].mean, item)):
            projection = projections[pid]
            player = decision_snapshot.players[pid]
            verdict = "START" if pid in best_ids else "SIT"
            weather_rows.append(
                f"{pid}|{player.name}|{player.position}|{player.team or '-'}|"
                f"{projection.matchup_opponent or '-'}|{projection.mean:.6f}|"
                f"{projection.weather_factor:.4f}|{projection.weather_note}|{verdict}"
            )
        evidence["weather_start_sit"] = weather_rows
        rationale.append("weather forecasts considered")
        if any(projections[pid].weather_factor != 1.0 for pid in forecast_ids):
            rationale.append("weather-adjusted projections applied")
    return [
        Recommendation(
            decision_id=f"lineup-{snapshot_id}-w{snapshot.week}",
            kind="lineup",
            status=status,
            action=action,
            player_ids=list(best_lineup.player_ids),
            partner_player_ids=as_set,
            expected_delta=primary.mean,
            ci95=primary.ci95,
            rationale=rationale,
            snapshot_id=snapshot_id,
            run_id=run,
            evidence=evidence,
        )
    ]
