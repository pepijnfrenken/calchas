from __future__ import annotations

import csv
import io
from typing import Literal

from pydantic import BaseModel, ConfigDict

from ffkb.domain.field_results import (
    FieldResultReplay,
    FieldResultReplayResult,
    PlayoffGame,
    PlayoffRoundResult,
    replay_field_results,
)
from ffkb.domain.playoff_field import PLAYOFF_ROUNDS, PlayoffField, PlayoffTeam

NflRound = Literal["wild_card", "divisional", "conference", "big_game"]
POSTSEASON_TYPES: dict[str, tuple[NflRound, int]] = {
    "WC": ("wild_card", 19),
    "DIV": ("divisional", 20),
    "CON": ("conference", 21),
    "SB": ("big_game", 22),
}
SCHEDULE_COLUMNS = (
    "game_id",
    "season",
    "game_type",
    "week",
    "away_team",
    "home_team",
    "away_score",
    "home_score",
    "gameday",
    "location",
)
TEAMS_COLUMNS = ("team_abbr", "team_conf")
STANDINGS_COLUMNS = ("season", "conf", "team", "seed", "playoff")


def _validate_season(season: int) -> None:
    if isinstance(season, bool) or not isinstance(season, int) or season <= 0:
        raise ValueError("season must be a positive integer")


class NflScheduleGame(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    game_id: str
    round: NflRound
    week: int
    away: str
    home: str
    away_score: int | None
    home_score: int | None

    @property
    def winner(self) -> str | None:
        if self.away_score is None or self.home_score is None or self.away_score == self.home_score:
            return None
        return self.away if self.away_score > self.home_score else self.home


class NflFieldReplayBuild(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    field: PlayoffField
    rounds: tuple[PlayoffRoundResult, ...]
    pending_game_ids: tuple[str, ...]
    pending_reasons: tuple[str, ...]
    replay: FieldResultReplayResult | None


def _rows(text: str, required: tuple[str, ...], label: str) -> list[dict[str, str]]:
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        columns = reader.fieldnames
        if columns is None:
            raise ValueError(f"{label} CSV is missing a header")
        if "actual_points" in columns:
            raise ValueError(f"{label} CSV must not contain actual_points")
        missing = [column for column in required if column not in columns]
        if missing:
            raise ValueError(f"{label} CSV missing required columns: {', '.join(missing)}")
        if len(columns) != len(set(columns)):
            raise ValueError(f"{label} CSV has duplicate column names")
        return list(reader)
    except csv.Error as exc:
        raise ValueError(f"malformed {label} CSV: {exc}") from exc


def _integer(value: str, label: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be an integer") from exc


def parse_nfl_schedule(csv_text: str, season: int) -> tuple[NflScheduleGame, ...]:
    _validate_season(season)
    rows = _rows(csv_text, SCHEDULE_COLUMNS, "schedule")
    games: list[NflScheduleGame] = []
    ids: set[str] = set()
    for row in rows:
        row_season = _integer(row["season"], "season")
        if row_season != season:
            continue
        game_type = row["game_type"].strip()
        if game_type in ("REG", "PRE"):
            continue
        if game_type not in POSTSEASON_TYPES:
            raise ValueError(f"unknown postseason game_type {game_type!r}")
        game_id = row["game_id"].strip()
        if not game_id:
            raise ValueError("game_id must not be empty")
        if game_id in ids:
            raise ValueError(f"duplicate game_id {game_id}")
        ids.add(game_id)
        round_name, expected_week = POSTSEASON_TYPES[game_type]
        week = _integer(row["week"], f"week for {game_id}")
        if season >= 2021 and week != expected_week:
            raise ValueError(
                f"{game_type} game {game_id} must have week {expected_week}, got {week}"
            )
        away = row["away_team"].strip()
        home = row["home_team"].strip()
        if not away or not home:
            raise ValueError(f"game {game_id} must have away_team and home_team")
        if row["gameday"].strip() == "" or row["location"].strip() == "":
            raise ValueError(f"game {game_id} must have gameday and location")
        scores: list[int | None] = []
        for column in ("away_score", "home_score"):
            value = row[column].strip()
            score = None if value == "" else _integer(value, f"{column} for {game_id}")
            if score is not None and score < 0:
                raise ValueError(f"{column} for {game_id} must not be negative")
            scores.append(score)
        games.append(
            NflScheduleGame(
                game_id=game_id,
                round=round_name,
                week=week,
                away=away,
                home=home,
                away_score=scores[0],
                home_score=scores[1],
            )
        )
    return tuple(games)


def build_nfl_field(teams_csv: str, standings_csv: str, season: int) -> PlayoffField:
    _validate_season(season)
    team_rows = _rows(teams_csv, TEAMS_COLUMNS, "teams")
    teams: dict[str, str] = {}
    for row in team_rows:
        team = row["team_abbr"].strip()
        conference = row["team_conf"].strip()
        if not team:
            raise ValueError("team_abbr must not be empty")
        if conference not in ("AFC", "NFC"):
            raise ValueError(f"team_conf must be AFC or NFC for {team}")
        if team in teams:
            raise ValueError(f"duplicate team code {team}")
        teams[team] = conference

    standings_rows = _rows(standings_csv, STANDINGS_COLUMNS, "standings")
    selected: list[PlayoffTeam] = []
    conf_by_team: dict[str, str] = {}
    for row in standings_rows:
        if _integer(row["season"], "season") != season:
            continue
        seed_value = row["seed"].strip()
        if not seed_value:
            if row["playoff"].strip():
                raise ValueError(f"integer seed is required for playoff team {row['team']}")
            continue
        team = row["team"].strip()
        conference = row["conf"].strip()
        if team not in teams:
            raise ValueError(f"unknown team code {team}")
        if conference not in ("AFC", "NFC"):
            raise ValueError(f"standings conf must be AFC or NFC for {team}")
        if teams[team] != conference:
            raise ValueError(
                f"conference mismatch for {team}: teams={teams[team]}, standings={conference}"
            )
        seed = _integer(seed_value, f"integer seed for {team}")
        if not 1 <= seed <= 7:
            raise ValueError(f"seed for {team} must be 1-7")
        if team in conf_by_team:
            raise ValueError(f"duplicate playoff team {team}")
        conf_by_team[team] = conference
        selected.append(PlayoffTeam(team=team, seed=seed))
    afc = tuple(
        sorted(
            (entry for entry in selected if conf_by_team[entry.team] == "AFC"), key=lambda x: x.seed
        )
    )
    nfc = tuple(
        sorted(
            (entry for entry in selected if conf_by_team[entry.team] == "NFC"), key=lambda x: x.seed
        )
    )
    return PlayoffField(afc=afc, nfc=nfc)


def build_nfl_field_replay(
    schedule_csv: str,
    teams_csv: str,
    standings_csv: str,
    season: int,
) -> NflFieldReplayBuild:
    _validate_season(season)
    field = build_nfl_field(teams_csv, standings_csv, season)
    games = parse_nfl_schedule(schedule_csv, season)
    conference = {
        entry.team: label
        for label, entries in (("AFC", field.afc), ("NFC", field.nfc))
        for entry in entries
    }
    by_round = {
        round_name: [game for game in games if game.round == round_name]
        for round_name in PLAYOFF_ROUNDS
    }
    eliminated: set[str] = set()
    built_rounds: list[PlayoffRoundResult] = []
    pending_ids: list[str] = []
    pending_reasons: list[str] = []

    for round_name in PLAYOFF_ROUNDS:
        round_games = by_round[round_name]
        eligible = field.round_teams(round_name, eliminated)
        expected = len(eligible) // 2
        if len(round_games) > expected:
            raise ValueError(f"round {round_name} needs {expected} games, got {len(round_games)}")
        missing_games = len(round_games) < expected
        used: set[str] = set()
        results: list[PlayoffGame] = []
        round_losers: list[str] = []
        unresolved: list[NflScheduleGame] = []
        for game in round_games:
            if game.away == game.home:
                raise ValueError(f"round {round_name} game {game.game_id} has identical teams")
            if game.away not in conference or game.home not in conference:
                unknown = sorted({game.away, game.home} - conference.keys())
                raise ValueError(f"unknown or ineligible team code(s): {', '.join(unknown)}")
            if round_name == "big_game":
                if conference[game.away] == conference[game.home]:
                    raise ValueError("round big_game must pair one AFC and one NFC team")
            elif conference[game.away] != conference[game.home]:
                raise ValueError(f"round {round_name} must pair teams from the same conference")
            if game.away not in eligible or game.home not in eligible:
                raise ValueError(f"round {round_name} includes ineligible team in {game.game_id}")
            if game.away in used or game.home in used:
                raise ValueError(f"round {round_name} team plays more than once")
            used.update((game.away, game.home))
            if game.winner is None:
                unresolved.append(game)
                continue
            loser = game.home if game.winner == game.away else game.away
            round_losers.append(loser)
            results.append(PlayoffGame(away=game.away, home=game.home, winner=game.winner))
        if missing_games:
            pending_reasons.append(
                f"{round_name}: expected {expected} games, found {len(round_games)}"
            )
            if unresolved:
                pending_ids.extend(game.game_id for game in unresolved)
                pending_reasons.extend(
                    f"{game.game_id}: score is pending"
                    if game.away_score is None or game.home_score is None
                    else f"{game.game_id}: tied score has no winner"
                    for game in unresolved
                )
            break
        if used != eligible:
            raise ValueError(
                f"round {round_name} games do not cover every eligible team exactly once"
            )
        if unresolved:
            pending_ids.extend(game.game_id for game in unresolved)
            pending_reasons.extend(
                f"{game.game_id}: score is pending"
                if game.away_score is None or game.home_score is None
                else f"{game.game_id}: tied score has no winner"
                for game in unresolved
            )
            break
        if len(results) != expected or len(round_losers) != expected:
            raise ValueError(f"round {round_name} does not have exactly {expected} decided games")
        built_rounds.append(PlayoffRoundResult(round=round_name, games=tuple(results)))
        eliminated.update(round_losers)

    replay_result = None
    if len(built_rounds) == len(PLAYOFF_ROUNDS):
        replay_result = replay_field_results(
            FieldResultReplay(field=field, rounds=tuple(built_rounds))
        )
    return NflFieldReplayBuild(
        field=field,
        rounds=tuple(built_rounds),
        pending_game_ids=tuple(pending_ids),
        pending_reasons=tuple(pending_reasons),
        replay=replay_result,
    )
