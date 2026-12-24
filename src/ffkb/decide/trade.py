from __future__ import annotations

import heapq
from datetime import datetime
from itertools import combinations

from ffkb.decide.lineup import is_available, user_roster_id
from ffkb.decide.objective import RosterPolicy, compare_policies
from ffkb.decide.waiver import roster_is_legal
from ffkb.domain.models import Recommendation
from ffkb.domain.playoffs import transactions_disabled
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel
from ffkb.model.projection import build_projections
from ffkb.model.simulate import (
    SeasonSimulation,
    prepare_season_draws,
    simulate_season,
)

MAX_SHAPES_PER_RIVAL = 25


def _rival_for_get(snapshot: Snapshot, user_id: int, get_ids: list[str]) -> int | None:
    matches = [
        roster.roster_id
        for roster in snapshot.rosters
        if roster.roster_id != user_id and all(pid in roster.player_ids for pid in get_ids)
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def _evaluate_internal(
    snapshot: Snapshot,
    model: DistributionModel,
    give_ids: list[str],
    get_ids: list[str],
    user_id: int,
    rival_id: int,
    n: int,
    seed: int,
    run: str,
    draws_by_week: dict | None,
    baseline_simulation: SeasonSimulation | None,
    projections: dict | None = None,
) -> Recommendation:
    snapshot_id = snapshot.manifest.snapshot_id
    user_roster = next(r for r in snapshot.rosters if r.roster_id == user_id)
    rival_roster = next(r for r in snapshot.rosters if r.roster_id == rival_id)
    give_unique = list(dict.fromkeys(give_ids))
    get_unique = list(dict.fromkeys(get_ids))
    decision_id = (
        f"trade-{snapshot_id}-w{snapshot.week}-"
        f"{'-'.join(sorted(give_unique))}--{'-'.join(sorted(get_unique))}"
    )
    if (
        not give_unique
        or not get_unique
        or any(pid not in user_roster.player_ids for pid in give_unique)
        or any(pid not in rival_roster.player_ids for pid in get_unique)
        or set(give_unique) & set(get_unique)
    ):
        return Recommendation(
            decision_id=decision_id,
            kind="trade",
            status="BLOCKED",
            action="INVALID_TRADE",
            player_ids=give_unique,
            partner_player_ids=get_unique,
            expected_delta=0.0,
            ci95=(0.0, 0.0),
            rationale=["players do not belong to the expected rosters"],
            snapshot_id=snapshot_id,
            run_id=run,
            evidence={"label": "INVALID_TRADE"},
        )
    new_user = [pid for pid in user_roster.player_ids if pid not in set(give_unique)] + get_unique
    new_rival = [pid for pid in rival_roster.player_ids if pid not in set(get_unique)] + give_unique
    if not roster_is_legal(snapshot, new_user) or not roster_is_legal(snapshot, new_rival):
        return Recommendation(
            decision_id=decision_id,
            kind="trade",
            status="BLOCKED",
            action="ILLEGAL_ROSTER",
            player_ids=give_unique,
            partner_player_ids=get_unique,
            expected_delta=0.0,
            ci95=(0.0, 0.0),
            rationale=["trade produces an illegal roster or exceeds roster capacity"],
            snapshot_id=snapshot_id,
            run_id=run,
            evidence={"label": "ILLEGAL_ROSTER"},
        )
    baseline = RosterPolicy(roster_overrides={}, subject_roster_ids=(user_id, rival_id))
    alternative = RosterPolicy(
        roster_overrides={user_id: new_user, rival_id: new_rival},
        subject_roster_ids=(user_id, rival_id),
    )
    delta = compare_policies(
        snapshot,
        model,
        baseline,
        alternative,
        n,
        seed,
        draws_by_week=draws_by_week,
        baseline_simulation=baseline_simulation,
    )
    user_metrics = delta.by_roster.get(str(user_id), {})
    rival_metrics = delta.by_roster.get(str(rival_id), {})
    my_wins = user_metrics.get("delta_expected_wins", delta.primary)
    rival_wins = rival_metrics.get("delta_expected_wins", delta.primary)
    my_playoff = user_metrics.get("delta_playoff_probability")
    rival_playoff = rival_metrics.get("delta_playoff_probability")
    my_title = user_metrics.get("delta_title_probability")
    rival_title = rival_metrics.get("delta_title_probability")
    if my_wins.ci95[0] > 0.0 and rival_wins.mean >= 0.0:
        label = "OFFER"
        status = "RECOMMEND"
    elif my_wins.ci95[0] > 0.0 and rival_wins.mean < 0.0:
        label = "NEEDS_OVERPAY"
        status = "HOLD"
    else:
        label = "DECLINE"
        status = "HOLD"
    if projections is None:
        projections = build_projections(snapshot, model.artifact)
    projection_means = [
        f"{pid}:{projections[pid].mean:.6f}"
        for pid in sorted(set(give_unique) | set(get_unique))
        if pid in projections
    ]
    evidence: dict[str, float | str | list[str]] = {
        "label": label,
        "projection_means": projection_means,
        "rival_delta_mean": rival_wins.mean,
        "rival_ci95_low": rival_wins.ci95[0],
        "rival_ci95_high": rival_wins.ci95[1],
        "my_delta_playoff_probability": my_playoff.mean if my_playoff else 0.0,
        "rival_delta_playoff_probability": rival_playoff.mean if rival_playoff else 0.0,
        "my_delta_title_probability": my_title.mean if my_title else 0.0,
        "rival_delta_title_probability": rival_title.mean if rival_title else 0.0,
        "rival_roster_id": str(rival_id),
    }
    rationale = [
        f"label={label}",
        (
            f"my delta_expected_wins={my_wins.mean:.6f} "
            f"ci95=[{my_wins.ci95[0]:.6f},{my_wins.ci95[1]:.6f}]"
        ),
        (
            f"rival delta_expected_wins={rival_wins.mean:.6f} "
            f"ci95=[{rival_wins.ci95[0]:.6f},{rival_wins.ci95[1]:.6f}]"
        ),
        (
            f"my delta_playoff_probability={my_playoff.mean:.6f}"
            if my_playoff is not None
            else "my delta_playoff_probability=0"
        ),
    ]
    return Recommendation(
        decision_id=decision_id,
        kind="trade",
        status=status,
        action=label,
        player_ids=give_unique,
        partner_player_ids=get_unique,
        expected_delta=my_wins.mean,
        ci95=my_wins.ci95,
        rationale=rationale,
        snapshot_id=snapshot_id,
        run_id=run,
        evidence=evidence,
    )


def evaluate_trade(
    snapshot: Snapshot,
    model: DistributionModel,
    give_ids: list[str],
    get_ids: list[str],
    n: int,
    seed: int,
    run_id: str | None = None,
    draws_by_week: dict | None = None,
    baseline_simulation: SeasonSimulation | None = None,
    as_of: datetime | None = None,
) -> Recommendation:
    snapshot_id = snapshot.manifest.snapshot_id
    run = run_id or f"trade-evaluate-{snapshot_id}-s{seed}"
    if transactions_disabled(snapshot.league.playoff_format):
        return Recommendation(
            decision_id=f"trade-{snapshot_id}-w{snapshot.week}",
            kind="trade",
            status="BLOCKED",
            action="PLAYOFF_POINTS_NO_TRADES",
            player_ids=list(dict.fromkeys(give_ids)),
            partner_player_ids=list(dict.fromkeys(get_ids)),
            expected_delta=0.0,
            ci95=(0.0, 0.0),
            rationale=["playoff points format disables trades"],
            snapshot_id=snapshot_id,
            run_id=run,
            evidence={"label": "PLAYOFF_POINTS_NO_TRADES"},
        )
    user_id = user_roster_id(snapshot)
    effective_as_of = as_of or snapshot.manifest.created_at
    unavailable = sorted(
        pid
        for pid in dict.fromkeys([*give_ids, *get_ids])
        if pid not in snapshot.players
        or not is_available(snapshot.players[pid], snapshot, effective_as_of)
    )
    if unavailable:
        return Recommendation(
            decision_id=(
                f"trade-{snapshot_id}-w{snapshot.week}-"
                f"{'-'.join(sorted(set(give_ids)))}--{'-'.join(sorted(set(get_ids)))}"
            ),
            kind="trade",
            status="BLOCKED",
            action="UNAVAILABLE",
            player_ids=list(dict.fromkeys(give_ids)),
            partner_player_ids=list(dict.fromkeys(get_ids)),
            expected_delta=0.0,
            ci95=(0.0, 0.0),
            rationale=[f"players unavailable at as_of: {', '.join(unavailable)}"],
            snapshot_id=snapshot_id,
            run_id=run,
            evidence={"label": "UNAVAILABLE", "unavailable_players": unavailable},
        )

    rival_id = _rival_for_get(snapshot, user_id, list(get_ids))
    if rival_id is None:
        return Recommendation(
            decision_id=(
                f"trade-{snapshot_id}-w{snapshot.week}-"
                f"{'-'.join(sorted(set(give_ids)))}--{'-'.join(sorted(set(get_ids)))}"
            ),
            kind="trade",
            status="BLOCKED",
            action="UNKNOWN_RIVAL",
            player_ids=list(give_ids),
            partner_player_ids=list(get_ids),
            expected_delta=0.0,
            ci95=(0.0, 0.0),
            rationale=["get_ids do not belong to exactly one rival roster"],
            snapshot_id=snapshot_id,
            run_id=run,
            evidence={"label": "UNKNOWN_RIVAL"},
        )
    return _evaluate_internal(
        snapshot,
        model,
        give_ids,
        get_ids,
        user_id,
        rival_id,
        n,
        seed,
        run,
        draws_by_week,
        baseline_simulation,
        None,
    )


def _candidate_shapes(
    user_ids: list[str],
    rival_ids: list[str],
    means: dict[str, float],
    keep: int,
) -> list[tuple[float, tuple[str, ...], tuple[str, ...]]]:
    shapes = ((1, 1), (2, 2), (2, 1), (1, 2))
    base = keep // len(shapes)
    remainder = keep % len(shapes)
    selected: list[tuple[float, tuple[str, ...], tuple[str, ...]]] = []
    for idx, (give_size, get_size) in enumerate(shapes):
        quota = base + (1 if idx < remainder else 0)
        if quota <= 0:
            continue
        give_combos = list(combinations(user_ids, give_size))
        get_combos = list(combinations(rival_ids, get_size))
        bucket: list[tuple[float, tuple[str, ...], tuple[str, ...]]] = []
        for give in give_combos:
            give_value = sum(means.get(pid, 0.0) for pid in give)
            for get in get_combos:
                get_value = sum(means.get(pid, 0.0) for pid in get)
                bucket.append((get_value - give_value, give, get))
        selected.extend(
            heapq.nlargest(
                quota,
                bucket,
                key=lambda item: (item[0], item[1], item[2]),
            )
        )
    return selected


def scan_trades(
    snapshot: Snapshot,
    model: DistributionModel,
    as_of: datetime,
    n: int,
    seed: int,
    run_id: str | None = None,
    draws_by_week: dict | None = None,
    prefilter: int = MAX_SHAPES_PER_RIVAL,
) -> list[Recommendation]:
    snapshot_id = snapshot.manifest.snapshot_id
    run = run_id or f"trade-scan-{snapshot_id}-s{seed}"
    if transactions_disabled(snapshot.league.playoff_format):
        return [
            Recommendation(
                decision_id=f"trade-{snapshot_id}-w{snapshot.week}",
                kind="trade",
                status="BLOCKED",
                action="PLAYOFF_POINTS_NO_TRADES",
                player_ids=[],
                partner_player_ids=[],
                expected_delta=0.0,
                ci95=(0.0, 0.0),
                rationale=["playoff points format disables trades"],
                snapshot_id=snapshot_id,
                run_id=run,
                evidence={"label": "PLAYOFF_POINTS_NO_TRADES"},
            )
        ]
    user_id = user_roster_id(snapshot)
    user_roster = next(r for r in snapshot.rosters if r.roster_id == user_id)
    available_user_ids = [
        pid
        for pid in user_roster.player_ids
        if pid in snapshot.players and is_available(snapshot.players[pid], snapshot, as_of)
    ]
    available_rival_ids = {
        rival.roster_id: [
            pid
            for pid in rival.player_ids
            if pid in snapshot.players and is_available(snapshot.players[pid], snapshot, as_of)
        ]
        for rival in snapshot.rosters
        if rival.roster_id != user_id
    }
    if not available_user_ids or not any(available_rival_ids.values()):
        return []
    projections = build_projections(snapshot, model.artifact)
    means = {
        pid: (
            projection.mean * projection.availability_probability
            if projection.projection_status != "none"
            else 0.0
        )
        for pid, projection in projections.items()
    }
    draws = draws_by_week or prepare_season_draws(snapshot, model, n, seed)
    baseline_sim = simulate_season(snapshot, model, {}, "optimal", n, seed, draws_by_week=draws)
    recommendations: list[Recommendation] = []
    seen_shapes: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
    for rival in sorted(snapshot.rosters, key=lambda item: item.roster_id):
        if rival.roster_id == user_id:
            continue
        shapes = _candidate_shapes(
            sorted(available_user_ids),
            sorted(available_rival_ids[rival.roster_id]),
            means,
            prefilter,
        )
        for _score, give, get in shapes:
            key = (tuple(sorted(give)), tuple(sorted(get)))
            if key in seen_shapes:
                continue
            seen_shapes.add(key)
            new_user = [pid for pid in user_roster.player_ids if pid not in set(give)] + list(get)
            new_rival = [pid for pid in rival.player_ids if pid not in set(get)] + list(give)
            if not roster_is_legal(snapshot, new_user) or not roster_is_legal(snapshot, new_rival):
                continue
            recommendations.append(
                _evaluate_internal(
                    snapshot,
                    model,
                    list(give),
                    list(get),
                    user_id,
                    rival.roster_id,
                    n,
                    seed,
                    run,
                    draws,
                    baseline_sim,
                    projections,
                )
            )
    recommendations.sort(key=lambda rec: (-rec.expected_delta, rec.decision_id))
    return recommendations
