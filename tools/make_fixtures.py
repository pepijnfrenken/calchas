from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from ffkb.domain.lineup import legal_lineups
from ffkb.domain.models import LeagueRules, Player
from ffkb.domain.scoring import score_stat_line
from ffkb.ingest.snapshot import (
    normalize_league,
    normalize_players,
    scoring_note_for_rules,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
RAW_SEED = FIXTURES / "raw_seed"
NFL_TEAMS = [
    "ARI",
    "ATL",
    "BAL",
    "BUF",
    "CAR",
    "CHI",
    "CIN",
    "CLE",
    "DAL",
    "DEN",
    "DET",
    "GB",
    "HOU",
    "IND",
    "JAX",
    "KC",
    "LAC",
    "LAR",
    "LV",
    "MIA",
    "MIN",
    "NE",
    "NO",
    "NYG",
    "NYJ",
    "PHI",
    "PIT",
    "SEA",
    "SF",
    "TB",
    "TEN",
    "WAS",
]


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")


def reset_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def raw_league_payload() -> dict[str, Any]:
    raw = json.loads((FIXTURES / "league.json").read_text())
    raw["season"] = "2026"
    return raw


def rules_from_raw(raw: dict[str, Any]) -> LeagueRules:
    return normalize_league(raw)


def backtest_players() -> tuple[list[dict[str, Any]], dict[int, list[str]]]:
    layout = [
        ("QB", [18.0]),
        ("RB", [13.0, 11.0, 9.0, 8.5, 8.0]),
        ("WR", [12.0, 10.0, 8.5, 8.0]),
        ("TE", [13.0, 8.5]),
        ("K", [7.0]),
        ("DEF", [5.0]),
    ]
    players: list[dict[str, Any]] = []
    rosters: dict[int, list[str]] = {}
    rng = np.random.default_rng(20261216)
    index = 0
    for roster_index in range(8):
        roster_id = roster_index + 1
        roster_ids: list[str] = []
        for position, tiers in layout:
            for depth, tier in enumerate(tiers):
                pid = f"p{index:03d}"
                nfl_team = NFL_TEAMS[(index // 3) % len(NFL_TEAMS)]
                skill = float(tier + rng.normal(0.0, 0.5))
                players.append(
                    {
                        "player_id": pid,
                        "name": f"Player {index:03d}",
                        "team": nfl_team,
                        "position": position,
                        "depth": depth,
                        "skill": skill,
                        "roster_id": roster_id,
                    }
                )
                roster_ids.append(pid)
                index += 1
        rosters[roster_id] = roster_ids
    return players, rosters


def generate_backtest_history(
    players: list[dict[str, Any]],
) -> tuple[
    list[dict[str, Any]],
    dict[tuple[int, int, str], float],
    dict[tuple[int, int, str], float],
]:
    rng = np.random.default_rng(99173)
    sigma_params = {
        "QB": (0.9, 0.35),
        "RB": (0.7, 0.55),
        "WR": (0.75, 0.55),
        "TE": (0.7, 0.55),
        "K": (0.6, 0.35),
        "DEF": (0.8, 0.45),
    }
    rows: list[dict[str, Any]] = []
    mus: dict[tuple[int, int, str], float] = {}
    actuals: dict[tuple[int, int, str], float] = {}
    schedule = [(2024, 1, 10), (2025, 1, 10), (2026, 1, 10)]
    for season, start_week, end_week in schedule:
        for week in range(start_week, end_week + 1):
            for player in players:
                mu = max(0.5, float(player["skill"] + rng.normal(0.0, 0.8)))
                a, b = sigma_params[player["position"]]
                sigma = a * max(mu, 0.1) ** b
                draw = rng.random()
                if draw < 0.12:
                    z = float(rng.normal(3.0, 0.5))
                elif draw < 0.24:
                    z = float(rng.normal(-3.0, 0.5))
                else:
                    z = float(rng.normal(0.0, 0.5))
                actual = round(mu + sigma * z, 4)
                pid = player["player_id"]
                key = (season, week, pid)
                mus[key] = mu
                actuals[key] = actual
                rows.append(
                    {
                        "season": season,
                        "week": week,
                        "player_id": pid,
                        "name": player["name"],
                        "position": player["position"],
                        "team": player["team"],
                        "mu": round(mu, 4),
                        "actual": actual,
                        "source_means": {
                            "sleeper": round(mu, 4),
                            "fantasypros": round(mu, 4),
                        },
                    }
                )
    return rows, mus, actuals


def generate_backtest_dataset(dest: Path) -> None:
    reset_dir(dest)
    league_raw = raw_league_payload()
    league = rules_from_raw(league_raw)
    players, rosters = backtest_players()
    player_by_id = {player["player_id"]: player for player in players}
    history, mus, actuals = generate_backtest_history(players)
    scoring_note = scoring_note_for_rules(league)
    evaluation_weeks = [5, 6, 7, 8]
    snapshot_rel: dict[str, str] = {}
    for week in evaluation_weeks:
        rel = f"snapshots/week{week}"
        snapshot_rel[str(week)] = rel
        snap = dest / rel
        reset_dir(snap)
        write_json(snap / "state.json", {"week": week, "season": "2026", "season_type": "regular"})
        write_json(snap / "league.json", league_raw)
        players_payload = {}
        for player in players:
            pid = player["player_id"]
            players_payload[pid] = {
                "full_name": player["name"],
                "team": player["team"],
                "position": player["position"],
                "status": "Active",
            }
        write_json(snap / "players.json", players_payload)
        rosters_payload: list[dict[str, Any]] = []
        starters_map: dict[int, list[str]] = {}
        for roster_id, player_ids in rosters.items():
            te_ids = [pid for pid in player_ids if player_by_id[pid]["position"] == "TE"]
            starters: list[str] = []
            for pid in player_ids:
                position = player_by_id[pid]["position"]
                if pid == te_ids[0]:
                    continue
                if position == "TE" and pid == te_ids[1]:
                    starters.append(pid)
                    continue
                if position in ("QB", "RB", "WR", "K", "DEF"):
                    starters.append(pid)
            starters = starters[:13]
            starters_map[roster_id] = starters
            rosters_payload.append(
                {
                    "roster_id": roster_id,
                    "owner_id": f"owner{roster_id}",
                    "players": player_ids,
                    "starters": starters,
                    "settings": {
                        "wins": 0,
                        "losses": 0,
                        "ties": 0,
                        "fpts": 0,
                        "fpts_decimal": 0,
                        "waiver_position": roster_id,
                        "waiver_budget_used": 0,
                    },
                }
            )
        write_json(snap / "rosters.json", rosters_payload)
        write_json(snap / "schedule.json", {"games": [], "bye_teams": []})
        write_json(snap / "injuries.json", [])
        sleeper_rows = []
        fantasy_rows = []
        actual_map: dict[str, float] = {}
        for _roster_id, player_ids in rosters.items():
            for pid in player_ids:
                player = player_by_id[pid]
                mu = round(mus[(2026, week, pid)], 4)
                actual = actuals[(2026, week, pid)]
                actual_map[pid] = actual
                deep_bench = (
                    (player["position"] == "RB" and player["depth"] == 4)
                    or (player["position"] == "WR" and player["depth"] == 3)
                    or (player["position"] == "TE" and player["depth"] == 1)
                )
                bias = 8.0 if deep_bench else 0.0
                sleeper_points = round(mu + bias, 4)
                fantasy_points = round(2.0 * mu - sleeper_points, 4)
                base = {
                    "provider_id": pid,
                    "name": player["name"],
                    "team": player["team"],
                    "position": player["position"],
                    "week": week,
                    "scoring_note": scoring_note,
                }
                sleeper_rows.append({**base, "points": sleeper_points})
                fantasy_rows.append({**base, "points": fantasy_points})
        write_json(snap / "projections_sleeper.json", sleeper_rows)
        write_json(snap / "projections_fantasypros.json", fantasy_rows)
        write_json(snap / "actuals.json", {"players": actual_map})
        matchups_payload = []
        for roster_id in range(1, 9):
            starters = starters_map[roster_id]
            player_ids = rosters[roster_id]
            matchups_payload.append(
                {
                    "week": week,
                    "roster_id": roster_id,
                    "matchup_id": (roster_id + 1) // 2,
                    "players": player_ids,
                    "starters": starters,
                    "players_points": {pid: actual_map[pid] for pid in player_ids},
                }
            )
        write_json(snap / "matchups.json", matchups_payload)
        games = []
        day = 11 + (week - 5) * 7
        for index in range(16):
            games.append(
                {
                    "game_id": f"g{week}{index}",
                    "week": week,
                    "gameday": f"2026-10-{day:02d}" if day <= 31 else "2026-11-01",
                    "gametime": "18:00:00",
                    "home": NFL_TEAMS[index * 2],
                    "away": NFL_TEAMS[index * 2 + 1],
                    "status": "scheduled",
                }
            )
        write_json(snap / "schedule.json", {"games": games, "bye_teams": []})
        gameday_dt = datetime(2026, 10, day) if day <= 31 else datetime(2026, 11, 1)
        fetched = (gameday_dt - timedelta(days=2)).strftime("%Y-%m-%dT12:00:00Z")
        sources = {
            "sleeper_state": {"fetched_at": fetched, "source_week": None},
            "sleeper_league": {"fetched_at": fetched, "source_week": None},
            "sleeper_players": {"fetched_at": fetched, "source_week": None},
            "sleeper_rosters": {"fetched_at": fetched, "source_week": None},
            "sleeper_matchups": {"fetched_at": fetched, "source_week": week},
            "schedule": {"fetched_at": fetched, "source_week": week},
            "injuries": {"fetched_at": fetched, "source_week": None},
            "projections_sleeper": {"fetched_at": fetched, "source_week": week},
            "projections_fantasypros": {"fetched_at": fetched, "source_week": week},
        }
        write_json(
            snap / "meta.json",
            {
                "season": 2026,
                "week": week,
                "created_at": fetched,
                "sources": sources,
            },
        )
    write_json(
        dest / "dataset.json",
        {
            "scoring_settings": league.scoring_settings,
            "seasons": [2024, 2025, 2026],
            "evaluation_weeks": evaluation_weeks,
            "history": history,
            "snapshots": snapshot_rel,
        },
    )


def pick_players_by_position(
    player_ids: list[str],
    raw_players: dict[str, Any],
    proj_stats: dict[str, dict[str, float]],
    rules: LeagueRules,
) -> list[str]:
    grouped: dict[str, list[tuple[float, str]]] = {}
    for pid in player_ids:
        raw = raw_players.get(pid) or {}
        position = str(raw.get("position") or "").upper()
        position = "DEF" if position == "DST" else position
        if position not in {"QB", "RB", "WR", "TE", "K", "DEF"}:
            continue
        stats = proj_stats.get(pid) or {}
        points = score_stat_line(stats, rules)
        grouped.setdefault(position, []).append((points, pid))
    for values in grouped.values():
        values.sort(reverse=True)
    chosen: list[str] = []
    for position, count in (("QB", 1), ("K", 1), ("DEF", 1)):
        chosen.extend(pid for _, pid in grouped.get(position, [])[:count])
    skill_targets = (("RB", 3), ("WR", 3), ("TE", 1))
    for position, count in skill_targets:
        chosen.extend(pid for _, pid in grouped.get(position, [])[:count])
    chosen_set = set(chosen)
    remaining_skill: list[tuple[float, str]] = []
    for position in ("RB", "WR", "TE"):
        remaining_skill.extend(
            (points, pid) for points, pid in grouped.get(position, []) if pid not in chosen_set
        )
    remaining_skill.sort(reverse=True)
    for _, pid in remaining_skill:
        if len(chosen) >= 14:
            break
        if pid not in chosen_set:
            chosen.append(pid)
            chosen_set.add(pid)
    return chosen


def legal_first_starters(
    roster_ids: list[str],
    players: dict[str, Player],
    rules: LeagueRules,
) -> list[str]:
    lineups = legal_lineups(roster_ids, players, rules)
    if not lineups:
        return roster_ids[
            : len([s for s in rules.roster_positions if s not in {"BN", "IR", "TAXI"}])
        ]
    return list(lineups[0].player_ids)


def generate_curated_week7(dest: Path) -> None:
    reset_dir(dest)
    pull = RAW_SEED / "pull-2026-10-26"
    league_raw = json.loads((pull / "league.json").read_text())
    rules = rules_from_raw(league_raw)
    raw_players = json.loads((pull / "players.json").read_text())
    raw_rosters = json.loads((pull / "rosters.json").read_text())
    proj_raw = json.loads((pull / "proj.json").read_text())
    proj_week = proj_raw.get("7") or {}
    proj_stats: dict[str, dict[str, float]] = {
        str(pid): {
            str(k): float(v)
            for k, v in stats.items()
            if isinstance(v, (int, float))
            and not isinstance(v, bool)
            and k in rules.scoring_settings
        }
        for pid, stats in proj_week.items()
        if isinstance(stats, dict)
    }
    rosters_trimmed: list[dict[str, Any]] = []
    all_selected: set[str] = set()
    for roster in raw_rosters:
        roster_id = int(roster["roster_id"])
        trimmed = pick_players_by_position(
            [str(pid) for pid in roster.get("players") or []],
            raw_players,
            proj_stats,
            rules,
        )
        all_selected.update(trimmed)
        rosters_trimmed.append({"roster_id": roster_id, "player_ids": trimmed})
    free_candidates: list[tuple[float, str]] = []
    for pid, stats in proj_stats.items():
        if pid in all_selected:
            continue
        raw = raw_players.get(pid) or {}
        position = str(raw.get("position") or "DST").upper()
        position = "DEF" if position == "DST" else position
        if position not in {"QB", "RB", "WR", "TE", "K", "DEF"}:
            continue
        points = score_stat_line(stats, rules)
        free_candidates.append((points, pid))
    free_candidates.sort(reverse=True)
    for _, pid in free_candidates[:45]:
        all_selected.add(pid)
    players_payload: dict[str, Any] = {}
    for pid in sorted(all_selected):
        raw = raw_players.get(pid)
        if not isinstance(raw, dict):
            continue
        position = str(raw.get("position") or "").upper()
        position = "DEF" if position == "DST" else position
        if position not in {"QB", "RB", "WR", "TE", "K", "DEF"}:
            continue
        injury = raw.get("injury_status")
        status = "Active"
        name = raw.get("full_name") or " ".join(
            part for part in (raw.get("first_name"), raw.get("last_name")) if part
        )
        players_payload[pid] = {
            "full_name": name or pid,
            "team": raw.get("team"),
            "position": position,
            "status": status,
            "injury_status": injury,
        }
    selected_ids = set(players_payload)
    rosters_trimmed = [
        {
            "roster_id": item["roster_id"],
            "player_ids": [pid for pid in item["player_ids"] if pid in selected_ids],
        }
        for item in rosters_trimmed
    ]
    bye_map: dict[str, int] = {}
    models_players = normalize_players(players_payload, bye_map)
    rosters_payload = []
    starters_by_roster: dict[int, list[str]] = {}
    for item in rosters_trimmed:
        pid_list = item["player_ids"]
        starters = legal_first_starters(pid_list, models_players, rules)
        starters_by_roster[item["roster_id"]] = starters
        rosters_payload.append(
            {
                "roster_id": item["roster_id"],
                "owner_id": f"owner{item['roster_id']}",
                "players": pid_list,
                "starters": starters,
                "settings": {
                    "wins": 0,
                    "losses": 0,
                    "ties": 0,
                    "fpts": 0,
                    "fpts_decimal": 0,
                    "waiver_position": item["roster_id"],
                    "waiver_budget_used": 0,
                },
            }
        )
    raw_matchups = json.loads((pull / "matchups_w7.json").read_text())
    matchups_payload = []
    for entry in raw_matchups:
        roster_id = int(entry["roster_id"])
        roster_ids = next(
            item["player_ids"] for item in rosters_trimmed if item["roster_id"] == roster_id
        )
        matchups_payload.append(
            {
                "week": 7,
                "roster_id": roster_id,
                "matchup_id": entry.get("matchup_id"),
                "players": roster_ids,
                "starters": starters_by_roster.get(roster_id, []),
                "players_points": {},
            }
        )
    raw_schedule = json.loads((pull / "schedule.json").read_text())
    games = []
    for game in raw_schedule:
        week = int(game["week"])
        if week < 7 or week > 14:
            continue
        gameday = game.get("date") or "2026-10-25"
        if week == 7:
            gameday = "2026-10-25"
        elif week == 8:
            gameday = "2026-11-01"
        elif week == 9:
            gameday = "2026-11-08"
        elif week == 10:
            gameday = "2026-11-15"
        elif week == 11:
            gameday = "2026-11-22"
        elif week == 12:
            gameday = "2026-11-29"
        elif week == 13:
            gameday = "2026-12-06"
        else:
            gameday = "2026-12-13"
        games.append(
            {
                "game_id": str(game.get("game_id")),
                "week": week,
                "gameday": gameday,
                "gametime": "18:00:00",
                "home": game.get("home"),
                "away": game.get("away"),
                "status": "scheduled",
            }
        )
    week7_teams = {str(game["home"]) for game in games if game["week"] == 7} | {
        str(game["away"]) for game in games if game["week"] == 7
    }
    season_teams = {str(game["home"]) for game in games} | {str(game["away"]) for game in games}
    bye_list = sorted(season_teams - week7_teams)
    live_proj = json.loads((RAW_SEED / "live-w7" / "projections-w7.json").read_text())
    live_stats: dict[str, dict[str, float]] = {}
    for entry in live_proj:
        pid = str(entry.get("player_id"))
        stats = entry.get("stats") or {}
        clean = {
            str(k): float(v)
            for k, v in stats.items()
            if isinstance(v, (int, float))
            and not isinstance(v, bool)
            and k in rules.scoring_settings
        }
        if clean:
            live_stats[pid] = clean
    sleeper_rows = []
    fantasy_rows = []
    for pid in sorted(selected_ids):
        player = models_players.get(pid)
        if player is None:
            continue
        stats_sleeper = live_stats.get(pid)
        if stats_sleeper:
            sleeper_rows.append(
                {
                    "provider_id": pid,
                    "name": player.name,
                    "team": player.team,
                    "position": player.position,
                    "week": 7,
                    "stats": stats_sleeper,
                }
            )
        stats_fp = proj_stats.get(pid)
        if stats_fp:
            fantasy_rows.append(
                {
                    "provider_id": pid,
                    "name": player.name,
                    "team": player.team,
                    "position": player.position,
                    "week": 7,
                    "stats": stats_fp,
                }
            )
    write_json(dest / "state.json", {"week": 7, "season": "2026", "season_type": "regular"})
    write_json(dest / "league.json", league_raw)
    write_json(dest / "players.json", players_payload)
    write_json(dest / "rosters.json", rosters_payload)
    write_json(dest / "matchups.json", matchups_payload)
    write_json(dest / "schedule.json", {"games": games, "bye_teams": bye_list})
    write_json(dest / "injuries.json", [])
    write_json(dest / "projections_sleeper.json", sleeper_rows)
    write_json(dest / "projections_fantasypros.json", fantasy_rows)
    fetched = "2026-10-25T12:00:00Z"
    sources = {
        "sleeper_state": {"fetched_at": fetched, "source_week": None},
        "sleeper_league": {"fetched_at": fetched, "source_week": None},
        "sleeper_players": {"fetched_at": fetched, "source_week": None},
        "sleeper_rosters": {"fetched_at": fetched, "source_week": None},
        "sleeper_matchups": {"fetched_at": fetched, "source_week": 7},
        "schedule": {"fetched_at": fetched, "source_week": 7},
        "injuries": {"fetched_at": "2026-10-25T15:00:00Z", "source_week": None},
        "projections_sleeper": {"fetched_at": fetched, "source_week": 7},
        "projections_fantasypros": {"fetched_at": fetched, "source_week": 7},
    }
    write_json(
        dest / "meta.json",
        {"season": 2026, "week": 7, "created_at": fetched, "sources": sources},
    )


def copy_and_mutate(source: Path, dest: Path, mutations: dict[str, Any] | None = None) -> None:
    reset_dir(dest)
    for file_path in sorted(source.iterdir()):
        if file_path.is_file():
            shutil.copy2(file_path, dest / file_path.name)
    for name, payload in (mutations or {}).items():
        if payload is None:
            target = dest / name
            if target.exists():
                target.unlink()
        else:
            write_json(dest / name, payload)


def main() -> None:
    snapshots_root = FIXTURES / "snapshots"
    week7 = snapshots_root / "week7"
    generate_curated_week7(week7)
    week7_state = json.loads((week7 / "state.json").read_text())
    stale_state = {**week7_state, "week": 6}
    copy_and_mutate(week7, snapshots_root / "stale", {"state.json": stale_state})
    copy_and_mutate(
        week7,
        snapshots_root / "missing-source",
        {"projections_fantasypros.json": None},
    )
    copy_and_mutate(week7, snapshots_root / "bye-injury")
    bye_players = json.loads((snapshots_root / "bye-injury" / "players.json").read_text())
    bye_meta = json.loads((snapshots_root / "bye-injury" / "meta.json").read_text())
    bye_players_copy = json.loads(json.dumps(bye_players))
    starter_ids = {
        pid
        for roster in json.loads((week7 / "rosters.json").read_text())
        for pid in roster.get("starters") or []
    }
    for pid, payload in bye_players_copy.items():
        if pid not in starter_ids and payload.get("position") in {"RB", "WR", "TE"}:
            payload["bye_week"] = 7
        if payload.get("position") == "WR" and not payload.get("injury_status"):
            payload["injury_status"] = "Questionable"
            break
    write_json(snapshots_root / "bye-injury" / "players.json", bye_players_copy)
    unknown_players = json.loads(json.dumps(bye_players))
    roster4 = next(
        r for r in json.loads((week7 / "rosters.json").read_text()) if r["roster_id"] == 4
    )
    user_starter = roster4["starters"][0]
    if user_starter in unknown_players:
        unknown_players[user_starter]["status"] = "Mystery"
    else:
        unknown_players[user_starter] = {
            "full_name": "Unknown Starter",
            "team": "SEA",
            "position": "QB",
            "status": "Mystery",
            "injury_status": None,
        }
    copy_and_mutate(week7, snapshots_root / "unknown-status")
    write_json(snapshots_root / "unknown-status" / "players.json", unknown_players)
    copy_and_mutate(week7, snapshots_root / "started-game")
    write_json(snapshots_root / "bye-injury" / "meta.json", bye_meta)
    backtest_dir = FIXTURES / "backtest"
    generate_backtest_dataset(backtest_dir)
    copy_and_mutate(backtest_dir / "snapshots" / "week7", snapshots_root / "synthetic")
    synthetic_players = json.loads((snapshots_root / "synthetic" / "players.json").read_text())
    for pid, payload in synthetic_players.items():
        if payload.get("position") == "TE":
            payload["injury_status"] = "Questionable" if pid.endswith("9") else None
    write_json(snapshots_root / "synthetic" / "players.json", synthetic_players)
    print("fixtures generated")


if __name__ == "__main__":
    main()
