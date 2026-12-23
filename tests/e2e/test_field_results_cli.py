from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests.e2e.helpers import ROOT, run_cli

pytestmark = pytest.mark.e2e

FIXTURE = ROOT / "tests" / "fixtures" / "field_results" / "constructed.json"


def _sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _expected(payload: bytes) -> str:
    sha = _sha(payload)
    return f"""# Playoff field results

- input_sha256: {sha}
- champion: AFC1

## Rounds

### Round wild_card
- eligible: AFC2, AFC3, AFC4, AFC5, AFC6, AFC7, NFC2, NFC3, NFC4, NFC5, NFC6, NFC7
- winners: AFC2, AFC3, AFC4, NFC7, NFC6, NFC4
- losers: AFC7, AFC6, AFC5, NFC2, NFC3, NFC5

### Round divisional
- eligible: AFC1, AFC2, AFC3, AFC4, NFC1, NFC4, NFC6, NFC7
- winners: AFC1, AFC3, NFC7, NFC6
- losers: AFC4, AFC2, NFC1, NFC4

### Round conference
- eligible: AFC1, AFC3, NFC6, NFC7
- winners: AFC1, NFC7
- losers: AFC3, NFC6

### Round big_game
- eligible: AFC1, NFC7
- winners: AFC1
- losers: NFC7
"""


def _run_field(root: Path, input_path: Path, out_path: Path) -> tuple[int, str, str]:
    return run_cli(root, "field-replay", "--input", str(input_path), "--out", str(out_path))


def _copy_fixture(dest: Path, mutate=None) -> bytes:
    payload = FIXTURE.read_bytes()
    data = json.loads(payload)
    if mutate is not None:
        mutate(data)
    payload = json.dumps(data, indent=1).encode()
    dest.write_bytes(payload)
    return payload


def test_field_replay_exact_output_and_champion(tmp_path: Path) -> None:
    out = tmp_path / "field.md"
    code, stdout, stderr = _run_field(tmp_path, FIXTURE, out)
    assert code == 0, stderr
    payload = FIXTURE.read_bytes()
    assert stdout == _expected(payload)
    assert out.read_text() == _expected(payload)
    assert "- champion: AFC1" in out.read_text()


def test_field_replay_output_is_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "one.md"
    second = tmp_path / "two.md"
    code_one, _, stderr = _run_field(tmp_path, FIXTURE, first)
    code_two, _, stderr_two = _run_field(tmp_path, FIXTURE, second)
    assert code_one == 0, stderr
    assert code_two == 0, stderr_two
    assert first.read_bytes() == second.read_bytes()
    assert f"input_sha256: {_sha(FIXTURE.read_bytes())}" in first.read_text()


def test_field_replay_creates_nested_output_directories(tmp_path: Path) -> None:
    out = tmp_path / "nested" / "deep" / "dir" / "field.md"
    code, _, stderr = _run_field(tmp_path, FIXTURE, out)
    assert code == 0, stderr
    assert out.read_text() == _expected(FIXTURE.read_bytes())


def test_cross_conference_wild_card_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "cross.json"

    def mutate(data: dict) -> None:
        data["rounds"][0]["games"][0] = {
            "away": "AFC2",
            "home": "NFC7",
            "winner": "AFC2",
        }

    _copy_fixture(bad, mutate)
    code, _, stderr = _run_field(tmp_path, bad, tmp_path / "out.md")
    assert code == 2
    assert "same conference" in stderr


def test_same_conference_big_game_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "same-conf.json"

    def mutate(data: dict) -> None:
        data["rounds"][3]["games"] = [{"away": "AFC1", "home": "AFC3", "winner": "AFC1"}]

    _copy_fixture(bad, mutate)
    code, _, stderr = _run_field(tmp_path, bad, tmp_path / "out.md")
    assert code == 2
    assert "round big_game" in stderr


def test_ineligible_team_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "ineligible.json"

    def mutate(data: dict) -> None:
        data["rounds"][0]["games"][0] = {
            "away": "AFC2",
            "home": "NFC1",
            "winner": "AFC2",
        }

    _copy_fixture(bad, mutate)
    code, _, stderr = _run_field(tmp_path, bad, tmp_path / "out.md")
    assert code == 2
    assert "ineligible" in stderr


def test_malformed_json_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "broken.json"
    bad.write_text("{not json")
    code, _, stderr = _run_field(tmp_path, bad, tmp_path / "out.md")
    assert code == 2
    assert "malformed" in stderr.lower()


def test_missing_input_file_rejected(tmp_path: Path) -> None:
    code, _, stderr = _run_field(tmp_path, tmp_path / "nope.json", tmp_path / "out.md")
    assert code == 2
    assert "not found" in stderr


def test_extra_actual_points_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "extra.json"

    def mutate(data: dict) -> None:
        data["rounds"][0]["games"][0]["actual_points"] = 31

    _copy_fixture(bad, mutate)
    code, _, stderr = _run_field(tmp_path, bad, tmp_path / "out.md")
    assert code == 2
    assert "actual_points" in stderr


def test_unwritable_output_rejected(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    code, _, stderr = _run_field(tmp_path, FIXTURE, blocker / "nested" / "field.md")
    assert code == 2
    assert stderr


def test_readme_command_works_as_documented(tmp_path: Path) -> None:
    readme = (ROOT / "README.md").read_text()
    assert "ffkb field-replay --input" in readme
    assert "--out" in readme
    out = tmp_path / "readme.md"
    code, _, stderr = _run_field(tmp_path, FIXTURE, out)
    assert code == 0, stderr
    assert out.exists()
