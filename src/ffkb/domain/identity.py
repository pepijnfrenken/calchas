from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping

from ffkb.domain.models import Player, UnresolvedPlayer

POSITION_ALIASES = {"DST": "DEF", "D/ST": "DEF", "DEFENSE": "DEF"}
TEAM_ALIASES = {"LVR": "LV", "LA": "LAR", "WSH": "WAS", "JAC": "JAX", "ARZ": "ARI", "BLT": "BAL"}


def normalize_name(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return "".join(ch.lower() for ch in decomposed if ch.isalnum())


def normalize_team(team: str | None) -> str | None:
    if team is None:
        return None
    value = team.strip().upper()
    if not value:
        return None
    return TEAM_ALIASES.get(value, value)


def normalize_position(position: str | None) -> str | None:
    if position is None:
        return None
    value = position.strip().upper()
    return POSITION_ALIASES.get(value, value)


class PlayerResolver:
    def __init__(
        self,
        players: Iterable[Player],
        provider_ids: Mapping[str, Mapping[str, str]] | None = None,
    ) -> None:
        self.players = list(players)
        self.by_id = {player.player_id: player for player in self.players}
        self.provider_ids: dict[str, dict[str, str]] = {
            provider: {str(key): str(value) for key, value in mapping.items()}
            for provider, mapping in (provider_ids or {}).items()
        }
        self.by_key: dict[tuple[str, str | None, str], list[Player]] = {}
        for player in self.players:
            key = (
                normalize_name(player.name),
                normalize_team(player.team),
                player.position,
            )
            self.by_key.setdefault(key, []).append(player)

    def resolve(
        self,
        provider: str,
        record: Mapping[str, object],
    ) -> Player | UnresolvedPlayer:
        raw_id = record.get("provider_id")
        if raw_id is None:
            raw_id = record.get(f"{provider}_id")
        provider_id = str(raw_id) if raw_id is not None else None
        if provider_id is not None:
            mapped = self.provider_ids.get(provider, {}).get(provider_id)
            if mapped is not None and mapped in self.by_id:
                return self.by_id[mapped]
            if provider == "sleeper" and provider_id in self.by_id:
                return self.by_id[provider_id]
        name_raw = record.get("name")
        name = normalize_name(str(name_raw)) if name_raw else ""
        team = normalize_team(str(record["team"]) if record.get("team") is not None else None)
        position = normalize_position(
            str(record["position"]) if record.get("position") is not None else None
        )
        candidates: list[Player] = []
        if name and position is not None:
            candidates = list(self.by_key.get((name, team, position), []))
        if len(candidates) == 1:
            return candidates[0]
        return UnresolvedPlayer(
            provider=provider,
            raw_record=dict(record),
            candidates=[player.player_id for player in candidates],
        )
