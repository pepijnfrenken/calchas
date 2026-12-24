from __future__ import annotations

from datetime import datetime

from ffkb.decide.context import subset_snapshot
from ffkb.decide.lineup import is_available, user_roster_id
from ffkb.decide.objective import RosterPolicy, compare_policies
from ffkb.domain.lineup import can_form_legal_lineup, projected_lineup_value
from ffkb.domain.models import PlayerWeekProjection, Recommendation
from ffkb.domain.playoffs import transactions_disabled
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel
from ffkb.model.projection import build_projections
from ffkb.model.simulate import prepare_season_draws, simulate_season

MAX_WAIVER_EVALUATIONS = 25


def roster_is_legal(snapshot: Snapshot, player_ids: list[str]) -> bool:
    capacity = len(snapshot.league.roster_positions)
    if len(player_ids) > capacity:
        return False
    return can_form_legal_lineup(player_ids, snapshot.players, snapshot.league)


def expected_value(projection: PlayerWeekProjection | None) -> float:
    if projection is None or projection.projection_status == "none":
        return 0.0
    return projection.mean * max(projection.availability_probability, 0.0)


def decide_waivers(
    snapshot: Snapshot,
    model: DistributionModel,
    as_of: datetime,
    n: int,
    seed: int,
    run_id: str | None = None,
) -> list[Recommendation]:
    snapshot_id = snapshot.manifest.snapshot_id
    run = run_id or f"waiver-{snapshot_id}-s{seed}"
    if transactions_disabled(snapshot.league.playoff_format):
        return [
            Recommendation(
                decision_id=f"waiver-{snapshot_id}-w{snapshot.week}",
                kind="waiver",
                status="BLOCKED",
                action="PLAYOFF_POINTS_NO_WAIVERS",
                player_ids=[],
                partner_player_ids=[],
                expected_delta=0.0,
                ci95=(0.0, 0.0),
                rationale=["playoff points format disables waivers"],
                snapshot_id=snapshot_id,
                run_id=run,
                evidence={"label": "PLAYOFF_POINTS_NO_WAIVERS"},
            )
        ]
    user_id = user_roster_id(snapshot)
    user_roster = next((r for r in snapshot.rosters if r.roster_id == user_id), None)
    if user_roster is None:
        raise ValueError(f"user roster {user_id} not found")
    projections = build_projections(snapshot, model.artifact)
    rostered = {pid for roster in snapshot.rosters for pid in roster.player_ids}
    candidates = [
        pid
        for pid in sorted(snapshot.players)
        if pid not in rostered
        and pid in projections
        and projections[pid].projection_status != "none"
        and is_available(snapshot.players[pid], snapshot, as_of)
    ]
    candidates.sort(key=lambda pid: (-expected_value(projections.get(pid)), pid))
    drop_order = sorted(
        user_roster.player_ids,
        key=lambda pid: (expected_value(projections.get(pid)), pid),
    )
    expected_values = {pid: expected_value(projections.get(pid)) for pid in snapshot.players}
    baseline_value = projected_lineup_value(
        user_roster.player_ids, snapshot.players, snapshot.league, expected_values
    )
    moves: list[tuple[float, str, str, list[str]]] = []
    blocked_count = 0
    for add_id in candidates:
        best_drop: tuple[float, str, list[str]] | None = None
        best_key: tuple[float, float, str] | None = None
        for drop_id in drop_order:
            if drop_id == add_id:
                continue
            new_ids = [pid for pid in user_roster.player_ids if pid != drop_id] + [add_id]
            if not roster_is_legal(snapshot, new_ids):
                continue
            value = projected_lineup_value(
                new_ids, snapshot.players, snapshot.league, expected_values
            )
            key = (value, -expected_values.get(drop_id, 0.0), drop_id)
            if best_key is None or key > best_key:
                best_key = key
                best_drop = (value, drop_id, new_ids)
        if best_drop is None:
            blocked_count += 1
            continue
        moves.append((best_drop[0] - baseline_value, add_id, best_drop[1], best_drop[2]))
    moves = [move for move in moves if move[0] > 0.0]
    if not moves:
        return []
    moves.sort(key=lambda item: (-item[0], item[1], item[2]))
    total_legal_moves = len(moves)
    moves = moves[:MAX_WAIVER_EVALUATIONS]
    needed_player_ids: list[str] = []
    for roster in snapshot.rosters:
        needed_player_ids.extend(roster.player_ids)
    for _naive_value, add_id, _drop_id, _new_ids in moves:
        needed_player_ids.append(add_id)
    simulation_snapshot = subset_snapshot(snapshot, needed_player_ids)
    draws = prepare_season_draws(simulation_snapshot, model, n, seed)
    baseline_sim = simulate_season(
        simulation_snapshot, model, {}, "optimal", n, seed, draws_by_week=draws
    )
    recommendations: list[Recommendation] = []
    for _naive_value, add_id, drop_id, new_ids in moves:
        baseline = RosterPolicy(roster_overrides={}, subject_roster_ids=(user_id,))
        alternative = RosterPolicy(
            roster_overrides={user_id: new_ids},
            subject_roster_ids=(user_id,),
        )
        delta = compare_policies(
            simulation_snapshot,
            model,
            baseline,
            alternative,
            n,
            seed,
            draws_by_week=draws,
            baseline_simulation=baseline_sim,
        )
        roster_metrics = delta.by_roster.get(str(user_id), {})
        wins_metric = roster_metrics.get("delta_expected_wins", delta.primary)
        playoff_metric = roster_metrics.get("delta_playoff_probability")
        title_metric = roster_metrics.get("delta_title_probability")
        playoff_mean = playoff_metric.mean if playoff_metric is not None else 0.0
        should_recommend = (
            wins_metric.mean > 0.0 and wins_metric.ci95[0] > 0.0 and playoff_mean >= 0.0
        )
        status = "RECOMMEND" if should_recommend else "HOLD"
        projection_means = [
            f"{pid}:{projections[pid].mean:.6f}" for pid in (add_id, drop_id) if pid in projections
        ]
        evidence: dict[str, float | str | list[str]] = {
            "delta_playoff_probability": playoff_mean,
            "delta_title_probability": (title_metric.mean if title_metric is not None else 0.0),
            "projected_mean_gain": expected_value(projections.get(add_id))
            - expected_value(projections.get(drop_id)),
            "projected_lineup_gain": _naive_value,
            "projection_means": projection_means,
            "candidates_considered": len(candidates),
            "legal_moves_considered": total_legal_moves,
            "simulated_moves": len(moves),
            "blocked_candidates": blocked_count,
        }
        rationale = [
            f"add {add_id} drop {drop_id}",
            (
                f"delta_expected_wins={wins_metric.mean:.6f} "
                f"ci95=[{wins_metric.ci95[0]:.6f},{wins_metric.ci95[1]:.6f}]"
            ),
            f"delta_playoff_probability={playoff_mean:.6f}",
        ]
        if snapshot.league.waiver_type == "faab":
            evidence["bid_amount"] = "POLICY_INPUT_REQUIRED"
            rationale.append("FAAB bid_amount=POLICY_INPUT_REQUIRED")
        rationale.append(
            f"candidates_considered={len(candidates)} legal_moves={total_legal_moves} "
            f"simulated={len(moves)} blocked={blocked_count}"
        )
        recommendations.append(
            Recommendation(
                decision_id=f"waiver-{snapshot_id}-w{snapshot.week}-{add_id}-{drop_id}",
                kind="waiver",
                status=status,
                action=f"ADD {add_id} DROP {drop_id}",
                player_ids=[add_id],
                partner_player_ids=[drop_id],
                expected_delta=wins_metric.mean,
                ci95=wins_metric.ci95,
                rationale=rationale,
                snapshot_id=snapshot_id,
                run_id=run,
                evidence=evidence,
            )
        )
    accepted_roster = list(user_roster.player_ids)
    accepted_by_player: dict[str, str] = {}
    recommendable = sorted(
        (rec for rec in recommendations if rec.status == "RECOMMEND"),
        key=lambda rec: (-rec.expected_delta, rec.decision_id),
    )
    resolved: dict[str, Recommendation] = {}
    for rec in recommendable:
        add_id = rec.player_ids[0]
        drop_id = rec.partner_player_ids[0]
        conflict_add = accepted_by_player.get(add_id)
        conflict_drop = accepted_by_player.get(drop_id)
        if conflict_add is not None or conflict_drop is not None:
            if conflict_add is not None:
                conflict_line = f"conflict=add {add_id} already accepted in {conflict_add}"
            else:
                conflict_line = f"conflict=drop {drop_id} already accepted in {conflict_drop}"
            resolved[rec.decision_id] = rec.model_copy(
                update={
                    "status": "HOLD",
                    "rationale": [*rec.rationale, conflict_line],
                }
            )
            continue
        candidate_roster = [pid for pid in accepted_roster if pid != drop_id] + [add_id]
        if not roster_is_legal(snapshot, candidate_roster):
            resolved[rec.decision_id] = rec.model_copy(
                update={
                    "status": "HOLD",
                    "rationale": [
                        *rec.rationale,
                        "conflict=combined roster with accepted moves is illegal",
                    ],
                }
            )
            continue
        accepted_roster = candidate_roster
        accepted_by_player[add_id] = rec.decision_id
        accepted_by_player[drop_id] = rec.decision_id
    recommendations = [resolved.get(rec.decision_id, rec) for rec in recommendations]
    recommendations.sort(key=lambda rec: (-rec.expected_delta, rec.decision_id))
    return recommendations[:10]
