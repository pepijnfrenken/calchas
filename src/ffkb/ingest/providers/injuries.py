from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ffkb.domain.models import InjuryRecord, PlayerStatus
from ffkb.ingest.http import HttpClient, HttpError
from ffkb.ingest.providers import SourceResult, error_result, ok_result

ESPN_INJURIES = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"

STATUS_MAP: dict[str, PlayerStatus] = {
    "ACTIVE": "ACTIVE",
    "QUESTIONABLE": "QUESTIONABLE",
    "Q": "QUESTIONABLE",
    "DOUBTFUL": "DOUBTFUL",
    "D": "DOUBTFUL",
    "OUT": "OUT",
    "O": "OUT",
    "IR": "IR",
    "INJURED RESERVE": "IR",
    "PUP": "PUP",
    "SUSPENDED": "SUSPENDED",
    "SUS": "SUSPENDED",
    "DNR": "OUT",
}


def normalize_status(raw: str | None, roster_status: str | None = None) -> PlayerStatus:
    saw_value = False
    for value in (raw, roster_status):
        if not value:
            continue
        saw_value = True
        key = value.strip().upper().replace("-", " ")
        if key in STATUS_MAP:
            return STATUS_MAP[key]
        if key.startswith("INJURED RESERVE") or key.startswith("IR"):
            return "IR"
        if key.startswith("PUP"):
            return "PUP"
        if key.startswith("SUSP"):
            return "SUSPENDED"
        if key.startswith("OUT"):
            return "OUT"
    return "UNKNOWN" if saw_value else "ACTIVE"


def fetch_espn_injuries(http: HttpClient) -> SourceResult:
    source = "injuries"
    url = ESPN_INJURIES
    try:
        payload = http.get_json(url)
    except HttpError as exc:
        return error_result(source, url, str(exc))
    return ok_result(source, url, payload)


def parse_espn_injuries(
    payload: dict[str, Any],
    fetched_at: datetime | None = None,
) -> list[InjuryRecord]:
    records: list[InjuryRecord] = []
    for team_block in payload.get("injuries", []):
        team_name = team_block.get("displayName") or team_block.get("abbreviation") or ""
        for entry in team_block.get("injuries", []):
            athlete = entry.get("athlete") or {}
            team = (athlete.get("team") or {}).get("abbreviation") or team_block.get("abbreviation")
            position = (athlete.get("position") or {}).get("abbreviation")
            status = normalize_status(entry.get("status"))
            records.append(
                InjuryRecord(
                    player_id=None,
                    name=athlete.get("displayName") or athlete.get("fullName") or team_name,
                    team=team,
                    position=position,
                    status=status,
                    source="espn",
                    updated_at=fetched_at or datetime.now(UTC),
                    note=entry.get("longComment") or entry.get("shortComment"),
                    raw_id=str(athlete.get("id")) if athlete.get("id") is not None else None,
                )
            )
    return records


def parse_sleeper_injuries(
    players_payload: dict[str, Any],
    fetched_at: datetime | None = None,
) -> list[InjuryRecord]:
    records: list[InjuryRecord] = []
    for player_id, player in players_payload.items():
        if not isinstance(player, dict):
            continue
        raw_status = player.get("injury_status")
        roster_status = player.get("status")
        if not raw_status and not roster_status:
            continue
        status = normalize_status(
            str(raw_status) if raw_status is not None else None,
            str(roster_status) if roster_status is not None else None,
        )
        if status == "ACTIVE" and not raw_status:
            continue
        records.append(
            InjuryRecord(
                player_id=str(player_id),
                name=player.get("full_name")
                or " ".join(
                    part for part in (player.get("first_name"), player.get("last_name")) if part
                ),
                team=player.get("team"),
                position=player.get("position"),
                status=status,
                source="sleeper",
                updated_at=fetched_at or datetime.now(UTC),
                note=None,
                raw_id=str(player_id),
            )
        )
    return records
