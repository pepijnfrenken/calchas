from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ffkb.ingest.http import HttpClient, HttpError
from ffkb.ingest.providers import SourceResult, error_result, ok_result
from ffkb.ingest.providers.schedule import kickoff_datetime

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
VENUES: dict[str, tuple[float, float, bool]] = {
    "ARI": (33.5276, -112.2626, True),
    "ATL": (33.7554, -84.4010, True),
    "BAL": (39.2779, -76.6227, False),
    "BUF": (42.7738, -78.7869, False),
    "CAR": (35.2258, -80.8528, False),
    "CHI": (41.8623, -87.6167, False),
    "CIN": (39.0954, -84.5160, False),
    "CLE": (41.5061, -81.6995, False),
    "DAL": (32.7473, -97.0945, True),
    "DEN": (39.7439, -105.0201, False),
    "DET": (42.3400, -83.0456, True),
    "GB": (44.5013, -88.0622, False),
    "HOU": (29.6847, -95.4107, True),
    "IND": (39.7601, -86.1639, True),
    "JAX": (30.3239, -81.6373, False),
    "KC": (39.0489, -94.4839, False),
    "LV": (36.0909, -115.1833, True),
    "LAC": (33.9535, -118.3392, True),
    "LAR": (33.9535, -118.3392, True),
    "MIA": (25.9580, -80.2389, False),
    "MIN": (44.9738, -93.2575, True),
    "NE": (42.0909, -71.2643, False),
    "NO": (29.9511, -90.0812, True),
    "NYG": (40.8135, -74.0745, False),
    "NYJ": (40.8135, -74.0745, False),
    "PHI": (39.9008, -75.1675, False),
    "PIT": (40.4468, -80.0158, False),
    "SEA": (47.5952, -122.3316, False),
    "SF": (37.4033, -121.9694, False),
    "TB": (27.9759, -82.5033, False),
    "TEN": (36.1665, -86.7713, False),
    "WAS": (38.9078, -76.8645, False),
}


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def parse_weather_forecast(
    payload: Any,
    game: dict[str, Any],
    week: int,
    kickoff: datetime,
) -> dict[str, Any] | None:
    hourly = payload.get("hourly") if isinstance(payload, dict) else None
    if not isinstance(hourly, dict):
        return None
    times = hourly.get("time")
    temperatures = hourly.get("temperature_2m")
    precipitations = hourly.get("precipitation_probability")
    winds = hourly.get("wind_speed_10m")
    if not all(isinstance(values, list) for values in (times, temperatures, precipitations, winds)):
        return None
    if not (len(times) == len(temperatures) == len(precipitations) == len(winds)):
        return None
    kickoff_utc = kickoff.replace(tzinfo=UTC) if kickoff.tzinfo is None else kickoff.astimezone(UTC)
    target = kickoff_utc.strftime("%Y-%m-%dT%H:00")
    index = next((i for i, value in enumerate(times) if str(value) == target), None)
    if index is None:
        return None
    game_id = game.get("game_id")
    return {
        "game_id": str(game_id) if game_id is not None else None,
        "week": week,
        "home": str(game.get("home")),
        "away": str(game.get("away")),
        "kickoff_at": kickoff.isoformat(),
        "temperature_f": _optional_float(temperatures[index]),
        "wind_mph": _optional_float(winds[index]),
        "precipitation_probability": _optional_float(precipitations[index]),
        "indoor": False,
    }


def fetch_weather(
    http: HttpClient,
    season: int,
    week: int,
    games: list[dict[str, Any]],
) -> SourceResult:
    source = "weather"
    if not games:
        return error_result(source, OPEN_METEO_URL, "no_schedule_games", source_week=week)
    forecasts: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    for game in games:
        try:
            game_week = int(game.get("week") or week)
        except (TypeError, ValueError):
            continue
        if game_week != week:
            continue
        home_raw = game.get("home")
        away_raw = game.get("away")
        if not home_raw or not away_raw:
            continue
        home = str(home_raw)
        venue = VENUES.get(home)
        if venue is None or venue[2]:
            continue
        kickoff = kickoff_datetime(game)
        if kickoff is None:
            continue
        latitude, longitude, _ = venue
        try:
            payload = http.get_json(
                OPEN_METEO_URL,
                params={
                    "latitude": latitude,
                    "longitude": longitude,
                    "hourly": "temperature_2m,precipitation_probability,wind_speed_10m",
                    "temperature_unit": "fahrenheit",
                    "wind_speed_unit": "mph",
                    "timezone": "UTC",
                    "start_date": kickoff.date().isoformat(),
                    "end_date": kickoff.date().isoformat(),
                },
            )
        except HttpError as exc:
            failed.append({"home": home, "reason": str(exc)})
            continue
        forecast = parse_weather_forecast(payload, game, week, kickoff)
        if forecast is not None:
            forecasts.append(forecast)
    if forecasts:
        return ok_result(
            source,
            OPEN_METEO_URL,
            {
                "season": season,
                "week": week,
                "source": "open_meteo",
                "forecasts": forecasts,
                "failed": failed,
            },
            source_week=week,
        )
    if failed:
        return error_result(
            source,
            OPEN_METEO_URL,
            "weather_fetch_failed:" + ";".join(str(item["reason"]) for item in failed),
            source_week=week,
        )
    return ok_result(
        source,
        OPEN_METEO_URL,
        {
            "season": season,
            "week": week,
            "source": "open_meteo",
            "forecasts": [],
            "failed": [],
        },
        source_week=week,
    )
