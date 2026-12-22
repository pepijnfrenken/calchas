from __future__ import annotations

from dataclasses import dataclass, field

from ffkb.ingest.snapshot import Snapshot

SHRINK_PLAYS = 100.0
EPA_SENSITIVITY = 0.5
FACTOR_MIN = 0.85
FACTOR_MAX = 1.15


@dataclass
class _TeamAggregate:
    pass_plays: float = 0.0
    pass_epa: float = 0.0
    rush_plays: float = 0.0
    rush_epa: float = 0.0
    weeks: set[int] = field(default_factory=set)


@dataclass(frozen=True)
class DefenseRating:
    team: str
    games: int
    pass_factor: float
    rush_factor: float
    pass_excess: float
    rush_excess: float


def build_defense_ratings(snapshot: Snapshot) -> dict[str, DefenseRating]:
    rows = [
        row
        for row in snapshot.team_stats
        if row.season == snapshot.season and row.season_type == "REG" and row.week < snapshot.week
    ]
    pass_plays_total = sum(row.attempts + row.sacks_suffered for row in rows)
    rush_plays_total = sum(row.carries for row in rows)
    pass_epa_total = sum(row.passing_epa for row in rows)
    rush_epa_total = sum(row.rushing_epa for row in rows)
    league_pass = pass_epa_total / pass_plays_total if pass_plays_total > 0 else 0.0
    league_rush = rush_epa_total / rush_plays_total if rush_plays_total > 0 else 0.0
    grouped: dict[str, _TeamAggregate] = {}
    for row in rows:
        entry = grouped.setdefault(row.opponent_team, _TeamAggregate())
        entry.pass_plays += row.attempts + row.sacks_suffered
        entry.pass_epa += row.passing_epa
        entry.rush_plays += row.carries
        entry.rush_epa += row.rushing_epa
        entry.weeks.add(row.week)
    ratings: dict[str, DefenseRating] = {}
    for team, entry in grouped.items():
        raw_pass = entry.pass_epa / entry.pass_plays if entry.pass_plays > 0 else league_pass
        raw_rush = entry.rush_epa / entry.rush_plays if entry.rush_plays > 0 else league_rush
        pass_excess = (entry.pass_plays / (entry.pass_plays + SHRINK_PLAYS)) * (
            raw_pass - league_pass
        )
        rush_excess = (entry.rush_plays / (entry.rush_plays + SHRINK_PLAYS)) * (
            raw_rush - league_rush
        )
        pass_factor = min(FACTOR_MAX, max(FACTOR_MIN, 1.0 + EPA_SENSITIVITY * pass_excess))
        rush_factor = min(FACTOR_MAX, max(FACTOR_MIN, 1.0 + EPA_SENSITIVITY * rush_excess))
        ratings[team] = DefenseRating(
            team=team,
            games=len(entry.weeks),
            pass_factor=pass_factor,
            rush_factor=rush_factor,
            pass_excess=pass_excess,
            rush_excess=rush_excess,
        )
    return ratings


def opponent_map(snapshot: Snapshot) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for game in snapshot.schedule:
        if game.week == snapshot.week:
            mapping[game.home] = game.away
            mapping[game.away] = game.home
    return mapping


def matchup_factor(
    position: str,
    opponent: str | None,
    ratings: dict[str, DefenseRating],
) -> float:
    if opponent is None or opponent not in ratings:
        return 1.0
    if position in ("QB", "WR", "TE"):
        return ratings[opponent].pass_factor
    if position == "RB":
        return ratings[opponent].rush_factor
    return 1.0
