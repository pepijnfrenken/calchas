from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ffkb.config import Policy, load_policy
from ffkb.domain.lineup import legal_lineups
from ffkb.domain.scoring import score_stat_line
from ffkb.ingest.snapshot import SnapshotStore


def _append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if stripped:
            rows.append(json.loads(stripped))
    return rows


def resolve_ledger_path(root: Path, ledger_arg: str | None) -> Path:
    path = Path(ledger_arg or "ledger/decisions.jsonl")
    return path if path.is_absolute() else root / path


def find_run_artifact(root: Path, out_arg: str, run_id: str) -> Path:
    out_path = Path(out_arg)
    if not out_path.is_absolute():
        out_path = root / out_path
    matches = sorted(out_path.rglob(f"{run_id}/decisions.json"))
    if not matches:
        raise FileNotFoundError(f"no decisions.json found for run_id {run_id} under {out_path}")
    return matches[-1].parent


def sync_ledger(
    root: Path,
    run_id: str,
    out_arg: str = "runs",
    ledger_arg: str | None = None,
) -> list[dict[str, Any]]:
    artifact = find_run_artifact(root, out_arg, run_id)
    decisions = json.loads((artifact / "decisions.json").read_text())
    manifest_path = artifact / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    ledger_path = resolve_ledger_path(root, ledger_arg)
    existing = {row.get("decision_id") for row in _read_jsonl(ledger_path)}
    model_hash = str(manifest.get("model_artifact_hash", "unknown"))[:12]
    policy_hash_value = str(manifest.get("policy_hash", "unknown"))[:12]
    locked_at = datetime.now(UTC).isoformat()
    new_rows: list[dict[str, Any]] = []
    for decision in decisions:
        decision_id = decision["decision_id"]
        if decision_id in existing:
            continue
        if decision["status"] not in ("RECOMMEND", "HOLD"):
            continue
        if decision["kind"] == "trade":
            chosen_ids = decision["partner_player_ids"]
            alternative_ids = decision["player_ids"]
        else:
            chosen_ids = decision["player_ids"]
            alternative_ids = decision["partner_player_ids"]
        row = {
            "decision_id": decision_id,
            "season": int(manifest.get("season", 0)),
            "week": int(manifest.get("week", 0)),
            "kind": decision["kind"],
            "status": decision["status"],
            "action": decision["action"],
            "chosen_player_ids": chosen_ids,
            "alternative_player_ids": alternative_ids,
            "expected_delta": decision["expected_delta"],
            "ci95_low": decision["ci95"][0],
            "ci95_high": decision["ci95"][1],
            "snapshot_id": decision["snapshot_id"],
            "run_id": decision["run_id"],
            "rule_id": f"{decision['kind']}:{model_hash}:{policy_hash_value}",
            "locked_at": locked_at,
            "outcome_chosen": None,
            "outcome_alt": None,
            "optimal_points": None,
            "regret_points": None,
            "settled_at": None,
        }
        new_rows.append(row)
    _append_jsonl(ledger_path, new_rows)
    return new_rows


def _actual_points(snapshot: Any) -> dict[str, float]:
    if snapshot.player_stats:
        return {
            player_id: score_stat_line(stats, snapshot.league)
            for player_id, stats in snapshot.player_stats.items()
        }
    return dict(snapshot.actual_points)


def settle(
    root: Path,
    season: int,
    week: int,
    snapshot_id: str,
    ledger_arg: str | None = None,
    policy: Policy | None = None,
) -> list[dict[str, Any]]:
    active_policy = policy or load_policy(root / "config" / "policy.toml")
    ledger_path = resolve_ledger_path(root, ledger_arg)
    decisions = [
        row
        for row in _read_jsonl(ledger_path)
        if int(row.get("season", 0)) == season and int(row.get("week", 0)) == week
    ]
    outcomes_path = ledger_path.parent / "outcomes.jsonl"
    existing_outcomes = _read_jsonl(outcomes_path)
    existing_ids = {row.get("decision_id") for row in existing_outcomes}
    store = SnapshotStore(root, active_policy)
    snapshot = store.load(snapshot_id)
    points = _actual_points(snapshot)
    user_roster_id = snapshot.user_roster_id
    user_roster = next(
        (roster for roster in snapshot.rosters if roster.roster_id == user_roster_id),
        None,
    )
    settled_at = datetime.now(UTC).isoformat()
    events: list[dict[str, Any]] = []
    for decision in decisions:
        decision_id = decision["decision_id"]
        if decision_id in existing_ids:
            continue
        chosen = [str(pid) for pid in decision.get("chosen_player_ids") or []]
        alternative = [str(pid) for pid in decision.get("alternative_player_ids") or []]
        outcome_chosen = sum(points.get(pid, 0.0) for pid in chosen)
        outcome_alt = sum(points.get(pid, 0.0) for pid in alternative)
        optimal = max(outcome_chosen, outcome_alt)
        if decision.get("kind") == "lineup" and user_roster is not None:
            lineups = legal_lineups(user_roster.player_ids, snapshot.players, snapshot.league)
            if lineups:
                optimal = max(
                    sum(points.get(pid, 0.0) for pid in lineup.player_ids) for lineup in lineups
                )
        regret = optimal - outcome_chosen
        expected = float(decision.get("expected_delta") or 0.0)
        close_call = abs(outcome_chosen - outcome_alt) <= 2.0
        close_call_correct = outcome_chosen >= outcome_alt
        event = {
            "event": "outcome",
            "decision_id": decision_id,
            "season": season,
            "week": week,
            "kind": decision.get("kind"),
            "snapshot_id": snapshot_id,
            "chosen_player_ids": chosen,
            "alternative_player_ids": alternative,
            "expected_delta": expected,
            "outcome_chosen": outcome_chosen,
            "outcome_alt": outcome_alt,
            "realized_delta": outcome_chosen - outcome_alt,
            "optimal_points": optimal,
            "regret_points": regret,
            "close_call": close_call,
            "close_call_correct": close_call_correct,
            "settled_at": settled_at,
        }
        events.append(event)
    _append_jsonl(outcomes_path, events)
    return events


def _parse_backtest_metrics(root: Path) -> dict[str, str]:
    report = root / "reports" / "backtest.md"
    if not report.exists():
        return {}
    metrics: dict[str, str] = {}
    for line in report.read_text().splitlines():
        match = re.match(r"^- ([A-Za-z0-9_]+): (.+)$", line.strip())
        if match:
            metrics[match.group(1)] = match.group(2)
    return metrics


def build_scorecard(
    root: Path,
    season: int,
    ledger_dir_arg: str | None,
    out_path: Path | str | None = None,
) -> tuple[str, bool]:
    ledger_dir = Path(ledger_dir_arg or "ledger")
    if not ledger_dir.is_absolute():
        ledger_dir = root / ledger_dir
    decisions = _read_jsonl(ledger_dir / "decisions.jsonl")
    outcomes = [
        row
        for row in _read_jsonl(ledger_dir / "outcomes.jsonl")
        if int(row.get("season", 0)) == season
    ]
    if not outcomes:
        text = "NO_SETTLED_DECISIONS\n"
        if out_path is not None:
            target = Path(out_path)
            if not target.is_absolute():
                target = root / target
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        return text, False
    lineup_outcomes = [row for row in outcomes if row.get("kind") == "lineup"]
    per_week: dict[int, float] = {}
    for row in lineup_outcomes:
        week = int(row.get("week", 0))
        per_week[week] = per_week.get(week, 0.0) + float(row.get("regret_points") or 0.0)
    total_regret = sum(float(row.get("regret_points") or 0.0) for row in lineup_outcomes)
    decision_by_id = {row.get("decision_id"): row for row in decisions}
    waiver_trade = [
        row
        for row in outcomes
        if row.get("kind") in ("waiver", "trade")
        and (decision_by_id.get(row.get("decision_id")) or {}).get("status", "RECOMMEND")
        == "RECOMMEND"
    ]
    realized_points = {
        kind: sum(
            float(row.get("realized_delta") or 0.0)
            for row in waiver_trade
            if row.get("kind") == kind
        )
        for kind in ("waiver", "trade")
    }
    rule_counts: dict[str, int] = {}
    exceptions: list[str] = []
    for row in outcomes:
        decision = decision_by_id.get(row.get("decision_id"))
        if decision is None:
            continue
        rule_id = str(decision.get("rule_id", "unknown"))
        rule_counts[rule_id] = rule_counts.get(rule_id, 0) + 1
        if decision.get("status", "RECOMMEND") != "RECOMMEND":
            continue
        expected = float(row.get("expected_delta") or 0.0)
        realized = float(row.get("realized_delta") or 0.0)
        if (expected > 0 and realized < 0) or (expected < 0 and realized > 0):
            exceptions.append(str(row.get("decision_id")))
    backtest_metrics = _parse_backtest_metrics(root)
    blocked_runs = sorted((root / "runs").rglob("BLOCKED.md")) if (root / "runs").exists() else []
    lines = [f"# Scorecard {season}", ""]
    lines.append(f"- settled_decisions: {len(outcomes)}")
    if lineup_outcomes:
        lines.append(f"- lineup_regret_total: {total_regret:.4f}")
        lines.append("- lineup_regret_per_week:")
        for week in sorted(per_week):
            lines.append(f"  - week {week}: {per_week[week]:.4f}")
    else:
        lines.append("- lineup_regret_total: unavailable (no settled lineup decisions)")
    lines.append(f"- waiver_realized_delta_points: {realized_points['waiver']:.4f}")
    lines.append(f"- trade_realized_delta_points: {realized_points['trade']:.4f}")
    for key in (
        "projection_mae",
        "projection_rmse",
        "player_coverage",
        "position_coverage",
        "game_brier",
        "interval_ece",
    ):
        value = backtest_metrics.get(key)
        lines.append(f"- {key}: {value if value is not None else 'unavailable'}")
    lines.append(f"- blocked_or_stale_runs: {len(blocked_runs)}")
    lines.append("- rule_adherence:")
    if rule_counts:
        total = sum(rule_counts.values())
        for rule_id in sorted(rule_counts):
            count = rule_counts[rule_id]
            lines.append(f"  - {rule_id}: {count}/{total}")
    else:
        lines.append("  - no rule records")
    lines.append("- rule_exceptions:")
    if exceptions:
        for decision_id in sorted(exceptions):
            lines.append(f"  - {decision_id}")
    else:
        lines.append("  - none")
    text = "\n".join(lines) + "\n"
    if out_path is not None:
        target = Path(out_path)
        if not target.is_absolute():
            target = root / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    return text, True
