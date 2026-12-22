from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ffkb.ingest.providers import team_stats
from ffkb.ingest.snapshot import SnapshotStore, normalize_team_stats_payload
from tests.unit.ingest.fixture_builder import copy_policy, write_raw_snapshot


class FakeHttpClient:
    def __init__(
        self,
        json_payloads: dict[str, Any] | None = None,
        text_payloads: dict[str, str] | None = None,
    ) -> None:
        self.json_payloads = json_payloads or {}
        self.text_payloads = text_payloads or {}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def get_json(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        self.calls.append(("json", url, {"params": params, "headers": headers, "timeout": timeout}))
        for key, value in self.json_payloads.items():
            if key in url:
                return value
        return {}

    def get_text(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> str:
        self.calls.append(("text", url, {"params": params, "headers": headers, "timeout": timeout}))
        for key, value in self.text_payloads.items():
            if key in url:
                return value
        return ""


CSV_HEADER = (
    "season,week,team,opponent_team,season_type,game_id,attempts,sacks_suffered,"
    "passing_epa,carries,rushing_epa\n"
)
CSV_TEXT = (
    CSV_HEADER
    + "2026,13,SEA,DEN,REG,g1,35,2,6.5,20,1.0\n"
    + "2026,14,DEN,SEA,REG,g2,30,1,-2.0,25,5.0\n"
    + "2026,14,SEA,DEN,REG,,,,\n"
    + "2025,13,SEA,DEN,REG,g0,35,2,6.5,20,1.0\n"
    + "2026,13,SEA,DEN,POST,g3,35,2,6.5,20,1.0\n"
    + "2026,13,SEA,,REG,g4,35,2,6.5,20,1.0\n"
    + "2026,bad,SEA,DEN,REG,g5,35,2,6.5,20,1.0\n"
)


def test_parse_nflverse_team_stats_filters_season_and_season_type() -> None:
    rows = team_stats.parse_nflverse_team_stats(CSV_TEXT, 2026)
    assert len(rows) == 3
    first = rows[0]
    assert first["season"] == 2026
    assert first["week"] == 13
    assert first["team"] == "SEA"
    assert first["opponent_team"] == "DEN"
    assert first["season_type"] == "REG"
    assert first["game_id"] == "g1"
    assert first["attempts"] == 35.0
    assert first["sacks_suffered"] == 2.0
    assert first["passing_epa"] == 6.5
    assert first["carries"] == 20.0
    assert first["rushing_epa"] == 1.0
    defaulted = rows[2]
    assert defaulted["game_id"] is None
    assert defaulted["attempts"] == 0.0
    assert defaulted["passing_epa"] == 0.0
    assert defaulted["rushing_epa"] == 0.0


def test_fetch_nflverse_team_stats_returns_ok_payload() -> None:
    fake = FakeHttpClient(
        json_payloads={"timestamp": {"built": "x"}},
        text_payloads={"stats_team_week_2026.csv": CSV_TEXT},
    )
    result = team_stats.fetch_nflverse_team_stats(fake, 2026, 15)
    assert result.status == "ok"
    assert result.source == "team_stats"
    assert result.source_week == 15
    assert result.payload["season"] == 2026
    assert result.payload["week"] == 15
    assert result.payload["stamp"] == {"built": "x"}
    assert len(result.payload["rows"]) == 3
    urls = [call[1] for call in fake.calls]
    assert urls[0] == team_stats.NFLVERSE_TEAM_STATS_STAMP
    assert urls[1] == team_stats.NFLVERSE_TEAM_STATS.format(season=2026)


def test_normalize_team_stats_payload_accepts_list_and_defaults() -> None:
    rows = normalize_team_stats_payload(
        [{"team": "SEA", "opponent_team": "DEN"}],
        2026,
        7,
    )
    assert len(rows) == 1
    assert rows[0].season == 2026
    assert rows[0].week == 7
    assert rows[0].season_type == "REG"


def test_snapshot_import_exposes_team_stats_and_source(tmp_path: Path) -> None:
    copy_policy(tmp_path)
    store = SnapshotStore(tmp_path)
    raw = write_raw_snapshot(tmp_path / "raw")
    parsed = team_stats.parse_nflverse_team_stats(CSV_TEXT, 2026)
    (raw / "team_stats.json").write_text(
        json.dumps({"season": 2026, "week": 7, "stamp": {"built": "x"}, "rows": parsed})
    )
    manifest = store.import_dir(raw, "team-stats-ok")
    snapshot = store.load(manifest.snapshot_id)
    assert len(snapshot.team_stats) == 3
    assert snapshot.team_stats[0].team == "SEA"
    record = snapshot.manifest.source_files["team_stats"]
    assert record.status == "ok"


def test_team_stats_error_wrapper_does_not_block_snapshot(tmp_path: Path) -> None:
    copy_policy(tmp_path)
    store = SnapshotStore(tmp_path)
    raw = write_raw_snapshot(tmp_path / "raw-error")
    (raw / "team_stats.json").write_text(
        json.dumps({"status": "error", "reason": "upstream failed", "rows": []})
    )
    manifest = store.import_dir(raw, "team-stats-error")
    snapshot = store.load(manifest.snapshot_id)
    assert manifest.complete
    assert snapshot.team_stats == []
    record = snapshot.manifest.source_files["team_stats"]
    assert record.status == "error"
    assert record.reason == "upstream failed"
