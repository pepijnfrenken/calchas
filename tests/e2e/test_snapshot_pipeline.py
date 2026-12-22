from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.helpers import AS_OF, import_snapshot, run_cli
from tests.unit.ingest.fixture_builder import write_raw_snapshot

pytestmark = pytest.mark.e2e

BUILDER_CASES: list[tuple[str, dict[str, Any], str, str]] = [
    ("stale-week", {"state_week": 6, "meta_week": 7}, AS_OF, "stale_week"),
    (
        "stale-projections",
        {"projections_fetched_at": "2026-10-24T12:00:00Z"},
        AS_OF,
        "stale_projections",
    ),
    ("missing-schedule", {"include_schedule": False}, AS_OF, "missing_source:schedule"),
    (
        "single-source",
        {"include_second_projection": False},
        AS_OF,
        "insufficient_projection_sources",
    ),
    ("started", {}, "2026-10-25T19:00:00Z", "started_game"),
    (
        "unknown-status",
        {"player_status_override": {"p1": "Mystery"}},
        AS_OF,
        "unknown_player_status",
    ),
]


def test_snapshot_import_and_validate_exit_codes(workspace: Path) -> None:
    import_snapshot(workspace, "week7", "test-w7")
    code, stdout, stderr = run_cli(
        workspace,
        "snapshot",
        "validate",
        "--id",
        "test-w7",
        "--as-of",
        AS_OF,
    )
    assert code == 0, stderr
    assert "VALID" in stdout
    import_snapshot(workspace, "stale", "test-stale")
    code, _, stderr = run_cli(
        workspace,
        "snapshot",
        "validate",
        "--id",
        "test-stale",
        "--as-of",
        "2026-11-05T17:00:00Z",
    )
    assert code == 2
    assert "stale_week" in stderr


@pytest.mark.parametrize(("raw_name", "kwargs", "as_of", "expected"), BUILDER_CASES)
def test_builder_generated_snapshot_validate_exit_codes(
    workspace: Path,
    raw_name: str,
    kwargs: dict[str, Any],
    as_of: str,
    expected: str,
) -> None:
    raw = write_raw_snapshot(workspace / "raw-src" / raw_name, **kwargs)
    code, _, stderr = run_cli(
        workspace,
        "snapshot",
        "import",
        "--from",
        str(raw),
        "--id",
        raw_name,
    )
    assert code == 0, stderr
    code, _, stderr = run_cli(
        workspace,
        "snapshot",
        "validate",
        "--id",
        raw_name,
        "--as-of",
        as_of,
    )
    assert code == 2
    assert expected in stderr


def test_import_invalid_inputs_exit_codes(workspace: Path) -> None:
    empty_root = workspace / "empty-root"
    empty_root.mkdir()
    code, _, stderr = run_cli(empty_root, "snapshot", "validate", "--id", "x")
    assert code == 3
    assert "invalid configuration" in stderr
    code, _, _ = run_cli(
        workspace,
        "snapshot",
        "import",
        "--from",
        str(workspace / "nope"),
        "--id",
        "x",
    )
    assert code == 1
    raw = write_raw_snapshot(workspace / "data" / "raw" / "same-id")
    code, _, stderr = run_cli(
        workspace,
        "snapshot",
        "import",
        "--from",
        str(raw),
        "--id",
        "same-id",
    )
    assert code == 0, stderr
    derived = json.loads((workspace / "data" / "derived" / "same-id.json").read_text())
    assert derived["manifest"]["complete"] is True


def test_raw_bookmaker_files_import(workspace: Path) -> None:
    raw = write_raw_snapshot(workspace / "raw-books")
    (raw / "bookmakers_espn.json").write_text(
        json.dumps(
            {
                "status": "ok",
                "lines": [
                    {
                        "source": "espn",
                        "bookmaker": "DraftKings",
                        "week": 7,
                        "home": "SEA",
                        "away": "DEN",
                        "spread_home": -3.0,
                        "spread_away": 3.0,
                        "total": 45.5,
                    }
                ],
            }
        )
    )
    (raw / "bookmakers_odds_api.json").write_text(
        json.dumps(
            {
                "status": "error",
                "reason": "missing_credential:ODDS_API_KEY",
                "lines": [],
            }
        )
    )
    code, _, stderr = run_cli(
        workspace,
        "snapshot",
        "import",
        "--from",
        str(raw),
        "--id",
        "books-1",
    )
    assert code == 0, stderr
    derived = json.loads((workspace / "data" / "derived" / "books-1.json").read_text())
    lines = derived["bookmaker_lines"]
    assert len(lines) == 1
    assert lines[0]["bookmaker"] == "DraftKings"
    assert lines[0]["home"] == "SEA"
    manifest = derived["manifest"]
    assert manifest["source_files"]["bookmakers_espn"]["status"] == "ok"
    odds_record = manifest["source_files"]["bookmakers_odds_api"]
    assert odds_record["status"] == "error"
    assert odds_record["reason"] == "missing_credential:ODDS_API_KEY"
    code, _, stderr = run_cli(
        workspace,
        "snapshot",
        "validate",
        "--id",
        "books-1",
        "--as-of",
        AS_OF,
    )
    assert code == 0, stderr
