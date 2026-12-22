from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.e2e.helpers import AS_OF, ROOT, artifact_dir, run_cli

pytestmark = pytest.mark.e2e

BLOCKED_CASES = [
    ("test-stale", "2026-11-05T17:00:00Z", ("stale_week", "stale_projections", "source=")),
    ("test-missing", AS_OF, ("insufficient_projection_sources",)),
    ("test-unknown", AS_OF, ("unknown_player_status",)),
    ("test-started", "2026-10-25T19:00:00Z", ("started_game",)),
]


def _run_weekly(root: Path, snapshot_id: str, out: Path, sims: int, as_of: str = AS_OF) -> int:
    code, _, _ = run_cli(
        root,
        "weekly",
        "--snapshot-id",
        snapshot_id,
        "--as-of",
        as_of,
        "--seed",
        "1",
        "--sims",
        str(sims),
        "--trade-sims",
        str(sims),
        "--out",
        str(out),
    )
    return code


def test_g1_freshness_and_integrity(e2e_workspace: Path) -> None:
    out = e2e_workspace / "runs" / "g1"
    code, _, stderr = run_cli(
        e2e_workspace,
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
    assert (artifact / "manifest.json").exists()
    decisions = json.loads((artifact / "decisions.json").read_text())
    assert decisions
    assert {decision["kind"] for decision in decisions} == {"lineup", "waiver", "trade"}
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
    assert not (artifact / "BLOCKED.md").exists()
    for snapshot_id, as_of, expected in BLOCKED_CASES:
        blocked_out = e2e_workspace / "runs" / f"g1-blocked-{snapshot_id}"
        code, _, _ = run_cli(
            e2e_workspace,
            "weekly",
            "--snapshot-id",
            snapshot_id,
            "--as-of",
            as_of,
            "--seed",
            "1",
            "--sims",
            "100",
            "--trade-sims",
            "100",
            "--out",
            str(blocked_out),
        )
        assert code == 2
        blocked_artifact = artifact_dir(
            blocked_out, 2026, 7, snapshot_id, f"weekly-{snapshot_id}-s1"
        )
        assert (blocked_artifact / "BLOCKED.md").exists()
        assert not (blocked_artifact / "report.md").exists()
        assert not (blocked_artifact / "decisions.json").exists()
        text = (blocked_artifact / "BLOCKED.md").read_text()
        for expected_text in expected:
            assert expected_text in text
    bye_out = e2e_workspace / "runs" / "g1-bye"
    code, _, stderr = run_cli(
        e2e_workspace,
        "weekly",
        "--snapshot-id",
        "test-bye-injury",
        "--as-of",
        AS_OF,
        "--seed",
        "1",
        "--sims",
        "50",
        "--trade-sims",
        "50",
        "--out",
        str(bye_out),
    )
    assert code == 0, stderr
    bye_artifact = artifact_dir(bye_out, 2026, 7, "test-bye-injury", "weekly-test-bye-injury-s1")
    assert json.loads((bye_artifact / "decisions.json").read_text())


@pytest.mark.slow
def test_g2_determinism_and_stability(e2e_workspace: Path) -> None:
    out = e2e_workspace / "runs" / "g2"
    code, _, stderr = run_cli(
        e2e_workspace,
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
    first = (artifact / "decisions.json").read_bytes()
    code, _, stderr = run_cli(
        e2e_workspace,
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
    second = (artifact / "decisions.json").read_bytes()
    assert first == second
    env = dict(os.environ)
    pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        f"{ROOT / 'src'}{os.pathsep}{pythonpath}" if pythonpath else str(ROOT / "src")
    )
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "check_verdict_stability.py"),
            "--root",
            str(e2e_workspace),
            "--snapshot-id",
            "test-w7",
            "--sims",
            "10000",
            "--trade-sims",
            "5000",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS seeds=[1, 2, 3]" in result.stdout


def test_g3_g4_backtest_gates(e2e_workspace: Path) -> None:
    report_path = e2e_workspace / "reports" / "backtest.md"
    code, stdout, stderr = run_cli(
        e2e_workspace,
        "backtest",
        "--dataset",
        str(ROOT / "tests" / "fixtures" / "backtest"),
        "--out",
        str(report_path),
    )
    assert code == 0, stdout + stderr
    text = report_path.read_text()
    for gate in (
        "G3_coverage",
        "G3_crps",
        "G3_brier",
        "G3_ece",
        "G4_regret_policy_vs_written",
        "G4_regret_policy_vs_sleeper",
        "G4_per_week_regret",
    ):
        assert f"PASS {gate}" in text
    assert "FAIL" not in text
    out = e2e_workspace / "runs" / "g4"
    code, _, stderr = run_cli(
        e2e_workspace,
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
    decisions = json.loads((artifact / "decisions.json").read_text())
    for decision in decisions:
        if decision["status"] == "RECOMMEND":
            assert decision["ci95"][0] > 0.0, decision["decision_id"]
        if decision["kind"] == "trade" and decision["action"] == "OFFER":
            assert decision["evidence"]["rival_delta_mean"] >= 0.0
        if (
            decision["kind"] == "waiver"
            and decision["action"].startswith("ADD")
            and decision["status"] == "RECOMMEND"
        ):
            assert decision["ci95"][0] > 0.0
            assert decision["evidence"]["delta_playoff_probability"] >= 0.0


def test_g5_single_source_of_truth(e2e_workspace: Path) -> None:
    out = e2e_workspace / "runs" / "ss"
    for command in (("lineup",), ("waiver",), ("trade", "scan")):
        code, _, stderr = run_cli(
            e2e_workspace,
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
    pattern = re.compile(
        r"CURRENT_WEEK|week[0-9]+-2026|/home/|/tmp/|pts_ppr|RHO\s*=\s*0\.25|ACCEPT_THRESHOLD"
    )
    matches: list[str] = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        for line_number, line in enumerate(path.read_text().splitlines(), start=1):
            if pattern.search(line):
                matches.append(f"{path}:{line_number}:{line}")
    assert not matches, matches
    ls_files = subprocess.run(
        ["git", "ls-files"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    forbidden = [
        path
        for path in ls_files.stdout.splitlines()
        if path.endswith(".pyc")
        or "/__pycache__/" in f"/{path}"
        or (Path(path).name.startswith(".env") and Path(path).name != ".env.example")
    ]
    assert not forbidden, forbidden


@pytest.mark.slow
def test_g6_runtime_and_full_sims(e2e_workspace: Path) -> None:
    out = e2e_workspace / "runs" / "g6"
    started = time.monotonic()
    code, _, stderr = run_cli(
        e2e_workspace,
        "weekly",
        "--snapshot-id",
        "test-w7",
        "--as-of",
        AS_OF,
        "--seed",
        "1",
        "--sims",
        "10000",
        "--trade-sims",
        "10000",
        "--out",
        str(out),
    )
    elapsed = time.monotonic() - started
    assert code == 0, stderr
    assert elapsed < 120.0
    artifact = artifact_dir(out, 2026, 7, "test-w7", "weekly-test-w7-s1")
    assert (artifact / "manifest.json").exists()
    assert (artifact / "decisions.json").exists()
    assert (artifact / "report.md").exists()
    manifest = json.loads((artifact / "manifest.json").read_text())
    assert manifest["sims"] == 10000
    assert json.loads((artifact / "decisions.json").read_text())
