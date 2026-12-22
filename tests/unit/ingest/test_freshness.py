from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from ffkb.config import load_policy
from ffkb.ingest.freshness import validate_snapshot
from ffkb.ingest.snapshot import SnapshotStore
from tests.unit.ingest.fixture_builder import copy_policy, write_raw_snapshot


def test_validate_snapshot_blocks_future_fetched_at(tmp_path: Path) -> None:
    copy_policy(tmp_path)
    policy = load_policy(tmp_path / "config" / "policy.toml")
    store = SnapshotStore(tmp_path, policy)
    raw = write_raw_snapshot(
        tmp_path / "raw-future",
        projections_fetched_at="2026-10-25T19:00:00Z",
    )
    manifest = store.import_dir(raw, "future-snap")
    snapshot = store.load(manifest.snapshot_id)
    blocked = validate_snapshot(snapshot, datetime(2026, 10, 25, 17, 0, tzinfo=UTC), policy)
    codes = {reason.code for reason in blocked}
    assert "future_snapshot" in codes
