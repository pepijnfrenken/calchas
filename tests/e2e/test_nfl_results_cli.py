from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tests.e2e.helpers import ROOT, run_cli

pytestmark = pytest.mark.e2e

FIXTURE = ROOT / "tests" / "fixtures" / "nfl_results"


def _command(root: Path, out: Path) -> tuple[int, str, str]:
    return run_cli(
        root,
        "nfl-field-replay",
        "--schedule",
        str(FIXTURE / "schedule.csv"),
        "--teams",
        str(FIXTURE / "teams.csv"),
        "--standings",
        str(FIXTURE / "standings.csv"),
        "--season",
        "2025",
        "--out",
        str(out),
    )


def test_real_fixture_replays_seattle_championship(tmp_path: Path) -> None:
    out = tmp_path / "nested" / "field.md"
    code, stdout, stderr = _command(tmp_path, out)
    assert code == 0, stderr
    assert "- champion: SEA" in stdout
    assert "- champion: SEA" in out.read_text()
    assert (
        "schedule_sha256: " + hashlib.sha256((FIXTURE / "schedule.csv").read_bytes()).hexdigest()
        in stdout
    )


def test_output_is_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "one.md"
    second = tmp_path / "two.md"
    assert _command(tmp_path, first)[0] == 0
    assert _command(tmp_path, second)[0] == 0
    assert first.read_text() == second.read_text()


def test_nonpositive_season_exits_two_without_traceback(tmp_path: Path) -> None:
    code, _, stderr = run_cli(
        tmp_path,
        "nfl-field-replay",
        "--schedule",
        str(FIXTURE / "schedule.csv"),
        "--teams",
        str(FIXTURE / "teams.csv"),
        "--standings",
        str(FIXTURE / "standings.csv"),
        "--season",
        "-1",
        "--out",
        str(tmp_path / "out.md"),
    )
    assert code == 2
    assert "Traceback" not in stderr
    assert "season must be a positive integer" in stderr


def test_missing_input_exits_two_without_traceback(tmp_path: Path) -> None:
    code, _, stderr = run_cli(
        tmp_path,
        "nfl-field-replay",
        "--schedule",
        str(tmp_path / "missing.csv"),
        "--teams",
        str(FIXTURE / "teams.csv"),
        "--standings",
        str(FIXTURE / "standings.csv"),
        "--season",
        "2025",
        "--out",
        str(tmp_path / "out.md"),
    )
    assert code == 2
    assert "Traceback" not in stderr
    assert "schedule input file error" in stderr


def test_pending_result_exits_zero_and_reports_reason(tmp_path: Path) -> None:
    schedule = (FIXTURE / "schedule.csv").read_text()
    rows = schedule.splitlines()
    columns = rows[0].split(",")
    score = columns.index("home_score")
    fields = rows[1].split(",")
    fields[score] = ""
    rows[1] = ",".join(fields)
    pending = tmp_path / "schedule.csv"
    pending.write_text("\n".join(rows) + "\n")
    out = tmp_path / "pending.md"
    code, stdout, stderr = run_cli(
        tmp_path,
        "nfl-field-replay",
        "--schedule",
        str(pending),
        "--teams",
        str(FIXTURE / "teams.csv"),
        "--standings",
        str(FIXTURE / "standings.csv"),
        "--season",
        "2025",
        "--out",
        str(out),
    )
    assert code == 0, stderr
    assert "pending" in stdout.lower()
    assert "2025_19_LA_CAR" in stdout
