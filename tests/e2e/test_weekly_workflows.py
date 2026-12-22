from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.e2e.helpers import AS_OF, ROOT, artifact_dir, import_snapshot, run_cli

pytestmark = pytest.mark.e2e


def test_weekly_complete_and_artifact_contract(workspace: Path) -> None:
    import_snapshot(workspace, "week7", "test-w7")
    out = workspace / "runs" / "weekly"
    code, _, stderr = run_cli(
        workspace,
        "weekly",
        "--snapshot-id",
        "test-w7",
        "--as-of",
        AS_OF,
        "--seed",
        "1",
        "--sims",
        "200",
        "--trade-sims",
        "200",
        "--out",
        str(out),
    )
    assert code == 0, stderr
    artifact = artifact_dir(out, 2026, 7, "test-w7", "weekly-test-w7-s1")
    assert (artifact / "manifest.json").exists()
    assert (artifact / "decisions.json").exists()
    assert (artifact / "report.md").exists()
    manifest = json.loads((artifact / "manifest.json").read_text())
    assert manifest["run_id"] == "weekly-test-w7-s1"
    assert manifest["snapshot_id"] == "test-w7"
    assert manifest["policy_hash"]
    assert manifest["model_artifact_hash"]
    decisions = json.loads((artifact / "decisions.json").read_text())
    assert decisions
    assert {decision["kind"] for decision in decisions} == {"lineup", "waiver", "trade"}
    ordered = sorted(
        decisions,
        key=lambda item: (item["kind"], -item["expected_delta"], item["decision_id"]),
    )
    assert decisions == ordered
    waiver_rows = [decision for decision in decisions if decision["kind"] == "waiver"]
    assert waiver_rows
    for decision in decisions:
        assert decision["status"] in ("RECOMMEND", "HOLD")
        if decision["status"] == "RECOMMEND":
            assert decision["ci95"][0] > 0.0
        evidence = decision["evidence"]
        if decision["kind"] == "lineup":
            assert "win_probability_best" in evidence
            assert "win_probability_as_set" in evidence
        if decision["kind"] == "waiver":
            assert evidence["candidates_considered"] >= evidence["legal_moves_considered"] >= 1
            assert evidence["legal_moves_considered"] >= evidence["simulated_moves"] >= 1
            assert evidence["blocked_candidates"] >= 0
    report = (artifact / "report.md").read_text()
    for heading in (
        "## Snapshot",
        "## Status",
        "## Lineup",
        "## Waivers",
        "## Trades",
        "## Evidence",
    ):
        assert heading in report


def test_golden_weekly_decisions(workspace: Path) -> None:
    import_snapshot(workspace, "week7", "test-w7")
    out = workspace / "runs" / "golden"
    code, _, stderr = run_cli(
        workspace,
        "weekly",
        "--snapshot-id",
        "test-w7",
        "--as-of",
        AS_OF,
        "--seed",
        "1",
        "--sims",
        "500",
        "--trade-sims",
        "500",
        "--out",
        str(out),
    )
    assert code == 0, stderr
    artifact = artifact_dir(out, 2026, 7, "test-w7", "weekly-test-w7-s1")
    actual = json.loads((artifact / "decisions.json").read_text())
    golden = json.loads(
        (ROOT / "tests" / "fixtures" / "golden" / "week7_weekly_decisions.json").read_text()
    )
    assert actual == golden


def test_lineup_waiver_trade_surfaces_share_context(workspace: Path) -> None:
    import_snapshot(workspace, "week7", "test-w7")
    out = workspace / "runs" / "ss"
    for command in (("lineup",), ("waiver",), ("trade", "scan")):
        code, _, stderr = run_cli(
            workspace,
            *command,
            "--snapshot-id",
            "test-w7",
            "--as-of",
            AS_OF,
            "--seed",
            "1",
            "--sims",
            "200",
            "--out",
            str(out),
        )
        assert code == 0, stderr
    paths = [
        artifact_dir(out, 2026, 7, "test-w7", f"{name}-test-w7-s1")
        for name in ("lineup", "waiver", "trade-scan")
    ]
    manifests = [json.loads((path / "manifest.json").read_text()) for path in paths]
    for manifest in manifests:
        assert manifest["snapshot_id"] == manifests[0]["snapshot_id"]
        assert manifest["model_artifact_hash"] == manifests[0]["model_artifact_hash"]
        assert manifest["policy_hash"] == manifests[0]["policy_hash"]
    means: dict[str, dict[str, str]] = {}
    for path, kind in zip(paths, ("lineup", "waiver", "trade"), strict=True):
        decisions = json.loads((path / "decisions.json").read_text())
        mapping: dict[str, str] = {}
        for decision in decisions:
            for entry in decision["evidence"].get("projection_means", []):
                player_id, value = entry.split(":")
                mapping[player_id] = value
        means[kind] = mapping
    shared = set(means["lineup"]) & set(means["waiver"]) & set(means["trade"])
    assert shared
    for player_id in shared:
        assert len({means[kind][player_id] for kind in means}) == 1, player_id
    code, _, stderr = run_cli(
        workspace,
        "trade",
        "evaluate",
        "--snapshot-id",
        "test-w7",
        "--as-of",
        AS_OF,
        "--seed",
        "1",
        "--sims",
        "200",
        "--give",
        "11565",
        "--get",
        "421",
        "--out",
        str(out),
    )
    assert code == 0, stderr
    assert (
        artifact_dir(out, 2026, 7, "test-w7", "trade-evaluate-test-w7-s1") / "decisions.json"
    ).exists()
    scan_decisions = json.loads((paths[2] / "decisions.json").read_text())
    assert scan_decisions
    for decision in scan_decisions:
        evidence = decision["evidence"]
        assert "rival_delta_mean" in evidence
        assert "rival_ci95_low" in evidence
        assert "rival_ci95_high" in evidence
