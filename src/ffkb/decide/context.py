from __future__ import annotations

from collections.abc import Iterable

from ffkb.ingest.snapshot import Snapshot


def subset_snapshot(snapshot: Snapshot, player_ids: Iterable[str]) -> Snapshot:
    selected = set(player_ids)
    players = {pid: player for pid, player in snapshot.players.items() if pid in selected}
    return snapshot.model_copy(update={"players": players})
