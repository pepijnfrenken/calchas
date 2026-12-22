from __future__ import annotations

from ffkb.domain.models import WeatherForecast
from ffkb.ingest.snapshot import Snapshot

WIND_START_MPH = 10.0
PRECIP_START_PCT = 30.0
COLD_START_F = 32.0
PASSING_POSITIONS = ("QB", "WR", "TE")
POSITION_COEFFICIENTS: dict[str, tuple[float, float, float, float]] = {
    "QB": (0.01, 0.002, 0.001, 0.75),
    "WR": (0.01, 0.002, 0.001, 0.75),
    "TE": (0.01, 0.002, 0.001, 0.75),
    "K": (0.02, 0.003, 0.002, 0.65),
}


def weather_factor(position: str, forecast: WeatherForecast | None) -> float:
    if forecast is None or forecast.indoor:
        return 1.0
    coefficients = POSITION_COEFFICIENTS.get(position)
    if coefficients is None:
        return 1.0
    if (
        forecast.wind_mph is None
        and forecast.precipitation_probability is None
        and forecast.temperature_f is None
    ):
        return 1.0
    wind_coeff, precip_coeff, cold_coeff, floor = coefficients
    wind_component = (
        max(forecast.wind_mph - WIND_START_MPH, 0.0) if forecast.wind_mph is not None else 0.0
    )
    precip_component = (
        max(forecast.precipitation_probability - PRECIP_START_PCT, 0.0)
        if forecast.precipitation_probability is not None
        else 0.0
    )
    cold_component = (
        max(COLD_START_F - forecast.temperature_f, 0.0)
        if forecast.temperature_f is not None
        else 0.0
    )
    factor = (
        1.0
        - wind_coeff * wind_component
        - precip_coeff * precip_component
        - cold_coeff * cold_component
    )
    return max(floor, min(1.0, factor))


def weather_map(snapshot: Snapshot) -> dict[str, WeatherForecast]:
    forecasts = [
        forecast
        for forecast in snapshot.weather
        if forecast.week == snapshot.week and not forecast.indoor
    ]
    forecasts.sort(key=lambda forecast: (forecast.home, forecast.away, forecast.game_id or ""))
    result: dict[str, WeatherForecast] = {}
    for forecast in forecasts:
        result.setdefault(forecast.home, forecast)
        result.setdefault(forecast.away, forecast)
    return result


def weather_note(forecast: WeatherForecast | None) -> str | None:
    if forecast is None:
        return None
    wind = f"{forecast.wind_mph:.1f}mph" if forecast.wind_mph is not None else "NA"
    precip = (
        f"{forecast.precipitation_probability:.0f}%"
        if forecast.precipitation_probability is not None
        else "NA"
    )
    temp = f"{forecast.temperature_f:.1f}F" if forecast.temperature_f is not None else "NA"
    return f"wind={wind} precip={precip} temp={temp}"
