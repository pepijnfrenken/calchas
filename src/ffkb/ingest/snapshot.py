from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field

from ffkb.config import Policy, load_policy
from ffkb.domain.models import (
    BookmakerLine,
    LeagueRules,
    Matchup,
    Player,
    Position,
    ProviderProjection,
    Roster,
    ScheduleGame,
    SnapshotManifest,
    SourceRecord,
    TeamStatsRow,
    WeatherForecast,
)
from ffkb.domain.playoffs import PLAYOFF_FORMATS, PlayoffFormat
from ffkb.ingest.http import HttpClient
from ffkb.ingest.providers import SourceResult
from ffkb.ingest.providers import bookmakers as bookmakers_provider
from ffkb.ingest.providers import injuries as injuries_provider
from ffkb.ingest.providers import projections as projections_provider
from ffkb.ingest.providers import schedule as schedule_provider
from ffkb.ingest.providers import sleeper as sleeper_provider
from ffkb.ingest.providers import team_stats as team_stats_provider
from ffkb.ingest.providers import weather as weather_provider
from ffkb.ingest.providers.schedule import bye_teams_for_week, kickoff_datetime

PROJECTION_FILES = (
    "projections_sleeper.json",
    "projections_fantasypros.json",
    "projections_rotoballer.json",
    "projections_rotowire.json",
    "projections_firefantasy.json",
)
REQUIRED_SOURCES = (
    "sleeper_state",
    "sleeper_league",
    "sleeper_players",
    "sleeper_rosters",
    "sleeper_matchups",
    "schedule",
    "injuries",
)

POSITION_MAP = {
    "QB": "QB",
    "RB": "RB",
    "WR": "WR",
    "TE": "TE",
    "K": "K",
    "DEF": "DEF",
    "DST": "DEF",
}


def scoring_note_for_rules(rules: LeagueRules) -> str:
    canonical = "|".join(
        f"{key}={rules.scoring_settings[key]:g}" for key in sorted(rules.scoring_settings)
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    return f"ffkb-scoring:{digest}"


def projection_eligible(
    record: ProviderProjection,
    rules: LeagueRules,
) -> tuple[bool, str | None]:
    if record.stats:
        if any(key in rules.scoring_settings for key in record.stats):
            return True, None
        return False, "stats_missing_league_keys"
    if record.points is not None:
        if record.scoring_note == scoring_note_for_rules(rules):
            return True, None
        return False, "ineligible_scoring"
    return False, "missing_projection_payload"


class Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    manifest: SnapshotManifest
    players: dict[str, Player]
    rosters: list[Roster] = Field(default_factory=list)
    matchups: list[Matchup] = Field(default_factory=list)
    schedule: list[ScheduleGame] = Field(default_factory=list)
    kickoffs: dict[str, datetime] = Field(default_factory=dict)
    bye_teams: list[str] = Field(default_factory=list)
    injuries: list[dict[str, Any]] = Field(default_factory=list)
    news: list[dict[str, Any]] = Field(default_factory=list)
    projections: list[ProviderProjection] = Field(default_factory=list)
    state_week: int = 0
    state_season: int = 0
    player_stats: dict[str, dict[str, float]] = Field(default_factory=dict)
    actual_points: dict[str, float] = Field(default_factory=dict)
    bookmaker_lines: list[BookmakerLine] = Field(default_factory=list)
    team_stats: list[TeamStatsRow] = Field(default_factory=list)
    weather: list[WeatherForecast] = Field(default_factory=list)
    user_roster_id: int | None = None

    @property
    def league(self) -> LeagueRules:
        return self.manifest.league

    @property
    def season(self) -> int:
        return self.manifest.season

    @property
    def week(self) -> int:
        return self.manifest.week


def parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=UTC)
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return datetime.now(UTC)


def encode_json(payload: Any) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def normalize_league(raw: dict[str, Any]) -> LeagueRules:
    settings = raw.get("settings") or {}
    scoring_raw = raw.get("scoring_settings") or {}
    scoring = {
        str(key): float(value)
        for key, value in scoring_raw.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }
    trade_deadline_raw = settings.get("trade_deadline")
    waiver_raw = settings.get("waiver_type")
    if int(settings.get("waiver_budget") or 0) > 0 or waiver_raw in (0, "0"):
        waiver_type = "faab"
    else:
        waiver_type = "rolling"
    format_raw = raw.get("playoff_format")
    if format_raw is None:
        playoff_format: PlayoffFormat = "standard"
    elif isinstance(format_raw, str) and format_raw in PLAYOFF_FORMATS:
        playoff_format = cast(PlayoffFormat, format_raw)
    else:
        raise ValueError(f"unknown playoff format: {format_raw}")
    return LeagueRules(
        season=int(raw.get("season") or settings.get("season") or 0),
        league_id=str(raw.get("league_id") or ""),
        num_teams=int(settings.get("num_teams") or raw.get("total_rosters") or 0),
        roster_positions=[str(slot) for slot in raw.get("roster_positions") or []],
        scoring_settings=scoring,
        playoff_teams=int(settings.get("playoff_teams") or 0),
        playoff_week_start=int(settings.get("playoff_week_start") or 0),
        trade_deadline=(int(trade_deadline_raw) if trade_deadline_raw is not None else None),
        waiver_type=waiver_type,
        playoff_format=playoff_format,
    )


def normalize_players(
    raw_players: dict[str, Any],
    bye_map: dict[str, int],
) -> dict[str, Player]:
    players: dict[str, Player] = {}
    for player_id, raw in raw_players.items():
        if not isinstance(raw, dict):
            continue
        position_raw = raw.get("position")
        if not position_raw:
            positions = raw.get("fantasy_positions") or []
            position_raw = positions[0] if positions else None
        position = POSITION_MAP.get(str(position_raw or "").upper())
        if position is None:
            continue
        name = raw.get("full_name") or " ".join(
            part for part in (raw.get("first_name"), raw.get("last_name")) if part
        )
        if not name:
            name = str(player_id)
        team = raw.get("team")
        status = injuries_provider.normalize_status(
            str(raw["injury_status"]) if raw.get("injury_status") is not None else None,
            str(raw["status"]) if raw.get("status") is not None else None,
        )
        if status == "ACTIVE" and raw.get("status") in ("Active", "ACTIVE", None):
            status = "ACTIVE"
        bye_week = bye_map.get(str(team)) if team else None
        if bye_week is None and isinstance(raw.get("bye_week"), int):
            bye_week = int(raw["bye_week"])
        players[str(player_id)] = Player(
            player_id=str(player_id),
            name=str(name),
            team=str(team) if team else None,
            position=cast(Position, position),
            status=status,
            bye_week=bye_week,
        )
    return players


def normalize_rosters(raw: list[dict[str, Any]]) -> list[Roster]:
    rosters: list[Roster] = []
    for item in raw:
        settings = item.get("settings") or {}
        points = float(settings.get("fpts") or 0) + float(settings.get("fpts_decimal") or 0) / 100.0
        rosters.append(
            Roster(
                roster_id=int(item.get("roster_id") or 0),
                owner_id=str(item["owner_id"]) if item.get("owner_id") is not None else None,
                player_ids=[str(pid) for pid in item.get("players") or []],
                starters=[str(pid) for pid in item.get("starters") or []],
                wins=int(settings.get("wins") or 0),
                losses=int(settings.get("losses") or 0),
                ties=int(settings.get("ties") or 0),
                points_for=round(points, 2),
                waiver_position=(
                    int(settings["waiver_position"])
                    if settings.get("waiver_position") is not None
                    else None
                ),
                waiver_budget_used=int(settings.get("waiver_budget_used") or 0),
            )
        )
    return rosters


def normalize_matchups(raw: list[dict[str, Any]], week: int) -> list[Matchup]:
    matchups: list[Matchup] = []
    for item in raw:
        points_raw = item.get("players_points") or {}
        points = {
            str(pid): float(value)
            for pid, value in points_raw.items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        }
        matchups.append(
            Matchup(
                week=int(item.get("week") or week),
                roster_id=int(item.get("roster_id") or 0),
                matchup_id=(
                    int(item["matchup_id"]) if item.get("matchup_id") is not None else None
                ),
                players=[str(pid) for pid in item.get("players") or []],
                starters=[str(pid) for pid in item.get("starters") or []],
                players_points=points,
            )
        )
    return matchups


def normalize_schedule(
    raw: Any,
    season: int,
    week: int,
) -> tuple[list[ScheduleGame], dict[str, datetime], list[str]]:
    games_raw: list[dict[str, Any]]
    explicit_byes: list[str] | None = None
    if isinstance(raw, dict):
        games_raw = list(raw.get("games") or [])
        if isinstance(raw.get("bye_teams"), list):
            explicit_byes = [str(team) for team in raw["bye_teams"]]
    elif isinstance(raw, list):
        games_raw = [g for g in raw if isinstance(g, dict)]
    else:
        games_raw = []
    games: list[ScheduleGame] = []
    kickoffs: dict[str, datetime] = {}
    all_games_for_byes: list[dict[str, Any]] = []
    for game in games_raw:
        game_week = int(game.get("week") or week)
        home = str(game.get("home") or game.get("home_team") or "")
        away = str(game.get("away") or game.get("away_team") or "")
        if not home or not away:
            continue
        if game.get("season") is not None and int(game["season"]) != season:
            continue
        kickoff = kickoff_datetime(game)
        if kickoff is None and game.get("kickoff_at") is not None:
            kickoff = parse_datetime(game["kickoff_at"])
        games.append(
            ScheduleGame(
                week=game_week,
                game_id=str(game["game_id"]) if game.get("game_id") is not None else None,
                home=home,
                away=away,
                kickoff_at=kickoff,
                status=str(game["status"]) if game.get("status") is not None else None,
            )
        )
        all_games_for_byes.append({"week": game_week, "home": home, "away": away, "season": season})
        if game_week == week and kickoff is not None:
            kickoffs[home] = kickoff
            kickoffs[away] = kickoff
    if explicit_byes is not None:
        byes = explicit_byes
    else:
        byes = bye_teams_for_week(all_games_for_byes, week)
    return games, kickoffs, byes


def normalize_projections_payload(
    provider: str,
    payload: Any,
    week: int,
    fetched_at: datetime,
) -> list[ProviderProjection]:
    rows: list[Any]
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = list(payload.get("players") or payload.get("projections") or [])
    else:
        rows = []
    records: list[ProviderProjection] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        player_info = row.get("player") if isinstance(row.get("player"), dict) else {}
        raw_positions = player_info.get("fantasy_positions") or []
        position_raw = str(
            row.get("position")
            or row.get("pos")
            or player_info.get("position")
            or (raw_positions[0] if raw_positions else "")
        ).upper()
        position = POSITION_MAP.get(position_raw)
        if position is None:
            continue
        stats_raw = row.get("stats")
        stats: dict[str, float] | None = None
        if isinstance(stats_raw, dict):
            stats_clean = {
                str(key): float(value)
                for key, value in stats_raw.items()
                if isinstance(value, (int, float)) and not isinstance(value, bool)
            }
            if stats_clean:
                stats = stats_clean
        points_raw = row.get("points")
        points = (
            float(points_raw)
            if isinstance(points_raw, (int, float)) and not isinstance(points_raw, bool)
            else None
        )
        provider_id = row.get("provider_id") or row.get("player_id") or row.get("id") or ""
        name = (
            row.get("name")
            or row.get("full_name")
            or player_info.get("full_name")
            or " ".join(
                part
                for part in (player_info.get("first_name"), player_info.get("last_name"))
                if part
            )
            or ""
        )
        team = row.get("team") or player_info.get("team")
        if not provider_id and not name:
            continue
        records.append(
            ProviderProjection(
                provider=provider,
                provider_id=str(provider_id),
                name=str(name),
                team=str(team) if team else None,
                position=position,
                week=int(row.get("week") or week),
                stats=stats,
                points=points,
                scoring_note=(
                    str(row["scoring_note"]) if row.get("scoring_note") is not None else None
                ),
                fetched_at=(
                    parse_datetime(row["fetched_at"])
                    if row.get("fetched_at") is not None
                    else fetched_at
                ),
            )
        )
    return records


def normalize_bookmaker_payload(payload: Any, week: int) -> list[BookmakerLine]:
    rows: list[Any]
    if isinstance(payload, dict):
        rows = list(payload.get("lines") or [])
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = []
    lines: list[BookmakerLine] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if not row.get("home") or not row.get("away"):
            continue
        lines.append(
            BookmakerLine(
                source=str(row.get("source") or "unknown"),
                bookmaker=str(row.get("bookmaker") or "unknown"),
                game_id=str(row["game_id"]) if row.get("game_id") is not None else None,
                week=int(row["week"]) if row.get("week") is not None else week,
                home=str(row["home"]),
                away=str(row["away"]),
                spread_home=(
                    float(row["spread_home"])
                    if isinstance(row.get("spread_home"), (int, float))
                    and not isinstance(row.get("spread_home"), bool)
                    else None
                ),
                spread_away=(
                    float(row["spread_away"])
                    if isinstance(row.get("spread_away"), (int, float))
                    and not isinstance(row.get("spread_away"), bool)
                    else None
                ),
                total=(
                    float(row["total"])
                    if isinstance(row.get("total"), (int, float))
                    and not isinstance(row.get("total"), bool)
                    else None
                ),
                home_implied=(
                    float(row["home_implied"])
                    if isinstance(row.get("home_implied"), (int, float))
                    and not isinstance(row.get("home_implied"), bool)
                    else None
                ),
                away_implied=(
                    float(row["away_implied"])
                    if isinstance(row.get("away_implied"), (int, float))
                    and not isinstance(row.get("away_implied"), bool)
                    else None
                ),
                moneyline_home=(
                    float(row["moneyline_home"])
                    if isinstance(row.get("moneyline_home"), (int, float))
                    and not isinstance(row.get("moneyline_home"), bool)
                    else None
                ),
                moneyline_away=(
                    float(row["moneyline_away"])
                    if isinstance(row.get("moneyline_away"), (int, float))
                    and not isinstance(row.get("moneyline_away"), bool)
                    else None
                ),
                updated_at=(
                    parse_datetime(row["updated_at"]) if row.get("updated_at") is not None else None
                ),
            )
        )
    return lines


def _float_zero(value: Any) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def normalize_team_stats_payload(
    payload: Any,
    season: int,
    week: int,
) -> list[TeamStatsRow]:
    rows: list[Any]
    if isinstance(payload, dict):
        rows = list(payload.get("rows") or [])
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = []
    records: list[TeamStatsRow] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        team = row.get("team")
        opponent = row.get("opponent_team")
        if not team or not opponent:
            continue
        season_raw = row.get("season")
        week_raw = row.get("week")
        try:
            row_season = int(season_raw) if season_raw is not None and season_raw != "" else season
        except (TypeError, ValueError):
            row_season = season
        try:
            row_week = int(week_raw) if week_raw is not None and week_raw != "" else week
        except (TypeError, ValueError):
            continue
        game_id = row.get("game_id")
        records.append(
            TeamStatsRow(
                season=row_season,
                week=row_week,
                team=str(team),
                opponent_team=str(opponent),
                season_type=str(row.get("season_type") or "REG"),
                game_id=str(game_id) if game_id not in (None, "") else None,
                attempts=_float_zero(row.get("attempts")),
                sacks_suffered=_float_zero(row.get("sacks_suffered")),
                passing_epa=_float_zero(row.get("passing_epa")),
                carries=_float_zero(row.get("carries")),
                rushing_epa=_float_zero(row.get("rushing_epa")),
            )
        )
    return records


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def normalize_weather_payload(
    payload: Any,
    season: int,
    week: int,
) -> list[WeatherForecast]:
    rows: list[Any]
    if isinstance(payload, dict):
        rows = list(payload.get("forecasts") or [])
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = []
    records: list[WeatherForecast] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        home = row.get("home")
        away = row.get("away")
        if not home or not away:
            continue
        week_raw = row.get("week")
        try:
            row_week = int(week_raw) if week_raw is not None and week_raw != "" else week
        except (TypeError, ValueError):
            row_week = week
        game_id = row.get("game_id")
        kickoff_raw = row.get("kickoff_at")
        indoor_raw = row.get("indoor")
        records.append(
            WeatherForecast(
                game_id=str(game_id) if game_id not in (None, "") else None,
                week=row_week,
                home=str(home),
                away=str(away),
                kickoff_at=(
                    parse_datetime(kickoff_raw)
                    if kickoff_raw is not None and kickoff_raw != ""
                    else None
                ),
                temperature_f=_optional_float(row.get("temperature_f")),
                wind_mph=_optional_float(row.get("wind_mph")),
                precipitation_probability=_optional_float(row.get("precipitation_probability")),
                indoor=indoor_raw if isinstance(indoor_raw, bool) else False,
            )
        )
    return records


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def _source_meta(
    meta: dict[str, Any], source: str, fallback: datetime
) -> tuple[datetime, int | None]:
    sources = meta.get("sources")
    entry = sources.get(source) if isinstance(sources, dict) else None
    if isinstance(entry, dict):
        fetched = (
            parse_datetime(entry["fetched_at"]) if entry.get("fetched_at") is not None else fallback
        )
        week_raw = entry.get("source_week")
        week = int(week_raw) if week_raw is not None else None
        return fetched, week
    return fallback, None


class SnapshotStore:
    def __init__(self, root: Path | None = None, policy: Policy | None = None) -> None:
        self.root = Path(root or Path.cwd())
        self.policy = policy or load_policy(self.root / "config" / "policy.toml")

    @property
    def raw_root(self) -> Path:
        return self.root / "data" / "raw"

    @property
    def derived_root(self) -> Path:
        return self.root / "data" / "derived"

    def raw_dir(self, snapshot_id: str) -> Path:
        return self.raw_root / snapshot_id

    def derived_path(self, snapshot_id: str) -> Path:
        return self.derived_root / f"{snapshot_id}.json"

    def _write_snapshot(self, snapshot: Snapshot) -> None:
        self.derived_root.mkdir(parents=True, exist_ok=True)
        self.derived_path(snapshot.manifest.snapshot_id).write_text(
            encode_json(snapshot.model_dump(mode="json"))
        )

    def load(self, snapshot_id: str) -> Snapshot:
        path = self.derived_path(snapshot_id)
        if not path.exists():
            raise FileNotFoundError(f"snapshot not found: {snapshot_id}")
        return Snapshot.model_validate(_read_json(path))

    def validate(self, snapshot_id: str, as_of: datetime | None = None) -> list[Any]:
        from ffkb.ingest.freshness import validate_snapshot

        snapshot = self.load(snapshot_id)
        return validate_snapshot(
            snapshot,
            as_of or datetime.now(UTC),
            self.policy,
        )

    def _raw_file_record(
        self,
        raw_dir: Path,
        source: str,
        filename: str,
        fetched_at: datetime,
        source_week: int | None,
        url: str | None = None,
        status: str = "ok",
        reason: str | None = None,
    ) -> SourceRecord:
        path = raw_dir / filename
        text = path.read_text() if path.exists() else ""
        url_value = url or ""
        return SourceRecord(
            source=source,
            url=url or None,
            url_hash=sha256_text(url_value),
            fetched_at=fetched_at,
            status=status,
            sha256=sha256_text(text),
            source_week=source_week,
            path=str(path),
            reason=reason,
        )

    def import_dir(self, path: Path, snapshot_id: str) -> SnapshotManifest:
        source_dir = Path(path)
        if not source_dir.exists():
            raise FileNotFoundError(f"import directory not found: {source_dir}")
        raw_dir = self.raw_dir(snapshot_id)
        raw_dir.mkdir(parents=True, exist_ok=True)
        copied: list[str] = []
        for file_path in sorted(source_dir.iterdir()):
            if not file_path.is_file():
                continue
            if file_path.name == "manifest.json":
                continue
            target_path = raw_dir / file_path.name
            if target_path.resolve() != file_path.resolve():
                shutil.copy2(file_path, target_path)
            copied.append(file_path.name)
        meta_path = raw_dir / "meta.json"
        meta: dict[str, Any] = _read_json(meta_path) if meta_path.exists() else {}
        fallback_time = (
            parse_datetime(meta.get("created_at")) if meta.get("created_at") else datetime.now(UTC)
        )
        blocked: list[str] = []

        def load_optional(filename: str) -> Any | None:
            file_path = raw_dir / filename
            if not file_path.exists():
                return None
            return _read_json(file_path)

        state_raw = load_optional("state.json")
        league_raw = load_optional("league.json")
        players_raw = load_optional("players.json")
        rosters_raw = load_optional("rosters.json")
        matchups_raw = load_optional("matchups.json")
        schedule_raw = load_optional("schedule.json")
        injuries_raw = load_optional("injuries.json")
        news_raw = load_optional("news.json")
        actuals_raw = load_optional("actuals.json")
        if state_raw is None:
            blocked.append("missing_source:sleeper_state")
        if league_raw is None:
            blocked.append("missing_source:sleeper_league")
        if players_raw is None:
            blocked.append("missing_source:sleeper_players")
        if rosters_raw is None:
            blocked.append("missing_source:sleeper_rosters")
        if matchups_raw is None:
            blocked.append("missing_source:sleeper_matchups")
        if schedule_raw is None:
            blocked.append("missing_source:schedule")
        if injuries_raw is None:
            blocked.append("missing_source:injuries")

        state_week = int((state_raw or {}).get("week") or meta.get("week") or 0)
        season = int(
            meta.get("season")
            or (state_raw or {}).get("season")
            or (league_raw or {}).get("season")
            or 0
        )
        week = int(meta.get("week") or state_week or 0)
        league = normalize_league(league_raw or {"season": season})
        if league.season != season and season:
            league = league.model_copy(update={"season": season})

        source_files: dict[str, SourceRecord] = {}
        file_map = {
            "state.json": "sleeper_state",
            "league.json": "sleeper_league",
            "players.json": "sleeper_players",
            "rosters.json": "sleeper_rosters",
            "matchups.json": "sleeper_matchups",
            "schedule.json": "schedule",
            "injuries.json": "injuries",
            "news.json": "news",
            "actuals.json": "actuals",
            "team_stats.json": "team_stats",
            "weather.json": "weather",
        }
        for filename in copied:
            if filename in ("meta.json",):
                continue
            source = file_map.get(filename)
            if (
                source is None
                and filename.startswith("projections_")
                and filename.endswith(".json")
            ):
                source = f"projections_{filename[len('projections_') : -len('.json')]}"
            if source is None and filename.startswith("bookmakers_") and filename.endswith(".json"):
                source = filename[: -len(".json")]
            if source is None and filename == "bookmakers.json":
                source = "bookmakers"
            if source is None:
                continue
            fetched_at, source_week = _source_meta(meta, source, fallback_time)
            url = None
            sources_meta = meta.get("sources")
            if isinstance(sources_meta, dict) and isinstance(sources_meta.get(source), dict):
                url = sources_meta[source].get("url")
            source_files[source] = self._raw_file_record(
                raw_dir,
                source,
                filename,
                fetched_at,
                source_week
                if source_week is not None
                else (week if source.startswith("projections_") else None),
                url=url,
            )

        schedule_games: list[ScheduleGame] = []
        kickoffs: dict[str, datetime] = {}
        bye_teams: list[str] = []
        if schedule_raw is not None:
            schedule_games, kickoffs, bye_teams = normalize_schedule(schedule_raw, season, week)
        bookmaker_lines: list[BookmakerLine] = []
        if isinstance(schedule_raw, dict):
            schedule_games_raw = schedule_raw.get("games") or []
            if isinstance(schedule_games_raw, list):
                bookmaker_lines.extend(
                    normalize_bookmaker_payload(
                        bookmakers_provider.bookmaker_lines_from_schedule(
                            [g for g in schedule_games_raw if isinstance(g, dict)], week
                        ),
                        week,
                    )
                )
        for filename in copied:
            if not (
                (filename.startswith("bookmakers_") and filename.endswith(".json"))
                or filename == "bookmakers.json"
            ):
                continue
            source_key = filename[: -len(".json")]
            payload = load_optional(filename)
            status = "ok"
            reason = None
            if isinstance(payload, dict) and payload.get("status") == "error":
                status = "error"
                reason = str(payload.get("reason") or "bookmaker_source_error")
            existing = source_files.get(source_key)
            if existing is not None and status != "ok":
                source_files[source_key] = existing.model_copy(
                    update={"status": status, "reason": reason}
                )
            parsed_lines = normalize_bookmaker_payload(payload, week)
            bookmaker_lines.extend(parsed_lines)
        team_stats_rows: list[TeamStatsRow] = []
        team_stats_raw = load_optional("team_stats.json")
        if team_stats_raw is not None:
            if isinstance(team_stats_raw, dict) and team_stats_raw.get("status") == "error":
                existing = source_files.get("team_stats")
                if existing is not None:
                    source_files["team_stats"] = existing.model_copy(
                        update={
                            "status": "error",
                            "reason": str(team_stats_raw.get("reason") or "team_stats_error"),
                        }
                    )
            team_stats_rows = normalize_team_stats_payload(team_stats_raw, season, week)
        weather_forecasts: list[WeatherForecast] = []
        weather_raw = load_optional("weather.json")
        if weather_raw is not None:
            if isinstance(weather_raw, dict) and weather_raw.get("status") == "error":
                existing = source_files.get("weather")
                if existing is not None:
                    source_files["weather"] = existing.model_copy(
                        update={
                            "status": "error",
                            "reason": str(weather_raw.get("reason") or "weather_error"),
                        }
                    )
            weather_forecasts = normalize_weather_payload(weather_raw, season, week)
        bye_map: dict[str, int] = {team: week for team in bye_teams}
        players = normalize_players(players_raw or {}, bye_map)
        rosters = normalize_rosters(rosters_raw or [])
        matchups = normalize_matchups(matchups_raw or [], week)

        injuries_list: list[dict[str, Any]] = []
        if isinstance(injuries_raw, dict):
            parsed = injuries_provider.parse_espn_injuries(
                injuries_raw,
                parse_datetime(meta.get("created_at")) if meta.get("created_at") else fallback_time,
            )
            injuries_list = [record.model_dump(mode="json") for record in parsed]
        elif isinstance(injuries_raw, list):
            injuries_list = [dict(item) for item in injuries_raw if isinstance(item, dict)]
        if players_raw is not None:
            sleeper_injuries = injuries_provider.parse_sleeper_injuries(
                players_raw,
                parse_datetime(meta.get("created_at")) if meta.get("created_at") else fallback_time,
            )
            injuries_list.extend(record.model_dump(mode="json") for record in sleeper_injuries)

        projection_records: list[ProviderProjection] = []
        for filename in copied:
            if not (filename.startswith("projections_") and filename.endswith(".json")):
                continue
            provider = filename[len("projections_") : -len(".json")]
            source_key = f"projections_{provider}"
            fetched_at, source_week = _source_meta(meta, source_key, fallback_time)
            payload = load_optional(filename)
            parsed_records = normalize_projections_payload(provider, payload, week, fetched_at)
            if source_week is not None:
                parsed_records = [
                    record.model_copy(
                        update={
                            "week": source_week,
                            "fetched_at": fetched_at,
                        }
                    )
                    for record in parsed_records
                ]
            eligible_count = 0
            last_reason: str | None = None
            for record in parsed_records:
                eligible, reason = projection_eligible(record, league)
                if eligible:
                    eligible_count += 1
                    projection_records.append(record)
                else:
                    last_reason = reason
            if eligible_count == 0:
                existing = source_files.get(source_key)
                if existing is not None:
                    source_files[source_key] = existing.model_copy(
                        update={
                            "status": "ineligible_scoring",
                            "reason": last_reason or "ineligible_scoring",
                        }
                    )
        eligible_providers = sorted({record.provider for record in projection_records})
        if len(eligible_providers) < self.policy.freshness.min_projection_sources:
            blocked.append("insufficient_projection_sources")
            for provider in sorted(
                {
                    filename[len("projections_") : -len(".json")]
                    for filename in copied
                    if filename.startswith("projections_") and filename.endswith(".json")
                }
            ):
                source_key = f"projections_{provider}"
                if source_key not in source_files:
                    blocked.append(f"missing_or_inelastic_projection_source:{provider}")

        player_stats: dict[str, dict[str, float]] = {}
        actual_points: dict[str, float] = {}
        if isinstance(actuals_raw, dict):
            raw_players_actual = (
                actuals_raw.get("players") if "players" in actuals_raw else actuals_raw
            )
            if isinstance(raw_players_actual, dict):
                from ffkb.domain.scoring import score_stat_line

                for player_id, value in raw_players_actual.items():
                    if isinstance(value, dict):
                        stats = {
                            str(k): float(v)
                            for k, v in value.items()
                            if isinstance(v, (int, float)) and not isinstance(v, bool)
                        }
                        player_stats[str(player_id)] = stats
                        actual_points[str(player_id)] = score_stat_line(stats, league)
                    elif isinstance(value, (int, float)) and not isinstance(value, bool):
                        actual_points[str(player_id)] = float(value)

        complete = not blocked
        if "insufficient_projection_sources" in blocked:
            complete = False
        manifest = SnapshotManifest(
            snapshot_id=snapshot_id,
            season=season,
            week=week,
            created_at=parse_datetime(meta.get("created_at"))
            if meta.get("created_at")
            else datetime.now(UTC),
            league=league,
            source_files=source_files,
            complete=complete,
            blocked_reasons=blocked,
        )
        snapshot = Snapshot(
            manifest=manifest,
            players=players,
            rosters=rosters,
            matchups=matchups,
            schedule=schedule_games,
            kickoffs=kickoffs,
            bye_teams=bye_teams,
            injuries=injuries_list,
            news=[dict(item) for item in news_raw] if isinstance(news_raw, list) else [],
            projections=projection_records,
            state_week=state_week,
            state_season=int((state_raw or {}).get("season") or season or 0),
            player_stats=player_stats,
            actual_points=actual_points,
            bookmaker_lines=bookmaker_lines,
            team_stats=team_stats_rows,
            weather=weather_forecasts,
            user_roster_id=self.policy.league.user_roster_id,
        )
        self._write_snapshot(snapshot)
        return manifest

    def ingest(
        self,
        season: int,
        week: int,
        as_of: datetime | None,
        http: HttpClient,
    ) -> SnapshotManifest:
        now = datetime.now(UTC)
        league_id = self.policy.league.league_id
        snapshot_id = f"{season}-w{week}-{now:%Y%m%dT%H%M%SZ}"
        raw_dir = self.raw_dir(snapshot_id)
        raw_dir.mkdir(parents=True, exist_ok=True)
        results: dict[str, SourceResult] = {}
        results["sleeper_state"] = sleeper_provider.fetch_state(http)
        results["sleeper_league"] = sleeper_provider.fetch_league(http, league_id)
        results["sleeper_players"] = sleeper_provider.fetch_players(http)
        results["sleeper_rosters"] = sleeper_provider.fetch_rosters(http, league_id)
        results["sleeper_matchups"] = sleeper_provider.fetch_matchups(http, league_id, week)
        results["schedule"] = schedule_provider.fetch_nflverse_schedule(http, season, week)
        schedule_payload = results["schedule"].payload
        schedule_games = schedule_payload.get("games") if isinstance(schedule_payload, dict) else []
        results["weather"] = weather_provider.fetch_weather(
            http, season, week, list(schedule_games or [])
        )
        results["injuries"] = injuries_provider.fetch_espn_injuries(http)
        results.update(bookmakers_provider.fetch_all_bookmakers(http, season, week))
        results["team_stats"] = team_stats_provider.fetch_nflverse_team_stats(http, season, week)
        results["projections_sleeper"] = sleeper_provider.fetch_weekly_projections(
            http, season, week
        )
        results["projections_fantasypros"] = projections_provider.fetch_fantasypros_weekly(
            http, season, week
        )
        results["projections_rotoballer"] = projections_provider.fetch_rotoballer(http)
        results["projections_rotowire"] = projections_provider.fetch_rotowire_weekly(http, week)
        results["projections_firefantasy"] = projections_provider.fetch_firefantasy(http)
        file_names = {
            "sleeper_state": "state.json",
            "sleeper_league": "league.json",
            "sleeper_players": "players.json",
            "sleeper_rosters": "rosters.json",
            "sleeper_matchups": "matchups.json",
            "schedule": "schedule.json",
            "injuries": "injuries.json",
            "bookmakers_actionnetwork": "bookmakers_actionnetwork.json",
            "bookmakers_espn": "bookmakers_espn.json",
            "bookmakers_odds_api": "bookmakers_odds_api.json",
            "bookmakers_bovada": "bookmakers_bovada.json",
            "team_stats": "team_stats.json",
            "weather": "weather.json",
            "projections_sleeper": "projections_sleeper.json",
            "projections_fantasypros": "projections_fantasypros.json",
            "projections_rotoballer": "projections_rotoballer.json",
            "projections_rotowire": "projections_rotowire.json",
            "projections_firefantasy": "projections_firefantasy.json",
        }
        meta_sources: dict[str, Any] = {}
        failed_sources: list[str] = []
        for source, result in results.items():
            filename = file_names[source]
            meta_sources[source] = {
                "fetched_at": result.fetched_at.isoformat(),
                "source_week": result.source_week,
                "url": result.url,
                "status": result.status,
                "reason": result.reason,
            }
            if result.status != "ok" or result.payload is None:
                if source.startswith("bookmakers_"):
                    (raw_dir / filename).write_text(
                        encode_json(
                            {
                                "status": "error",
                                "reason": result.reason,
                                "lines": [],
                            }
                        )
                    )
                elif source == "team_stats":
                    (raw_dir / filename).write_text(
                        encode_json(
                            {
                                "status": "error",
                                "reason": result.reason,
                                "rows": [],
                            }
                        )
                    )
                elif source == "weather":
                    (raw_dir / filename).write_text(
                        encode_json(
                            {
                                "status": "error",
                                "reason": result.reason,
                                "forecasts": [],
                            }
                        )
                    )
                else:
                    failed_sources.append(f"{source}:{result.reason}")
                continue
            if source == "injuries":
                payload: Any = result.payload
                fetched_at = parse_datetime(meta_sources[source]["fetched_at"])
                records = injuries_provider.parse_espn_injuries(payload, fetched_at)
                if results["sleeper_players"].payload is not None:
                    records.extend(
                        injuries_provider.parse_sleeper_injuries(
                            results["sleeper_players"].payload, fetched_at
                        )
                    )
                (raw_dir / filename).write_text(
                    encode_json([record.model_dump(mode="json") for record in records])
                )
            elif (
                source.startswith("projections_")
                and isinstance(result.payload, dict)
                and "players" in result.payload
            ):
                players_rows = result.payload.get("players") or []
                (raw_dir / filename).write_text(
                    encode_json(
                        [
                            {
                                **row,
                                "week": result.payload.get("week", week),
                                "fetched_at": result.fetched_at.isoformat(),
                            }
                            for row in players_rows
                        ]
                    )
                )
            else:
                (raw_dir / filename).write_text(encode_json(result.payload))
        state_payload = results["sleeper_state"].payload
        actual_week = (
            int(state_payload["week"])
            if isinstance(state_payload, dict) and state_payload.get("week") is not None
            else week
        )
        meta = {
            "season": season,
            "week": week,
            "created_at": now.isoformat(),
            "sources": meta_sources,
            "failed_sources": failed_sources,
        }
        (raw_dir / "meta.json").write_text(encode_json(meta))
        manifest = self.import_dir(raw_dir, snapshot_id)
        reasons = list(manifest.blocked_reasons)
        if actual_week != week:
            reasons.append(f"stale_week:state={actual_week}:requested={week}")
        if failed_sources:
            reasons.extend(f"source_error:{item}" for item in failed_sources)
        if reasons != manifest.blocked_reasons:
            snapshot = self.load(snapshot_id)
            manifest = manifest.model_copy(update={"complete": False, "blocked_reasons": reasons})
            snapshot = snapshot.model_copy(update={"manifest": manifest})
            self._write_snapshot(snapshot)
        current_path = self.root / "data" / "current.json"
        current_payload: dict[str, Any] = {}
        if current_path.exists():
            try:
                loaded = _read_json(current_path)
                if isinstance(loaded, dict):
                    current_payload = loaded
            except json.JSONDecodeError:
                current_payload = {}
        by_season = current_payload.get("by_season")
        if not isinstance(by_season, dict):
            by_season = {}
        by_season[str(season)] = {
            "snapshot_id": snapshot_id,
            "week": week,
            "updated_at": now.isoformat(),
        }
        current_path.parent.mkdir(parents=True, exist_ok=True)
        current_path.write_text(
            encode_json(
                {
                    "season": season,
                    "week": week,
                    "snapshot_id": snapshot_id,
                    "by_season": by_season,
                }
            )
        )
        return manifest
