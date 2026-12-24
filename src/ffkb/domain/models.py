from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ffkb.domain.playoffs import PlayoffFormat

Position = Literal["QB", "RB", "WR", "TE", "K", "DEF"]
PlayerStatus = Literal[
    "ACTIVE",
    "QUESTIONABLE",
    "DOUBTFUL",
    "OUT",
    "IR",
    "PUP",
    "SUSPENDED",
    "UNKNOWN",
]
DecisionKind = Literal["lineup", "waiver", "trade"]
RecommendationStatus = Literal["RECOMMEND", "HOLD", "BLOCKED"]


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class LeagueRules(FrozenModel):
    season: int
    league_id: str
    num_teams: int
    roster_positions: list[str]
    scoring_settings: dict[str, float]
    playoff_teams: int
    playoff_week_start: int
    trade_deadline: int | None
    waiver_type: str
    playoff_format: PlayoffFormat = "standard"


class Player(FrozenModel):
    player_id: str
    name: str
    team: str | None
    position: Position
    status: PlayerStatus
    bye_week: int | None


class PlayerWeekProjection(FrozenModel):
    player_id: str
    week: int
    mean: float
    source_means: dict[str, float]
    source_count: int
    agreement_sd: float | None
    availability_probability: float
    projection_status: str
    consensus_mean: float | None = None
    matchup_factor: float = 1.0
    matchup_opponent: str | None = None
    weather_factor: float = 1.0
    weather_note: str | None = None


class Recommendation(FrozenModel):
    decision_id: str
    kind: DecisionKind
    status: RecommendationStatus
    action: str
    player_ids: list[str]
    partner_player_ids: list[str]
    expected_delta: float
    ci95: tuple[float, float]
    rationale: list[str]
    snapshot_id: str
    run_id: str
    evidence: dict[str, float | str | list[str]] = Field(default_factory=dict)


class SourceRecord(FrozenModel):
    source: str
    url: str | None
    url_hash: str
    fetched_at: datetime
    status: str
    sha256: str
    source_week: int | None
    path: str
    reason: str | None = None


class SnapshotManifest(FrozenModel):
    snapshot_id: str
    season: int
    week: int
    created_at: datetime
    league: LeagueRules
    source_files: dict[str, SourceRecord]
    complete: bool
    blocked_reasons: list[str]


class ProviderProjection(FrozenModel):
    provider: str
    provider_id: str
    name: str
    team: str | None
    position: str
    week: int
    stats: dict[str, float] | None = None
    points: float | None = None
    scoring_note: str | None = None
    fetched_at: datetime


class Roster(FrozenModel):
    roster_id: int
    owner_id: str | None
    player_ids: list[str]
    starters: list[str]
    wins: int = 0
    losses: int = 0
    ties: int = 0
    points_for: float = 0.0
    waiver_position: int | None = None
    waiver_budget_used: int = 0


class Matchup(FrozenModel):
    week: int
    roster_id: int
    matchup_id: int | None
    players: list[str]
    starters: list[str]
    players_points: dict[str, float]


class ScheduleGame(FrozenModel):
    week: int
    game_id: str | None
    home: str
    away: str
    kickoff_at: datetime | None = None
    status: str | None = None


class WeatherForecast(FrozenModel):
    game_id: str | None = None
    week: int
    home: str
    away: str
    kickoff_at: datetime | None = None
    temperature_f: float | None = None
    wind_mph: float | None = None
    precipitation_probability: float | None = None
    indoor: bool = False


class TeamStatsRow(FrozenModel):
    season: int
    week: int
    team: str
    opponent_team: str
    season_type: str
    game_id: str | None
    attempts: float
    sacks_suffered: float
    passing_epa: float
    carries: float
    rushing_epa: float


class InjuryRecord(FrozenModel):
    player_id: str | None
    name: str | None
    team: str | None
    position: str | None
    status: PlayerStatus
    source: str
    updated_at: datetime | None = None
    note: str | None = None
    raw_id: str | None = None


class UnresolvedPlayer(FrozenModel):
    provider: str
    raw_record: dict[str, object]
    candidates: list[str]


class BookmakerLine(FrozenModel):
    source: str
    bookmaker: str
    game_id: str | None = None
    week: int | None = None
    home: str
    away: str
    spread_home: float | None = None
    spread_away: float | None = None
    total: float | None = None
    home_implied: float | None = None
    away_implied: float | None = None
    moneyline_home: float | None = None
    moneyline_away: float | None = None
    updated_at: datetime | None = None
