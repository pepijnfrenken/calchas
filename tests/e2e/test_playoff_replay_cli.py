from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.e2e.helpers import ROOT, run_cli

pytestmark = pytest.mark.e2e

FIXTURES = ROOT / "tests" / "fixtures" / "playoff_replay"
CHOPPED = FIXTURES / "chopped.json"
POINTS = FIXTURES / "points.json"
CHOPPED_SHA = "8b186ae2ea8ca364a1a248f515df66f93dbe42bd2e5fca1415018b2a76911c33"
POINTS_SHA = "75503f6a52af9127b017362dad87ea8ddd4e34f6b15b53600892d7a19aceb844"

CHOPPED_EXPECTED = f"""# Chopped playoff replay

- format: chopped
- input_sha256: {CHOPPED_SHA}
- champion: alpha

## Rounds

### Round 1
- survivors: alpha, bravo, charlie, delta
- eliminated: echo
- waiver_additions: echo-qb, echo-rb1, echo-wr1, echo-rb2, echo-wr2, echo-te

### Round 2
- survivors: alpha, bravo, charlie
- eliminated: delta
- waiver_additions: delta-qb, delta-rb1, delta-wr1, delta-rb2, delta-wr2, delta-te

### Round 3
- survivors: alpha, bravo
- eliminated: charlie
- waiver_additions: charlie-qb, charlie-rb1, charlie-wr1, charlie-rb2, charlie-wr2, charlie-te

### Round 4
- survivors: alpha
- eliminated: bravo
- waiver_additions: bravo-qb, bravo-rb1, bravo-wr1, bravo-rb2, bravo-wr2, bravo-te
"""

POINTS_EXPECTED = f"""# Playoff Points replay

- format: points
- input_sha256: {POINTS_SHA}

## Leaderboard

| Rank | Team | Cumulative points |
| --- | --- | --- |
| 1 | team-c | 330 |
| 2 | team-a | 310 |
| 3 | team-b | 300 |

## Leaders

- team-c
"""


def _run_replay(root: Path, input_path: Path, out_path: Path) -> tuple[int, str, str]:
    return run_cli(root, "playoff-replay", "--input", str(input_path), "--out", str(out_path))


def test_chopped_cli_replay_exact_output_and_champion(tmp_path: Path) -> None:
    out = tmp_path / "chopped.md"
    code, stdout, stderr = _run_replay(tmp_path, CHOPPED, out)
    assert code == 0, stderr
    assert out.read_text() == CHOPPED_EXPECTED
    assert stdout == CHOPPED_EXPECTED


def test_points_cli_replay_exact_leaderboard_and_leaders(tmp_path: Path) -> None:
    out = tmp_path / "points.md"
    code, stdout, stderr = _run_replay(tmp_path, POINTS, out)
    assert code == 0, stderr
    assert out.read_text() == POINTS_EXPECTED
    assert stdout == POINTS_EXPECTED


def test_replay_output_and_hash_is_deterministic(tmp_path: Path) -> None:
    first_out = tmp_path / "one.md"
    second_out = tmp_path / "two.md"
    code_a, stdout_a, _ = _run_replay(tmp_path, POINTS, first_out)
    code_b, stdout_b, _ = _run_replay(tmp_path, POINTS, second_out)
    assert code_a == code_b == 0
    assert stdout_a == stdout_b
    assert first_out.read_text() == second_out.read_text()
    assert f"input_sha256: {POINTS_SHA}" in first_out.read_text()


def test_champion_and_leader_lines_are_exact(tmp_path: Path) -> None:
    chopped_out = tmp_path / "c.md"
    points_out = tmp_path / "p.md"
    code_c, _, _ = _run_replay(tmp_path, CHOPPED, chopped_out)
    code_p, _, _ = _run_replay(tmp_path, POINTS, points_out)
    assert code_c == code_p == 0
    assert "- champion: alpha" in chopped_out.read_text()
    assert "| 1 | team-c | 330 |" in points_out.read_text()
    assert "- team-c" in points_out.read_text()


def test_extra_actual_points_field_rejected(tmp_path: Path) -> None:
    payload = json.loads(POINTS.read_text())
    payload["actual_points"] = {"team-a": {"r0": 99.0}}
    bad = tmp_path / "with_actuals.json"
    bad.write_text(json.dumps(payload))
    code, _, stderr = _run_replay(tmp_path, bad, tmp_path / "out.md")
    assert code == 2
    assert "actual_points" in stderr


def test_malformed_json_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "broken.json"
    bad.write_text("{ this is not json")
    code, _, stderr = _run_replay(tmp_path, bad, tmp_path / "out.md")
    assert code == 2
    assert stderr


def test_missing_input_file_rejected(tmp_path: Path) -> None:
    code, _, stderr = _run_replay(tmp_path, tmp_path / "nope.json", tmp_path / "out.md")
    assert code == 2
    assert stderr


def test_chopped_ambiguity_exits_2(tmp_path: Path) -> None:
    payload = json.loads(CHOPPED.read_text())
    for rnd in payload["rounds"]:
        for proj in rnd["projections"].values():
            proj["mean"] = 20.0
    bad = tmp_path / "tied.json"
    bad.write_text(json.dumps(payload))
    code, _, stderr = _run_replay(tmp_path, bad, tmp_path / "out.md")
    assert code == 2
    assert "boundary tie" in stderr


def test_points_tied_leaders_all_reported(tmp_path: Path) -> None:
    payload = json.loads(POINTS.read_text())
    for rnd in payload["rounds"]:
        for proj in rnd["projections"].values():
            proj["mean"] = 15.0
    tied = tmp_path / "tied_points.json"
    tied.write_text(json.dumps(payload))
    out = tmp_path / "tied_points.md"
    code, _, stderr = _run_replay(tmp_path, tied, out)
    assert code == 0, stderr
    text = out.read_text()
    assert "- team-a" in text
    assert "- team-b" in text
    assert "- team-c" in text


def test_readme_command_works_as_documented(tmp_path: Path) -> None:
    readme = (ROOT / "README.md").read_text()
    assert "ffkb playoff-replay --input" in readme
    assert "--out" in readme
    out = tmp_path / "readme.md"
    code, _, stderr = run_cli(tmp_path, "playoff-replay", "--input", str(POINTS), "--out", str(out))
    assert code == 0, stderr
    assert out.exists()


def test_playoff_format_mismatch_rejected(tmp_path: Path) -> None:
    payload = json.loads(CHOPPED.read_text())
    payload["rules"]["playoff_format"] = "standard"
    bad = tmp_path / "standard_rules_chopped.json"
    bad.write_text(json.dumps(payload))
    code, _, stderr = _run_replay(tmp_path, bad, tmp_path / "out.md")
    assert code == 2
    assert "rules.playoff_format" in stderr


def test_output_file_creates_nested_directories(tmp_path: Path) -> None:
    out = tmp_path / "nested" / "deep" / "dir" / "chopped.md"
    code, _, stderr = _run_replay(tmp_path, CHOPPED, out)
    assert code == 0, stderr
    assert out.read_text() == CHOPPED_EXPECTED
