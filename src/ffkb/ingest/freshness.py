from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from ffkb.config import Policy
from ffkb.ingest.snapshot import Snapshot


class BlockedReason(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    message: str
    source: str | None = None


def _hours_old(as_of: datetime, fetched_at: datetime) -> float:
    return (as_of - fetched_at).total_seconds() / 3600.0


def _source_age_check(
    snapshot: Snapshot,
    as_of: datetime,
    policy: Policy,
    source_key: str,
    limit_hours: float,
    code: str,
    blocked: list[BlockedReason],
) -> None:
    record = snapshot.manifest.source_files.get(source_key)
    if record is None:
        return
    age = _hours_old(as_of, record.fetched_at)
    if age < 0.0:
        blocked.append(
            BlockedReason(
                code="future_snapshot",
                message=f"{source_key} fetched {-age:.2f}h after as_of",
                source=source_key,
            )
        )
    elif age > limit_hours:
        blocked.append(
            BlockedReason(
                code=code,
                message=(f"{source_key} fetched {age:.2f}h before as_of, limit {limit_hours:.1f}h"),
                source=source_key,
            )
        )


def validate_snapshot(
    snapshot: Snapshot,
    as_of: datetime,
    policy: Policy,
) -> list[BlockedReason]:
    blocked: list[BlockedReason] = []
    manifest = snapshot.manifest
    if not manifest.complete:
        for reason in manifest.blocked_reasons:
            blocked.append(BlockedReason(code="incomplete_snapshot", message=reason))
    if snapshot.state_week != manifest.week:
        blocked.append(
            BlockedReason(
                code="stale_week",
                message=(
                    f"state week {snapshot.state_week} does not match requested week "
                    f"{manifest.week}"
                ),
                source="sleeper_state",
            )
        )
    if manifest.league.season != manifest.season:
        blocked.append(
            BlockedReason(
                code="season_mismatch",
                message=(
                    f"league season {manifest.league.season} does not match snapshot season "
                    f"{manifest.season}"
                ),
                source="sleeper_league",
            )
        )
    projection_keys = [
        key
        for key, record in manifest.source_files.items()
        if key.startswith("projections_") and record.status == "ok"
    ]
    eligible_providers = {record.provider for record in snapshot.projections}
    if len(eligible_providers) < policy.freshness.min_projection_sources:
        blocked.append(
            BlockedReason(
                code="insufficient_projection_sources",
                message=(
                    f"eligible projection sources {len(eligible_providers)} below minimum "
                    f"{policy.freshness.min_projection_sources}"
                ),
                source=None,
            )
        )
    for key in projection_keys:
        record = manifest.source_files[key]
        if record.source_week is not None and record.source_week != manifest.week:
            blocked.append(
                BlockedReason(
                    code="stale_projection_week",
                    message=(
                        f"{key} source week {record.source_week} does not match requested week "
                        f"{manifest.week}"
                    ),
                    source=key,
                )
            )
        _source_age_check(
            snapshot,
            as_of,
            policy,
            key,
            policy.freshness.projection_hours,
            "stale_projections",
            blocked,
        )
    _source_age_check(
        snapshot,
        as_of,
        policy,
        "injuries",
        policy.freshness.injury_hours,
        "stale_injuries",
        blocked,
    )
    _source_age_check(
        snapshot,
        as_of,
        policy,
        "schedule",
        policy.freshness.schedule_hours,
        "stale_schedule",
        blocked,
    )
    _source_age_check(
        snapshot,
        as_of,
        policy,
        "sleeper_state",
        policy.freshness.state_hours,
        "stale_state",
        blocked,
    )
    _source_age_check(
        snapshot,
        as_of,
        policy,
        "news",
        policy.freshness.news_hours,
        "stale_news",
        blocked,
    )
    _source_age_check(
        snapshot,
        as_of,
        policy,
        "weather",
        policy.freshness.weather_hours,
        "stale_weather",
        blocked,
    )
    user_roster_id = policy.league.user_roster_id
    user_roster = next(
        (roster for roster in snapshot.rosters if roster.roster_id == user_roster_id),
        None,
    )
    user_players: set[str] = set()
    if user_roster is not None:
        user_players.update(user_roster.player_ids)
        user_players.update(user_roster.starters)
    started_teams: set[str] = set()
    for team, kickoff in snapshot.kickoffs.items():
        if kickoff <= as_of:
            started_teams.add(team)
    started_players = sorted(
        pid
        for pid in user_players
        if (player := snapshot.players.get(pid)) is not None
        and player.team is not None
        and player.team in started_teams
    )
    if started_players:
        blocked.append(
            BlockedReason(
                code="started_game",
                message=f"rostered players have started games: {','.join(started_players)}",
                source="schedule",
            )
        )
    unknown_players: list[str] = []
    starters: list[str] = []
    user_matchup = next(
        (m for m in snapshot.matchups if m.roster_id == user_roster_id),
        None,
    )
    if user_matchup is not None and user_matchup.starters:
        starters = list(user_matchup.starters)
    elif user_roster is not None:
        starters = list(user_roster.starters)
    for pid in starters:
        player = snapshot.players.get(pid)
        if player is not None and player.status == "UNKNOWN":
            unknown_players.append(pid)
    if unknown_players:
        blocked.append(
            BlockedReason(
                code="unknown_player_status",
                message=f"lineup players have unknown status: {','.join(sorted(unknown_players))}",
                source="injuries",
            )
        )
    deduped: list[BlockedReason] = []
    seen: set[tuple[str, str, str | None]] = set()
    for item in blocked:
        key = (item.code, item.message, item.source)
        if key not in seen:
            seen.add(key)
            deduped.append(item)
    return deduped
