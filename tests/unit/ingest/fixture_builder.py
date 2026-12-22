from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def base_players() -> dict[str, Any]:
    return {
        "p1": {
            "full_name": "WR One",
            "team": "SEA",
            "position": "WR",
            "status": "Active",
        },
        "p2": {
            "full_name": "QB One",
            "team": "SEA",
            "position": "QB",
            "status": "Active",
        },
        "p3": {
            "full_name": "RB One",
            "team": "DEN",
            "position": "RB",
            "status": "Active",
        },
        "p4": {
            "full_name": "TE One",
            "team": "DEN",
            "position": "TE",
            "status": "Active",
        },
        "p5": {
            "full_name": "K One",
            "team": "SEA",
            "position": "K",
            "status": "Active",
        },
        "SEA": {
            "full_name": "Seattle Seahawks",
            "team": "SEA",
            "position": "DEF",
            "status": "Active",
        },
        "p7": {
            "full_name": "WR Two",
            "team": "DEN",
            "position": "WR",
            "status": "Active",
        },
        "p8": {
            "full_name": "RB Two",
            "team": "SEA",
            "position": "RB",
            "status": "Active",
        },
    }


def starter_ids() -> list[str]:
    return ["p1", "p2", "p3", "p4", "p5", "SEA"]


def write_raw_snapshot(
    dest: Path,
    *,
    state_week: int = 7,
    meta_week: int = 7,
    projections_fetched_at: str = "2026-10-25T12:00:00Z",
    injuries_fetched_at: str = "2026-10-25T12:00:00Z",
    player_status_override: dict[str, str] | None = None,
    include_schedule: bool = True,
    include_second_projection: bool = True,
    created_at: str = "2026-10-25T12:00:00Z",
) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    league = json.loads((FIXTURES / "league.json").read_text())
    state = {"week": state_week, "season": "2026", "season_type": "regular", "leg": 7}
    players = base_players()
    for pid, status in (player_status_override or {}).items():
        players[pid]["status"] = status
    starters = starter_ids()
    roster = {
        "roster_id": 1,
        "owner_id": "user-1",
        "players": list(players.keys()),
        "starters": starters,
        "settings": {
            "wins": 3,
            "losses": 2,
            "ties": 0,
            "fpts": 600,
            "fpts_decimal": 50,
            "waiver_position": 4,
            "waiver_budget_used": 10,
        },
    }
    matchup = {
        "roster_id": 1,
        "matchup_id": 1,
        "players": list(players.keys()),
        "starters": starters,
        "players_points": {},
    }
    schedule = {
        "games": [
            {
                "game_id": "g1",
                "week": 7,
                "gameday": "2026-10-25",
                "gametime": "18:00:00",
                "home": "SEA",
                "away": "DEN",
                "status": "scheduled",
            },
            {
                "game_id": "g2",
                "week": 8,
                "gameday": "2026-11-01",
                "gametime": "18:00:00",
                "home": "SEA",
                "away": "DEN",
                "status": "scheduled",
            },
        ],
        "bye_teams": [],
    }
    projections_sleeper = [
        {
            "provider_id": "p1",
            "name": "WR One",
            "team": "SEA",
            "position": "WR",
            "week": 7,
            "stats": {"rec": 5, "rec_yd": 60, "rec_td": 1},
        },
        {
            "provider_id": "p3",
            "name": "RB One",
            "team": "DEN",
            "position": "RB",
            "week": 7,
            "stats": {"rush_yd": 70, "rush_td": 1, "rec": 2},
        },
        {
            "provider_id": "p2",
            "name": "QB One",
            "team": "SEA",
            "position": "QB",
            "week": 7,
            "stats": {"pass_yd": 280, "pass_td": 2},
        },
    ]
    projections_fantasypros = [
        {
            "provider_id": "fp1",
            "name": "WR One",
            "team": "SEA",
            "position": "WR",
            "week": 7,
            "stats": {"rec": 6, "rec_yd": 70, "rec_td": 1},
        },
        {
            "provider_id": "fp3",
            "name": "RB One",
            "team": "DEN",
            "position": "RB",
            "week": 7,
            "stats": {"rush_yd": 80, "rush_td": 1, "rec": 1},
        },
        {
            "provider_id": "fp2",
            "name": "QB One",
            "team": "SEA",
            "position": "QB",
            "week": 7,
            "stats": {"pass_yd": 300, "pass_td": 2},
        },
    ]
    projections_rotowire = [
        {
            "provider_id": "rw1",
            "name": "WR One",
            "team": "SEA",
            "position": "WR",
            "week": 7,
            "points": 15.0,
            "scoring_note": "PPR",
        }
    ]
    files: dict[str, Any] = {
        "state.json": state,
        "league.json": league,
        "players.json": players,
        "rosters.json": [roster],
        "matchups.json": [matchup],
        "injuries.json": [],
        "projections_sleeper.json": projections_sleeper,
        "projections_rotowire.json": projections_rotowire,
    }
    if include_schedule:
        files["schedule.json"] = schedule
    if include_second_projection:
        files["projections_fantasypros.json"] = projections_fantasypros
    for name, payload in files.items():
        (dest / name).write_text(json.dumps(payload, indent=1, sort_keys=True))
    source_names = [
        "sleeper_state",
        "sleeper_league",
        "sleeper_players",
        "sleeper_rosters",
        "sleeper_matchups",
        "schedule",
        "injuries",
        "projections_sleeper",
        "projections_fantasypros",
        "projections_rotowire",
    ]
    sources = {}
    for source in source_names:
        fetched = created_at
        if source in ("projections_sleeper", "projections_fantasypros"):
            fetched = projections_fetched_at
        if source == "injuries":
            fetched = injuries_fetched_at
        sources[source] = {
            "fetched_at": fetched,
            "source_week": meta_week if source.startswith("projections_") else None,
        }
    meta = {
        "season": 2026,
        "week": meta_week,
        "created_at": created_at,
        "sources": sources,
    }
    (dest / "meta.json").write_text(json.dumps(meta, indent=1, sort_keys=True))
    return dest


def copy_policy(root: Path) -> Path:
    policy_dir = root / "config"
    policy_dir.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[3] / "config" / "policy.toml"
    shutil.copy2(source, policy_dir / "policy.toml")
    return policy_dir / "policy.toml"
