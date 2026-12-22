from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any

import httpx

from ffkb.domain.identity import PlayerResolver
from ffkb.domain.models import LeagueRules, Player, UnresolvedPlayer
from ffkb.domain.scoring import score_stat_line
from ffkb.ingest.snapshot import normalize_league, normalize_players, scoring_note_for_rules

ROOT = Path(__file__).resolve().parents[1]
SEASON = 2026
HISTORY_WEEKS = (1, 2, 3, 4, 5, 6, 7, 8)
EVALUATION_WEEKS = (5, 7, 8)
FIRE_WEEKS = frozenset({5, 6, 7, 8})
STATS_URL = "https://api.sleeper.app/v1/stats/nfl/regular/{season}/{week}"
FF_POSITION_FILES = (
    ("QB", "QB"),
    ("RB", "RB"),
    ("WR", "WR"),
    ("TE", "TE"),
    ("K", "K"),
    ("DST", "DEF"),
)
STATUS_SOURCES = {
    7: "scratch/trade-2026-10-25/players_FRESH.json",
    8: "data/wk8-sun-2026-11-01/players.json",
}
WEEK_TIMESTAMPS = {
    5: {
        "base": "2026-10-06T12:00:00+00:00",
        "sleeper": "2026-10-06T12:00:00+00:00",
        "actuals": "2026-10-13T12:00:00+00:00",
    },
    7: {
        "base": "2026-10-26T12:00:00+00:00",
        "sleeper": "2026-10-21T12:00:00+00:00",
        "actuals": "2026-10-27T12:00:00+00:00",
    },
    8: {
        "base": "2026-11-01T12:00:00+00:00",
        "sleeper": "2026-10-29T12:00:00+00:00",
        "actuals": "2026-11-03T12:00:00+00:00",
    },
}


def read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n")


def reset_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def resolve_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def scoring_stats(raw: Any, rules: LeagueRules) -> dict[str, float]:
    if not isinstance(raw, dict):
        return {}
    stats: dict[str, float] = {}
    for key, value in raw.items():
        name = str(key)
        if name not in rules.scoring_settings:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        number = float(value)
        if number == 0.0:
            continue
        stats[name] = number
    return stats


def load_actuals(weeks: tuple[int, ...], cache_path: Path | None) -> dict[int, dict[str, Any]]:
    cache: dict[str, Any] = {}
    if cache_path is not None and cache_path.exists():
        loaded = read_json(cache_path)
        if isinstance(loaded, dict):
            cache = {str(key): value for key, value in loaded.items()}
    missing = [week for week in weeks if str(week) not in cache]
    if missing:
        with httpx.Client(timeout=60.0) as client:
            for week in missing:
                response = client.get(STATS_URL.format(season=SEASON, week=week))
                response.raise_for_status()
                cache[str(week)] = response.json()
        if cache_path is not None:
            write_json(cache_path, cache)
    return {week: cache[str(week)] for week in weeks}


def weekly_actuals(
    raw_by_week: dict[int, dict[str, Any]],
    rules: LeagueRules,
) -> dict[int, dict[str, dict[str, float]]]:
    result: dict[int, dict[str, dict[str, float]]] = {}
    for week, payload in raw_by_week.items():
        week_map: dict[str, dict[str, float]] = {}
        if isinstance(payload, dict):
            for player_id, raw in payload.items():
                if not isinstance(raw, dict):
                    continue
                stats = scoring_stats(raw, rules)
                if not stats and not raw.get("gp"):
                    continue
                week_map[str(player_id)] = stats
        result[week] = week_map
    return result


def flatten_sleeper_payloads(payloads: list[Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for payload in payloads:
        if isinstance(payload, list):
            rows.extend(item for item in payload if isinstance(item, dict))
        elif isinstance(payload, dict):
            if isinstance(payload.get("players"), list):
                rows.extend(item for item in payload["players"] if isinstance(item, dict))
                continue
            for value in payload.values():
                if isinstance(value, list):
                    rows.extend(item for item in value if isinstance(item, dict))
    return rows


def sleeper_projection_rows(archive: Path, week: int) -> list[dict[str, Any]]:
    if week == 1:
        payloads = [read_json(archive / "week1-2026/gameday-20260913/projections_w1.json")]
    elif week == 2:
        payloads = [read_json(archive / "week2-2026/gameday-20260919/projections_w2.json")]
    elif week == 3:
        payloads = [read_json(archive / "week3-2026/data/sleeper_proj_w3.json")]
    elif week == 4:
        payloads = [read_json(archive / "data/snapshot-2026-10-02/projections_w4.json")]
    elif week == 5:
        payloads = [read_json(archive / "data/snapshot-2026-10-06/projections_w5.json")]
    elif week == 6:
        payload = read_json(archive / "data/proj-2026-10-13.json")
        week_rows = payload.get(str(week)) or {}
        return [
            {"player_id": str(player_id), "stats": stats}
            for player_id, stats in week_rows.items()
            if isinstance(stats, dict)
        ]
    elif week == 7:
        payloads = [read_json(archive / "data/live-w7/projections-w7.json")]
    elif week == 8:
        payloads = [
            read_json(archive / f"data/wk8-sun-2026-11-01/proj_{position}.json")
            for position in ("QB", "RB", "WR", "TE", "K", "DEF")
        ]
    else:
        raise ValueError(f"unsupported week: {week}")
    return flatten_sleeper_payloads(payloads)


def sleeper_records(
    rows: list[dict[str, Any]],
    players: dict[str, Player],
    rules: LeagueRules,
    week: int,
) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for row in rows:
        raw_id = row.get("player_id") or row.get("id")
        if raw_id is None:
            continue
        player_id = str(raw_id)
        if player_id in records:
            continue
        row_week = row.get("week")
        if row_week is not None and int(row_week) != week:
            continue
        player = players.get(player_id)
        if player is None:
            continue
        stats = scoring_stats(row.get("stats"), rules)
        if not stats:
            continue
        records[player_id] = {
            "player": player,
            "stats": stats,
            "points": round(score_stat_line(stats, rules), 4),
        }
    return records


def firefantasy_source(
    archive: Path,
    week: int,
    resolver: PlayerResolver,
) -> tuple[dict[str, dict[str, Any]], str]:
    directory = archive / "data" / "firefantasy" / f"2026-w{week:02d}"
    rows: list[dict[str, Any]] = []
    fetched_at = ""
    for filename, position in FF_POSITION_FILES:
        payload = read_json(directory / f"{filename}.json")
        scoring = payload.get("scoring")
        if scoring is not None and str(scoring).upper() != "PPR":
            raise ValueError(f"firefantasy scoring is not PPR: {scoring}")
        payload_week = payload.get("week")
        if payload_week is not None and int(payload_week) != week:
            raise ValueError(f"firefantasy week mismatch: {payload_week} != {week}")
        raw_fetched = payload.get("fetched_at")
        if isinstance(raw_fetched, str) and raw_fetched:
            fetched_at = raw_fetched
        for row in payload.get("rows") or []:
            if isinstance(row, dict):
                rows.append({**row, "_position": position})
    records: dict[str, dict[str, Any]] = {}
    for row in rows:
        resolved = resolver.resolve(
            "firefantasy",
            {
                "provider_id": row.get("key"),
                "name": row.get("name"),
                "team": row.get("team"),
                "position": row.get("_position"),
            },
        )
        if isinstance(resolved, UnresolvedPlayer):
            continue
        points_raw = row.get("avgPoints")
        if isinstance(points_raw, bool) or not isinstance(points_raw, (int, float)):
            continue
        records.setdefault(
            resolved.player_id,
            {"player": resolved, "points": round(float(points_raw), 4)},
        )
    return records, fetched_at


def build_history(
    archive: Path,
    players: dict[str, Player],
    resolver: PlayerResolver,
    rules: LeagueRules,
    actuals_by_week: dict[int, dict[str, dict[str, float]]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for week in HISTORY_WEEKS:
        sleeper = sleeper_records(sleeper_projection_rows(archive, week), players, rules, week)
        fire, _fetched_at = (
            firefantasy_source(archive, week, resolver) if week in FIRE_WEEKS else ({}, "")
        )
        actual_week = actuals_by_week.get(week, {})
        for player_id in sorted(set(sleeper) | set(fire)):
            if player_id not in actual_week:
                continue
            player = players.get(player_id)
            if player is None:
                continue
            source_means: dict[str, float] = {}
            if player_id in sleeper:
                source_means["sleeper"] = sleeper[player_id]["points"]
            if player_id in fire:
                source_means["firefantasy"] = fire[player_id]["points"]
            if not source_means:
                continue
            mu = round(sum(source_means.values()) / len(source_means), 4)
            actual = round(score_stat_line(actual_week[player_id], rules), 4)
            rows.append(
                {
                    "season": SEASON,
                    "week": week,
                    "player_id": player_id,
                    "name": player.name,
                    "position": player.position,
                    "team": player.team,
                    "mu": mu,
                    "actual": actual,
                    "source_means": source_means,
                }
            )
    return rows


def week_inputs(archive: Path, week: int) -> dict[str, Path]:
    if week == 5:
        base = archive / "data" / "snapshot-2026-10-06"
        matchups = base / "matchups_w5.json"
    elif week == 7:
        base = archive / "data" / "pull-2026-10-26"
        matchups = base / "matchups_w7.json"
    elif week == 8:
        base = archive / "data" / "wk8-sun-2026-11-01"
        matchups = base / "matchups.json"
    else:
        raise ValueError(f"unsupported week: {week}")
    return {
        "state": base / "state.json",
        "league": base / "league.json",
        "rosters": base / "rosters.json",
        "matchups": matchups,
    }


def build_schedule(archive: Path, week: int) -> dict[str, Any]:
    raw = read_json(archive / "data" / "pull-2026-10-26" / "schedule.json")
    games_raw = raw if isinstance(raw, list) else raw.get("games") if isinstance(raw, dict) else []
    games_raw = [game for game in games_raw or [] if isinstance(game, dict)]
    all_teams = {str(game.get("home")) for game in games_raw if game.get("home")} | {
        str(game.get("away")) for game in games_raw if game.get("away")
    }
    playing = {
        str(game.get("home"))
        for game in games_raw
        if game.get("home") and int(game.get("week") or 0) == week
    } | {
        str(game.get("away"))
        for game in games_raw
        if game.get("away") and int(game.get("week") or 0) == week
    }
    games: list[dict[str, Any]] = []
    for game in games_raw:
        if int(game.get("week") or 0) != week:
            continue
        home = game.get("home")
        away = game.get("away")
        if not home or not away:
            continue
        games.append(
            {
                "game_id": str(game.get("game_id")) if game.get("game_id") is not None else None,
                "week": week,
                "gameday": game.get("date") or game.get("gameday"),
                "home": str(home),
                "away": str(away),
                "status": "scheduled",
            }
        )
    return {"games": games, "bye_teams": sorted(all_teams - playing)}


def build_snapshot(
    archive: Path,
    out_dir: Path,
    week: int,
    players: dict[str, Player],
    resolver: PlayerResolver,
    rules: LeagueRules,
    actuals_by_week: dict[int, dict[str, dict[str, float]]],
) -> None:
    inputs = week_inputs(archive, week)
    state_raw = read_json(inputs["state"])
    league_raw = read_json(inputs["league"])
    rosters_raw = read_json(inputs["rosters"])
    matchups_raw = read_json(inputs["matchups"])
    timestamps = WEEK_TIMESTAMPS[week]
    base_fetched = timestamps["base"]
    sleeper_fetched = timestamps["sleeper"]
    actuals_fetched = timestamps["actuals"]
    roster_ids: set[str] = set()
    for collection in (rosters_raw, matchups_raw):
        for item in collection or []:
            if not isinstance(item, dict):
                continue
            for key in ("players", "starters"):
                roster_ids.update(str(pid) for pid in item.get(key) or [])
    sleeper = sleeper_records(
        sleeper_projection_rows(archive, week),
        players,
        rules,
        week,
    )
    fire, fire_fetched = firefantasy_source(archive, week, resolver)
    needed = roster_ids | set(sleeper) | set(fire)
    player_ids = sorted(pid for pid in needed if pid in players)
    status_raw = read_json(archive / STATUS_SOURCES[week]) if week in STATUS_SOURCES else {}
    players_payload = {}
    for pid in player_ids:
        raw_status = status_raw.get(pid) if isinstance(status_raw, dict) else None
        entry: dict[str, Any] = {
            "full_name": players[pid].name,
            "position": players[pid].position,
            "team": players[pid].team,
            "status": "Active",
        }
        if isinstance(raw_status, dict):
            if raw_status.get("status") is not None:
                entry["status"] = raw_status["status"]
            if raw_status.get("injury_status") is not None:
                entry["injury_status"] = raw_status["injury_status"]
        players_payload[pid] = entry
    matchups_payload: list[dict[str, Any]] = []
    for item in matchups_raw or []:
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        entry["week"] = week
        matchups_payload.append(entry)
    sleeper_rows = [
        {
            "provider_id": pid,
            "name": sleeper[pid]["player"].name,
            "team": sleeper[pid]["player"].team,
            "position": sleeper[pid]["player"].position,
            "week": week,
            "stats": sleeper[pid]["stats"],
        }
        for pid in sorted(sleeper)
        if pid in players_payload
    ]
    fire_rows = [
        {
            "provider_id": pid,
            "name": fire[pid]["player"].name,
            "team": fire[pid]["player"].team,
            "position": fire[pid]["player"].position,
            "week": week,
            "points": fire[pid]["points"],
            "scoring_note": scoring_note_for_rules(rules),
        }
        for pid in sorted(fire)
        if pid in players_payload
    ]
    actual_week = actuals_by_week.get(week, {})
    actuals_payload = {
        "players": {pid: actual_week[pid] for pid in player_ids if pid in actual_week}
    }
    sources = {
        "sleeper_state": {"fetched_at": base_fetched, "source_week": None},
        "sleeper_league": {"fetched_at": base_fetched, "source_week": None},
        "sleeper_players": {"fetched_at": base_fetched, "source_week": None},
        "sleeper_rosters": {"fetched_at": base_fetched, "source_week": None},
        "sleeper_matchups": {"fetched_at": base_fetched, "source_week": week},
        "schedule": {"fetched_at": base_fetched, "source_week": week},
        "injuries": {"fetched_at": base_fetched, "source_week": None},
        "actuals": {"fetched_at": actuals_fetched, "source_week": week},
        "projections_sleeper": {"fetched_at": sleeper_fetched, "source_week": week},
        "projections_firefantasy": {"fetched_at": fire_fetched, "source_week": week},
    }
    meta = {
        "season": SEASON,
        "week": week,
        "created_at": fire_fetched or sleeper_fetched,
        "sources": sources,
    }
    reset_dir(out_dir)
    write_json(out_dir / "state.json", state_raw)
    write_json(out_dir / "league.json", league_raw)
    write_json(out_dir / "players.json", players_payload)
    write_json(out_dir / "rosters.json", rosters_raw)
    write_json(out_dir / "matchups.json", matchups_payload)
    write_json(out_dir / "schedule.json", build_schedule(archive, week))
    write_json(out_dir / "injuries.json", [])
    write_json(out_dir / "actuals.json", actuals_payload)
    write_json(out_dir / "projections_sleeper.json", sleeper_rows)
    write_json(out_dir / "projections_firefantasy.json", fire_rows)
    write_json(out_dir / "meta.json", meta)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", default="archive")
    parser.add_argument("--out", default="tests/fixtures/backtest_real")
    parser.add_argument("--actuals-cache", default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    archive = resolve_path(args.archive)
    out = resolve_path(args.out)
    cache_path = resolve_path(args.actuals_cache) if args.actuals_cache else None
    raw_league = read_json(week_inputs(archive, EVALUATION_WEEKS[0])["league"])
    rules = normalize_league(raw_league)
    if abs(rules.scoring_settings.get("rec", 0.0) - 1.0) > 1e-9:
        raise ValueError("firefantasy PPR projection requires league rec scoring 1.0")
    for week in EVALUATION_WEEKS[1:]:
        other = normalize_league(read_json(week_inputs(archive, week)["league"]))
        if other.scoring_settings != rules.scoring_settings:
            raise ValueError(f"league scoring mismatch for week {week}")
    master_raw = read_json(archive / "data" / "wk8-sun-2026-11-01" / "players.json")
    players = normalize_players(master_raw, {})
    resolver = PlayerResolver(players.values())
    raw_actuals = load_actuals(HISTORY_WEEKS, cache_path)
    actuals_by_week = weekly_actuals(raw_actuals, rules)
    history = build_history(archive, players, resolver, rules, actuals_by_week)
    reset_dir(out)
    for week in EVALUATION_WEEKS:
        build_snapshot(
            archive,
            out / "snapshots" / f"week{week}",
            week,
            players,
            resolver,
            rules,
            actuals_by_week,
        )
    write_json(
        out / "dataset.json",
        {
            "evaluation_weeks": list(EVALUATION_WEEKS),
            "seasons": [SEASON],
            "scoring_settings": rules.scoring_settings,
            "history": history,
            "snapshots": {str(week): f"snapshots/week{week}" for week in EVALUATION_WEEKS},
        },
    )
    print(f"history_rows={len(history)} snapshots={len(EVALUATION_WEEKS)}")


if __name__ == "__main__":
    main()
