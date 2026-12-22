from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from ffkb.config import Policy
from ffkb.domain.models import Recommendation
from ffkb.ingest.freshness import BlockedReason


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def policy_hash(policy: Policy) -> str:
    payload = json.dumps(policy.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return sha256_text(payload)


def git_sha(root: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return "unknown"
    if result.returncode != 0:
        return "unknown"
    return result.stdout.strip() or "unknown"


def package_version() -> str:
    try:
        return metadata.version("ffkb")
    except metadata.PackageNotFoundError:
        return "0.1.0"


def artifact_directory(
    out_root: Path,
    season: int,
    week: int,
    snapshot_id: str,
    run_id: str,
) -> Path:
    return out_root / f"{season}-w{week}" / snapshot_id / run_id


def encode_artifact(payload: Any) -> str:
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def write_blocked(artifact_dir: Path, reasons: list[BlockedReason]) -> Path:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# BLOCKED", ""]
    for reason in reasons:
        source = f" source={reason.source}" if reason.source else ""
        lines.append(f"- {reason.code}{source}: {reason.message}")
    lines.append("")
    path = artifact_dir / "BLOCKED.md"
    path.write_text("\n".join(lines))
    return path


def sorted_decisions(decisions: list[Recommendation]) -> list[Recommendation]:
    return sorted(
        decisions,
        key=lambda rec: (rec.kind, -rec.expected_delta, rec.decision_id),
    )


def write_decisions(artifact_dir: Path, decisions: list[Recommendation]) -> Path:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    payload = [decision.model_dump(mode="json") for decision in sorted_decisions(decisions)]
    path = artifact_dir / "decisions.json"
    path.write_text(encode_artifact(payload))
    return path


def write_manifest(artifact_dir: Path, payload: dict[str, Any]) -> Path:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    path = artifact_dir / "manifest.json"
    path.write_text(encode_artifact(payload))
    return path


def write_report(artifact_dir: Path, markdown: str) -> Path:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    path = artifact_dir / "report.md"
    path.write_text(markdown)
    return path


def make_manifest(
    *,
    command: str,
    run_id: str,
    root: Path,
    snapshot_id: str,
    season: int,
    week: int,
    policy: Policy,
    model_artifact_hash: str,
    model_path: str,
    seed: int,
    sims: int,
    trade_sims: int | None,
    as_of: datetime,
    decision_count: int,
) -> dict[str, Any]:
    return {
        "command": command,
        "run_id": run_id,
        "git_sha": git_sha(root),
        "package_version": package_version(),
        "snapshot_id": snapshot_id,
        "season": season,
        "week": week,
        "policy_hash": policy_hash(policy),
        "model_artifact_hash": model_artifact_hash,
        "model_path": model_path,
        "seed": seed,
        "sims": sims,
        "trade_sims": trade_sims,
        "as_of": as_of.astimezone(UTC).isoformat(),
        "created_at": datetime.now(UTC).isoformat(),
        "decision_count": decision_count,
    }
