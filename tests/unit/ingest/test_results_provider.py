from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from ffkb.ingest.providers.results import load_nfl_results

GAMES_URL = "https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv"
STAMP_URL = "https://github.com/nflverse/nflverse-data/releases/download/schedules/timestamp.json"
TEAMS_URL = (
    "https://github.com/nflverse/nflverse-data/releases/download/teams/teams_colors_logos.csv"
)
STANDINGS_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/standings.csv"
RAW = {
    "schedule": "week,home_team\n1,SEA\n",
    "teams": "team,team_name\nSEA,Seattle\n",
    "standings": "season,team\n2025,SEA\n",
}
NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)


class FakeHttp:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail_on: str | None = None

    def get_json(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> object:
        self.calls.append(("json", url))
        if url == self.fail_on:
            raise RuntimeError("fetch failed")
        return {"last_updated": "2026-12-23T00:00:00Z"}

    def get_text(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> str:
        self.calls.append(("text", url))
        if url == self.fail_on:
            raise RuntimeError("fetch failed")
        return {
            GAMES_URL: RAW["schedule"],
            TEAMS_URL: RAW["teams"],
            STANDINGS_URL: RAW["standings"],
        }[url]


def test_fresh_cache_returns_exact_raw_strings_without_http(tmp_path: Path) -> None:
    http = FakeHttp()
    bundle = load_nfl_results(2025, http, tmp_path, NOW, 3600)
    cached = load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=1), 3600)
    assert (bundle.schedule_csv, bundle.teams_csv, bundle.standings_csv) == tuple(RAW.values())
    assert cached == bundle
    assert len(http.calls) == 4


def test_crlf_cache_round_trips_exact_bytes_without_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(RAW, "schedule", "week,home_team\r\n1,SEA\r\n")
    http = FakeHttp()
    bundle = load_nfl_results(2025, http, tmp_path, NOW, 3600)
    cached = load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=1), 3600)
    schedule_path = tmp_path / "nfl_results/2025/schedule.csv"
    assert schedule_path.read_bytes() == RAW["schedule"].encode("utf-8")
    assert cached.schedule_csv == bundle.schedule_csv == RAW["schedule"]
    assert len(http.calls) == 4


def test_expired_zero_age_and_tampered_caches_refetch(tmp_path: Path) -> None:
    http = FakeHttp()
    load_nfl_results(2025, http, tmp_path, NOW, 10)
    load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=11), 10)
    load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=12), 0)
    (tmp_path / "nfl_results/2025/schedule.csv").write_text("tampered", encoding="utf-8")
    load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=13), 3600)
    assert len(http.calls) == 16


def test_provenance_records_stamp_urls_hashes_and_deterministic_manifest(tmp_path: Path) -> None:
    bundle = load_nfl_results(2025, FakeHttp(), tmp_path, NOW, 3600)
    provenance = bundle.provenance
    assert provenance.season == 2025
    assert provenance.retrieved_at == NOW
    assert provenance.source_last_updated == "2026-12-23T00:00:00Z"
    assert provenance.source_urls == {
        "schedule": GAMES_URL,
        "stamp": STAMP_URL,
        "teams": TEAMS_URL,
        "standings": STANDINGS_URL,
    }
    assert provenance.content_sha256 == {
        key: hashlib.sha256(value.encode("utf-8")).hexdigest() for key, value in RAW.items()
    }
    manifest_path = tmp_path / "nfl_results/2025/manifest.json"
    first_manifest = manifest_path.read_bytes()
    load_nfl_results(2025, FakeHttp(), tmp_path / "second", NOW, 3600)
    assert manifest_path.read_bytes() == first_manifest
    assert "actual_points" not in bundle.model_dump_json()
    manifest_path.write_text(
        json.dumps({**provenance.model_dump(mode="json"), "season": 2024}), encoding="utf-8"
    )
    refreshed = load_nfl_results(2025, FakeHttp(), tmp_path, NOW, 3600)
    assert refreshed.provenance.season == 2025


def test_unsupported_schema_and_boolean_manifest_season_refetch(tmp_path: Path) -> None:
    http = FakeHttp()
    bundle = load_nfl_results(2025, http, tmp_path, NOW, 3600)
    manifest_path = tmp_path / "nfl_results/2025/manifest.json"
    manifest = bundle.provenance.model_dump(mode="json")
    manifest_path.write_text(json.dumps({**manifest, "schema_version": 2}), encoding="utf-8")
    refreshed = load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=1), 3600)
    assert refreshed.provenance.schema_version == 1
    assert len(http.calls) == 8
    manifest_path.write_text(json.dumps({**manifest, "season": True}), encoding="utf-8")
    refreshed = load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=2), 3600)
    assert refreshed.provenance.season == 2025
    assert len(http.calls) == 12


def test_validation_failure_preserves_cached_bundle_and_hit_runs_validation(tmp_path: Path) -> None:
    http = FakeHttp()
    load_nfl_results(2025, http, tmp_path, NOW, 3600)
    season_dir = tmp_path / "nfl_results/2025"
    before = {path.name: path.read_bytes() for path in season_dir.iterdir()}
    validated: list[str] = []

    def reject(bundle: object) -> None:
        validated.append("called")
        raise ValueError("invalid bundle")

    with pytest.raises(ValueError, match="invalid bundle"):
        load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=1), 3600, reject)
    assert validated == ["called"]
    assert {path.name: path.read_bytes() for path in season_dir.iterdir()} == before

    class InvalidHttp(FakeHttp):
        def get_text(
            self,
            url: str,
            params: Mapping[str, str | int | float] | None = None,
            headers: Mapping[str, str] | None = None,
            timeout: float | None = None,
        ) -> str:
            self.calls.append(("text", url))
            if url == GAMES_URL:
                return "invalid new bundle"
            return {TEAMS_URL: RAW["teams"], STANDINGS_URL: RAW["standings"]}[url]

    http = InvalidHttp()
    with pytest.raises(ValueError, match="invalid bundle"):
        load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=2), 0, reject)
    assert {path.name: path.read_bytes() for path in season_dir.iterdir()} == before
    assert not list(season_dir.parent.glob(".nfl-results-*"))


def test_fetch_error_preserves_valid_cache_and_removes_temporary_files(tmp_path: Path) -> None:
    http = FakeHttp()
    load_nfl_results(2025, http, tmp_path, NOW, 3600)
    season_dir = tmp_path / "nfl_results/2025"
    before = {path.name: path.read_bytes() for path in season_dir.iterdir()}
    http.fail_on = STANDINGS_URL
    with pytest.raises(RuntimeError, match="fetch failed"):
        load_nfl_results(2025, http, tmp_path, NOW + timedelta(seconds=1), 0)
    assert {path.name: path.read_bytes() for path in season_dir.iterdir()} == before
    assert not list(season_dir.glob(".*.tmp"))


@pytest.mark.parametrize("season", [0, -1, True, 2025.0])
def test_invalid_season_is_rejected(tmp_path: Path, season: object) -> None:
    with pytest.raises((ValueError, TypeError)):
        load_nfl_results(cast(int, season), FakeHttp(), tmp_path, NOW, 3600)


def test_invalid_now_and_max_age_are_rejected(tmp_path: Path) -> None:
    for now in [datetime(2026, 12, 24), "2026-12-24T00:00:00Z"]:
        with pytest.raises((ValueError, TypeError)):
            load_nfl_results(2025, FakeHttp(), tmp_path, cast(datetime, now), 3600)
    for age in [-1, True, float("nan"), "3600"]:
        with pytest.raises((ValueError, TypeError)):
            load_nfl_results(2025, FakeHttp(), tmp_path, NOW, cast(float, age))
