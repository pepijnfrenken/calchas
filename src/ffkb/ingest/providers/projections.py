from __future__ import annotations

import json
import os
import re
from typing import Any

from ffkb.ingest.http import HttpClient, HttpError
from ffkb.ingest.providers import SourceResult, error_result, ok_result

FP_BASE = "https://api.fantasypros.com/v2/json/nfl"
FP_POSITIONS = ["QB", "RB", "WR", "TE", "K", "DST"]
RB_RANKINGS = "https://www.rotoballer.com/wp-json/rb/v1/rankings"
RW_BASE = "https://www.rotowire.com/football/tables"
RW_POSITIONS = ["QB", "RB", "WR", "TE", "K"]
FF_BASE = "https://www.firecrawl.dev/alexandria/fantasy"
FF_POSITIONS = ["QB", "RB", "WR", "TE", "K", "DST"]


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


FP_STAT_MAP = {
    "pass_yds": "pass_yd",
    "pass_tds": "pass_td",
    "pass_ints": "pass_int",
    "pass_att": "pass_att",
    "pass_cmp": "pass_cmp",
    "rush_yds": "rush_yd",
    "rush_tds": "rush_td",
    "rec_rec": "rec",
    "rec_yds": "rec_yd",
    "rec_tds": "rec_td",
    "fumbles": "fum_lost",
    "xpt": "xpm",
}


def _normalize_fp_stats(stats_raw: Any, position: str) -> dict[str, float]:
    normalized: dict[str, float] = {}
    if not isinstance(stats_raw, dict):
        return normalized
    for key, value in stats_raw.items():
        number = _number(value)
        if number is None:
            continue
        key_text = str(key)
        mapped = FP_STAT_MAP.get(key_text)
        if mapped:
            normalized[mapped] = number
        elif key_text == "2pt_tds":
            normalized["pass_2pt" if position == "QB" else "rush_2pt"] = number
        else:
            normalized[key_text] = number
    return normalized


def fetch_fantasypros_weekly(http: HttpClient, season: int, week: int) -> SourceResult:
    api_key = os.environ.get("FANTASYPROS_API_KEY")
    source = "fantasypros"
    base_url = f"{FP_BASE}/{season}/projections?week={week}"
    if not api_key:
        return error_result(
            source, base_url, "missing_credential:FANTASYPROS_API_KEY", source_week=week
        )
    headers = {
        "x-api-key": api_key,
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.fantasypros.com/nfl/projections/qb.php",
    }
    players: list[dict[str, Any]] = []
    try:
        for pos in FP_POSITIONS:
            url = f"{FP_BASE}/{season}/projections?week={week}&position={pos}&scoring=PPR"
            payload = http.get_json(
                url,
                params={"week": week, "position": pos, "scoring": "PPR"},
                headers=headers,
            )
            for item in payload.get("players", []) if isinstance(payload, dict) else []:
                stats_raw = item.get("stats") if isinstance(item, dict) else None
                position = str(item.get("position_id") or item.get("position") or pos)
                stats = _normalize_fp_stats(stats_raw, position)
                players.append(
                    {
                        "provider_id": str(item.get("fpid") or item.get("id") or ""),
                        "name": str(item.get("name") or item.get("player_name") or ""),
                        "position": str(item.get("position_id") or item.get("position") or pos),
                        "team": item.get("team_id") or item.get("team"),
                        "stats": stats,
                        "points": _number((stats_raw or {}).get("points")),
                        "scoring_note": "PPR" if stats_raw else None,
                    }
                )
    except HttpError as exc:
        return error_result(source, base_url, str(exc), source_week=week)
    return ok_result(
        source,
        base_url,
        {"season": season, "week": week, "players": players},
        source_week=week,
    )


def fetch_rotoballer(http: HttpClient) -> SourceResult:
    source = "rotoballer"
    url = f"{RB_RANKINGS}?league=Overall&perPage=600&spreadsheet=ppr"
    try:
        payload = http.get_json(
            url,
            params={"league": "Overall", "perPage": 600, "spreadsheet": "ppr"},
        )
    except HttpError as exc:
        return error_result(source, url, str(exc))
    players: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        for row in payload.get("data", []):
            player = row.get("player") or {}
            players.append(
                {
                    "provider_id": str(row.get("id") or player.get("id") or ""),
                    "name": player.get("name") or row.get("name"),
                    "position": row.get("position"),
                    "team": row.get("team"),
                    "opponent": row.get("opponent"),
                    "bye_week": row.get("bye_week"),
                    "rank": row.get("rank"),
                    "overall_rank": row.get("overall_rank"),
                    "tier": row.get("tier"),
                    "updated_at": row.get("updated_at"),
                }
            )
    return ok_result(source, url, {"players": players})


def fetch_rotowire_weekly(http: HttpClient, week: int) -> SourceResult:
    source = "rotowire"
    base_url = f"{RW_BASE}/weekly-projections.php?week={week}"
    rows: list[dict[str, Any]] = []
    try:
        for pos in RW_POSITIONS:
            url = f"{RW_BASE}/weekly-projections.php?pos={pos}&week={week}"
            payload = http.get_json(url, params={"pos": pos, "week": week})
            if not isinstance(payload, list):
                continue
            for item in payload:
                if not isinstance(item, dict):
                    continue
                rows.append(
                    {
                        "provider_id": str(item.get("id") or item.get("player_id") or ""),
                        "name": item.get("player") or item.get("name"),
                        "position": pos,
                        "team": item.get("team"),
                        "opponent": item.get("opponent"),
                        "points": _number(item.get("ppr")),
                        "scoring_note": "PPR",
                    }
                )
    except HttpError as exc:
        return error_result(source, base_url, str(exc), source_week=week)
    return ok_result(source, base_url, {"week": week, "players": rows}, source_week=week)


def _flight_text(html: str) -> str:
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', html)
    if not chunks:
        raise ValueError("no RSC flight chunks found")
    parts: list[str] = []
    for chunk in chunks:
        try:
            parts.append(str(json.loads('"' + chunk + '"')))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def parse_firefantasy_board(html: str) -> dict[str, Any]:
    text = _flight_text(html)
    match = re.search(r'"week"\s*:\s*(\d+)\s*,\s*"providers"\s*:', text)
    if not match:
        raise ValueError("board object not found")
    providers_start = text.find("[", text.find('"providers":', match.start()))
    if providers_start < 0:
        raise ValueError("providers array not found")
    providers, end = json.JSONDecoder().raw_decode(text[providers_start:])
    rows_start = text.find("[", text.find('"rows":', providers_start + end))
    if rows_start < 0:
        raise ValueError("rows array not found")
    rows, _ = json.JSONDecoder().raw_decode(text[rows_start:])
    return {"week": int(match.group(1)), "providers": providers, "rows": rows}


def fetch_firefantasy(http: HttpClient, scoring: str = "PPR") -> SourceResult:
    source = "firefantasy"
    base_url = f"{FF_BASE}?scoring={scoring}"
    headers: dict[str, str] = {}
    api_key = os.environ.get("ALEXANDRIA_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    players: list[dict[str, Any]] = []
    week: int | None = None
    try:
        for pos in FF_POSITIONS:
            url = f"{FF_BASE}?position={pos}&scoring={scoring}"
            html = http.get_text(url, params={"position": pos, "scoring": scoring}, headers=headers)
            board = parse_firefantasy_board(html)
            week = int(board["week"])
            for row in board["rows"]:
                if not isinstance(row, dict):
                    continue
                players.append(
                    {
                        "provider_id": str(row.get("id") or row.get("playerId") or ""),
                        "name": row.get("name") or row.get("player"),
                        "position": pos,
                        "team": row.get("team"),
                        "points": _number(row.get("avgPoints")),
                        "scoring_note": scoring,
                    }
                )
    except (HttpError, ValueError, json.JSONDecodeError) as exc:
        return error_result(source, base_url, str(exc), source_week=week)
    return ok_result(
        source,
        base_url,
        {"week": week, "players": players},
        source_week=week,
    )
