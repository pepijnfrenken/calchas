from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ffkb.config import ConfigError, Policy, load_policy
from ffkb.decide.lineup import decide_lineup
from ffkb.decide.trade import scan_trades
from ffkb.decide.waiver import decide_waivers
from ffkb.domain.models import Recommendation
from ffkb.ingest.freshness import BlockedReason, validate_snapshot
from ffkb.ingest.snapshot import SnapshotStore
from ffkb.model.distribution import DistributionModel
from ffkb.report.artifacts import (
    artifact_directory,
    make_manifest,
    write_blocked,
    write_decisions,
    write_manifest,
    write_report,
)
from ffkb.report.markdown import render_weekly_report

ARTIFACT_FILES = ("manifest.json", "decisions.json", "report.md", "BLOCKED.md")


class WeeklyResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    artifact_dir: str
    exit_code: int
    decisions: list[Recommendation] = Field(default_factory=list)
    blocked_reasons: list[BlockedReason] = Field(default_factory=list)
    manifest: dict[str, Any] | None = None


def _clean_artifacts(directory: Path) -> None:
    if not directory.exists():
        return
    for name in ARTIFACT_FILES:
        path = directory / name
        if path.exists():
            path.unlink()


def run_weekly(
    snapshot_id: str,
    as_of: datetime,
    seed: int,
    sims: int,
    out_dir: Path | str,
    *,
    root: Path | None = None,
    policy: Policy | None = None,
    model_path: Path | str | None = None,
    trade_sims: int | None = None,
    command: str = "weekly",
) -> WeeklyResult:
    repo_root = Path(root or Path.cwd()).resolve()
    active_policy = policy or load_policy(repo_root / "config" / "policy.toml")
    store = SnapshotStore(repo_root, active_policy)
    snapshot = store.load(snapshot_id)
    run_id = f"{command}-{snapshot_id}-s{seed}"
    out_path = Path(out_dir)
    if not out_path.is_absolute():
        out_path = repo_root / out_path
    art_dir = artifact_directory(out_path, snapshot.season, snapshot.week, snapshot_id, run_id)
    blocked = validate_snapshot(snapshot, as_of, active_policy)
    if blocked:
        _clean_artifacts(art_dir)
        write_blocked(art_dir, blocked)
        return WeeklyResult(
            run_id=run_id,
            artifact_dir=str(art_dir),
            exit_code=2,
            decisions=[],
            blocked_reasons=blocked,
            manifest=None,
        )
    resolved_model = (
        Path(model_path)
        if model_path is not None
        else repo_root / "models" / "distribution_v1.json"
    )
    if not resolved_model.is_absolute():
        resolved_model = repo_root / resolved_model
    if not resolved_model.exists():
        raise ConfigError(f"model artifact not found: {resolved_model}")
    model = DistributionModel.from_file(resolved_model)
    trade_n = trade_sims if trade_sims is not None else active_policy.defaults.trade_scan_sims
    lineup_decisions = decide_lineup(snapshot, model, as_of, sims, seed, run_id=run_id)
    waiver_decisions = decide_waivers(snapshot, model, as_of, sims, seed, run_id=run_id)
    trade_decisions = scan_trades(snapshot, model, as_of, trade_n, seed, run_id=run_id)
    decisions = sorted(
        [*lineup_decisions, *waiver_decisions, *trade_decisions],
        key=lambda rec: (rec.kind, -rec.expected_delta, rec.decision_id),
    )
    manifest = make_manifest(
        command=command,
        run_id=run_id,
        root=repo_root,
        snapshot_id=snapshot_id,
        season=snapshot.season,
        week=snapshot.week,
        policy=active_policy,
        model_artifact_hash=model.artifact.content_hash,
        model_path=str(resolved_model),
        seed=seed,
        sims=sims,
        trade_sims=trade_n,
        as_of=as_of,
        decision_count=len(decisions),
    )
    report = render_weekly_report(
        snapshot=snapshot,
        as_of=as_of,
        decisions=decisions,
        manifest=manifest,
        blocked_reasons=[],
    )
    _clean_artifacts(art_dir)
    write_manifest(art_dir, manifest)
    write_decisions(art_dir, decisions)
    write_report(art_dir, report)
    return WeeklyResult(
        run_id=run_id,
        artifact_dir=str(art_dir),
        exit_code=0,
        decisions=decisions,
        blocked_reasons=[],
        manifest=manifest,
    )


def utc_now() -> datetime:
    return datetime.now(UTC)
