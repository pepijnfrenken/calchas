from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from ffkb import cli
from ffkb.ingest.providers.results import SOURCE_URLS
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


def test_fetch_mode_writes_cached_provenance_and_reuses_original_retrieval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeHttp:
        calls = 0
        closed = 0

        def __init__(self) -> None:
            self.client = self

        def get_json(self, url: str, **kwargs: object) -> dict[str, str]:
            self.calls += 1
            return {"last_updated": "2026-12-01T00:00:00Z"}

        def get_text(self, url: str, **kwargs: object) -> str:
            self.calls += 1
            name = next(
                name for name, source in SOURCE_URLS.items() if source == url and name != "stamp"
            )
            return (FIXTURE / f"{name}.csv").read_text()

        def close(self) -> None:
            self.closed += 1

    fake = FakeHttp()
    monkeypatch.setattr(cli, "HttpxClient", lambda: fake)
    cache = tmp_path / "cache"
    out = tmp_path / "live.md"
    args = [
        "nfl-field-replay",
        "--fetch",
        "--cache-dir",
        str(cache),
        "--season",
        "2025",
        "--out",
        str(out),
    ]
    first = run_cli(tmp_path, *args)
    assert first[0] == 0, first[2]
    first_text = out.read_text()
    assert fake.calls == 4
    assert fake.closed == 1
    assert "## Provenance" in first_text
    assert all(url in first_text for url in SOURCE_URLS.values())
    assert "source_last_updated: 2026-12-01T00:00:00Z" in first_text
    assert "retrieved_at: " in first_text
    assert "schema_version: 1" in first_text
    for name in ("schedule", "teams", "standings"):
        raw_hash = hashlib.sha256((FIXTURE / f"{name}.csv").read_bytes()).hexdigest()
        assert f"{name}_raw_sha256: {raw_hash}" in first_text
        assert f"{name}_sha256: {raw_hash}" in first_text
    second = run_cli(tmp_path, *args)
    assert second[0] == 0, second[2]
    assert fake.calls == 4
    assert fake.closed == 2
    assert out.read_text() == first_text


def test_invalid_fetched_bundle_preserves_previous_cache_and_exits_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeHttp:
        invalid = False

        def __init__(self) -> None:
            self.client = self

        def get_json(self, url: str, **kwargs: object) -> dict[str, str]:
            return {"last_updated": "test-stamp"}

        def get_text(self, url: str, **kwargs: object) -> str:
            name = next(
                name for name, source in SOURCE_URLS.items() if source == url and name != "stamp"
            )
            if self.invalid and name == "schedule":
                return "invalid schedule"
            return (FIXTURE / f"{name}.csv").read_text()

        def close(self) -> None:
            pass

    fake = FakeHttp()
    monkeypatch.setattr(cli, "HttpxClient", lambda: fake)
    cache = tmp_path / "cache"
    out = tmp_path / "out.md"
    args = ["nfl-field-replay", "--fetch", "--cache-dir", str(cache), "--season", "2025"]
    assert run_cli(tmp_path, *args, "--out", str(out))[0] == 0
    season_dir = cache / "nfl_results" / "2025"
    before = {path.name: path.read_bytes() for path in season_dir.iterdir()}
    fake.invalid = True
    result = run_cli(tmp_path, *args, "--max-age-seconds", "0", "--out", str(tmp_path / "bad.md"))
    assert result[0] == 2
    assert "Traceback" not in result[2]
    assert {path.name: path.read_bytes() for path in season_dir.iterdir()} == before
    assert not list(season_dir.parent.glob(".nfl-results-*"))


def test_output_failure_keeps_new_valid_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeHttp:
        def __init__(self) -> None:
            self.client = self

        def get_json(self, url: str, **kwargs: object) -> dict[str, str]:
            return {"last_updated": "test-stamp"}

        def get_text(self, url: str, **kwargs: object) -> str:
            name = next(
                name for name, source in SOURCE_URLS.items() if source == url and name != "stamp"
            )
            return (FIXTURE / f"{name}.csv").read_text()

        def close(self) -> None:
            pass

    monkeypatch.setattr(cli, "HttpxClient", FakeHttp)
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    result = run_cli(
        tmp_path,
        "nfl-field-replay",
        "--fetch",
        "--cache-dir",
        str(tmp_path / "cache"),
        "--season",
        "2025",
        "--out",
        str(blocker / "report.md"),
    )
    assert result[0] == 2
    assert "output file error" in result[2]
    assert (tmp_path / "cache/nfl_results/2025/manifest.json").exists()


def test_fetch_requires_cache_dir_and_rejects_file_inputs(tmp_path: Path) -> None:
    base = ["nfl-field-replay", "--fetch", "--season", "2025", "--out", str(tmp_path / "out.md")]
    missing = run_cli(tmp_path, *base)
    assert missing[0] == 2
    assert "cache-dir" in missing[2]
    ambiguous = run_cli(
        tmp_path, *base, "--cache-dir", str(tmp_path / "cache"), "--schedule", "schedule.csv"
    )
    assert ambiguous[0] == 2
    assert "cannot be combined" in ambiguous[2]


def test_zero_max_age_refreshes_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeHttp:
        calls = 0

        def __init__(self) -> None:
            self.client = self

        def get_json(self, url: str, **kwargs: object) -> dict[str, str]:
            self.calls += 1
            return {"last_updated": f"retrieval-{self.calls}"}

        def get_text(self, url: str, **kwargs: object) -> str:
            self.calls += 1
            name = next(
                name for name, source in SOURCE_URLS.items() if source == url and name != "stamp"
            )
            return (FIXTURE / f"{name}.csv").read_text()

        def close(self) -> None:
            pass

    fake = FakeHttp()
    monkeypatch.setattr(cli, "HttpxClient", lambda: fake)
    common = [
        "nfl-field-replay",
        "--fetch",
        "--cache-dir",
        str(tmp_path / "cache"),
        "--season",
        "2025",
    ]
    first_out = tmp_path / "first.md"
    second_out = tmp_path / "second.md"
    assert run_cli(tmp_path, *common, "--out", str(first_out))[0] == 0
    assert run_cli(tmp_path, *common, "--max-age-seconds", "0", "--out", str(second_out))[0] == 0
    assert fake.calls == 8
    assert "source_last_updated: retrieval-5" in second_out.read_text()


def test_fetch_error_exits_two_closes_client_and_writes_no_stale_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailedHttp:
        closed = 0

        def __init__(self) -> None:
            self.client = self

        def get_json(self, url: str, **kwargs: object) -> dict[str, str]:
            raise RuntimeError("provider unavailable")

        def get_text(self, url: str, **kwargs: object) -> str:
            raise AssertionError("must not continue after timestamp failure")

        def close(self) -> None:
            self.closed += 1

    fake = FailedHttp()
    monkeypatch.setattr(cli, "HttpxClient", lambda: fake)
    out = tmp_path / "out.md"
    result = run_cli(
        tmp_path,
        "nfl-field-replay",
        "--fetch",
        "--cache-dir",
        str(tmp_path / "cache"),
        "--season",
        "2025",
        "--out",
        str(out),
    )
    assert result[0] == 2
    assert "Traceback" not in result[2]
    assert "provider unavailable" in result[2]
    assert fake.closed == 1
    assert not out.exists()


def test_offline_mode_does_not_construct_http_client_or_touch_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> object:
        raise AssertionError("offline mode constructed HTTP client")

    monkeypatch.setattr(cli, "HttpxClient", fail)
    out = tmp_path / "offline.md"
    code, _, stderr = _command(tmp_path, out)
    assert code == 0, stderr
    assert "## Provenance" not in out.read_text()
    assert not (tmp_path / "cache").exists()


def test_unwritable_output_exits_two_without_traceback(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x")
    out = blocker / "result.md"
    result = _command(tmp_path, out)
    assert result[0] == 2
    assert "Traceback" not in result[2]
    assert "output file error" in result[2]


def test_relative_cache_dir_resolves_from_root_after_cwd_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeHttp:
        def __init__(self) -> None:
            self.client = self

        def get_json(self, url: str, **kwargs: object) -> dict[str, str]:
            return {"last_updated": "relative-cache-test"}

        def get_text(self, url: str, **kwargs: object) -> str:
            name = next(
                name for name, source in SOURCE_URLS.items() if source == url and name != "stamp"
            )
            return (FIXTURE / f"{name}.csv").read_text()

        def close(self) -> None:
            pass

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "HttpxClient", FakeHttp)
    result = run_cli(
        Path("workspace"),
        "nfl-field-replay",
        "--fetch",
        "--cache-dir",
        "cache-relative",
        "--season",
        "2025",
        "--out",
        str(tmp_path / "result.md"),
    )
    assert result[0] == 0, result[2]
    assert (workspace / "cache-relative" / "nfl_results" / "2025" / "manifest.json").exists()
    assert not (tmp_path / "cache-relative").exists()


def test_http_client_constructor_failure_exits_two_without_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> object:
        raise OSError("client setup failed")

    monkeypatch.setattr(cli, "HttpxClient", fail)
    result = run_cli(
        tmp_path,
        "nfl-field-replay",
        "--fetch",
        "--cache-dir",
        str(tmp_path / "cache"),
        "--season",
        "2025",
        "--out",
        str(tmp_path / "out.md"),
    )
    assert result[0] == 2
    assert "Traceback" not in result[2]
    assert "client setup failed" in result[2]
    assert not (tmp_path / "out.md").exists()


def test_http_client_close_failure_exits_two_without_writing_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailedCloseHttp:
        def __init__(self) -> None:
            self.client = self

        def get_json(self, url: str, **kwargs: object) -> dict[str, str]:
            return {"last_updated": "close-failure-test"}

        def get_text(self, url: str, **kwargs: object) -> str:
            name = next(
                name for name, source in SOURCE_URLS.items() if source == url and name != "stamp"
            )
            return (FIXTURE / f"{name}.csv").read_text()

        def close(self) -> None:
            raise OSError("close failed")

    monkeypatch.setattr(cli, "HttpxClient", FailedCloseHttp)
    out = tmp_path / "out.md"
    result = run_cli(
        tmp_path,
        "nfl-field-replay",
        "--fetch",
        "--cache-dir",
        str(tmp_path / "cache"),
        "--season",
        "2025",
        "--out",
        str(out),
    )
    assert result[0] == 2
    assert "Traceback" not in result[2]
    assert "HTTP client close error: close failed" in result[2]
    assert not out.exists()


def test_invalid_max_age_is_rejected_without_fetch(tmp_path: Path) -> None:
    result = run_cli(
        tmp_path,
        "nfl-field-replay",
        "--fetch",
        "--cache-dir",
        str(tmp_path / "cache"),
        "--season",
        "2025",
        "--max-age-seconds",
        "nan",
        "--out",
        str(tmp_path / "out.md"),
    )
    assert result[0] == 2
    assert "nonnegative finite" in result[2]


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
