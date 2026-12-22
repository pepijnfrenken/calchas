from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.helpers import (
    AS_OF,
    ROOT,
    import_snapshot,
    read_jsonl,
    run_cli,
    write_actuals_snapshot,
)

pytestmark = pytest.mark.e2e


def test_ledger_settle_scorecard_flow(workspace: Path) -> None:
    import_snapshot(workspace, "week7", "test-w7")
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
        str(workspace / "runs"),
    )
    assert code == 0, stderr
    code, _, stderr = run_cli(
        workspace,
        "ledger",
        "sync",
        "--run-id",
        "weekly-test-w7-s1",
    )
    assert code == 0, stderr
    ledger_path = workspace / "ledger" / "decisions.jsonl"
    assert ledger_path.exists()
    rows = read_jsonl(ledger_path)
    assert rows
    required = {
        "decision_id",
        "season",
        "week",
        "kind",
        "action",
        "chosen_player_ids",
        "alternative_player_ids",
        "expected_delta",
        "ci95_low",
        "ci95_high",
        "snapshot_id",
        "run_id",
        "rule_id",
        "locked_at",
        "outcome_chosen",
        "outcome_alt",
        "optimal_points",
        "regret_points",
        "settled_at",
    }
    assert required.issubset(rows[0])
    assert rows[0]["outcome_chosen"] is None
    after_first_sync = ledger_path.read_bytes()
    code, _, stderr = run_cli(
        workspace,
        "ledger",
        "sync",
        "--run-id",
        "weekly-test-w7-s1",
    )
    assert code == 0, stderr
    rows_after = read_jsonl(ledger_path)
    assert len(rows_after) == len(rows)
    assert ledger_path.read_bytes() == after_first_sync
    before_bytes = ledger_path.read_bytes()
    actuals_dir = workspace / "next-raw"
    write_actuals_snapshot(ROOT / "tests" / "fixtures" / "snapshots" / "week7", actuals_dir)
    code, _, stderr = run_cli(
        workspace,
        "snapshot",
        "import",
        "--from",
        str(actuals_dir),
        "--id",
        "test-next",
    )
    assert code == 0, stderr
    code, _, stderr = run_cli(
        workspace,
        "settle",
        "--season",
        "2026",
        "--week",
        "7",
        "--snapshot-id",
        "test-next",
    )
    assert code == 0, stderr
    assert ledger_path.read_bytes() == before_bytes
    outcomes_path = workspace / "ledger" / "outcomes.jsonl"
    outcomes = read_jsonl(outcomes_path)
    assert len(outcomes) == len(rows)
    assert {row["event"] for row in outcomes} == {"outcome"}
    assert all(row["settled_at"] for row in outcomes)
    trade_rows = [row for row in rows if row["kind"] == "trade"]
    if trade_rows:
        import json

        decisions_json = json.loads(
            (
                workspace / "runs" / "2026-w7" / "test-w7" / "weekly-test-w7-s1" / "decisions.json"
            ).read_text()
        )
        decision_map = {item["decision_id"]: item for item in decisions_json}
        trade_row = trade_rows[0]
        trade_decision = decision_map[trade_row["decision_id"]]
        assert trade_row["chosen_player_ids"] == trade_decision["partner_player_ids"]
        assert trade_row["alternative_player_ids"] == trade_decision["player_ids"]
        trade_outcome = next(
            row for row in outcomes if row["decision_id"] == trade_row["decision_id"]
        )
        assert trade_outcome["realized_delta"] == pytest.approx(
            trade_outcome["outcome_chosen"] - trade_outcome["outcome_alt"]
        )
    assert ledger_path.read_bytes() == before_bytes
    code, _, stderr = run_cli(
        workspace,
        "settle",
        "--season",
        "2026",
        "--week",
        "7",
        "--snapshot-id",
        "test-next",
    )
    assert code == 0, stderr
    outcomes_again = read_jsonl(outcomes_path)
    assert len(outcomes_again) == len(outcomes)
    out = workspace / "reports" / "scorecard-2026.md"
    code, _, stderr = run_cli(
        workspace,
        "scorecard",
        "--season",
        "2026",
        "--ledger",
        "ledger/",
        "--out",
        str(out),
    )
    assert code == 0, stderr
    text = out.read_text()
    assert f"settled_decisions: {len(outcomes)}" in text
    assert "lineup_regret_total" in text
    assert "NO_SETTLED_DECISIONS" not in text
    assert "rule_exceptions" in text


def test_scorecard_without_settled_decisions(workspace: Path) -> None:
    out = workspace / "reports" / "scorecard-empty.md"
    code, _, stderr = run_cli(
        workspace,
        "scorecard",
        "--season",
        "2026",
        "--ledger",
        "ledger/",
        "--out",
        str(out),
    )
    assert code == 0, stderr
    text = out.read_text()
    assert text.strip() == "NO_SETTLED_DECISIONS"
