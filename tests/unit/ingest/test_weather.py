from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ffkb.ingest.http import HttpError
from ffkb.ingest.providers import weather
from ffkb.ingest.providers.schedule import kickoff_datetime
from ffkb.ingest.snapshot import SnapshotStore, normalize_weather_payload
from tests.unit.ingest.fixture_builder import copy_policy, write_raw_snapshot


class WeatherHttp:
    def __init__(self, responses: dict[float, Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, dict[str, str | int | float]]] = []

    def get_json(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        values = dict(params or {})
        self.calls.append((url, values))
        latitude = float(values.get("latitude", 0.0))
        response = self.responses[latitude]
        if isinstance(response, Exception):
            raise response
        return response

    def get_text(
        self,
        url: str,
        params: Mapping[str, str | int | float] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> str:
        return ""


def _payload(
    *,
    times: tuple[str, ...] = ("2026-10-25T18:00",),
    temperatures: tuple[float, ...] = (30.0,),
    precipitations: tuple[float, ...] = (50.0,),
    winds: tuple[float, ...] = (20.0,),
) -> dict[str, Any]:
    return {
        "hourly": {
            "time": list(times),
            "temperature_2m": list(temperatures),
            "precipitation_probability": list(precipitations),
            "wind_speed_10m": list(winds),
        }
    }


def _game(home: str, away: str, week: int = 7) -> dict[str, Any]:
    return {
        "game_id": f"g-{home}",
        "week": week,
        "home": home,
        "away": away,
        "gameday": "2026-10-25",
        "gametime": "18:00:00",
    }


def test_parse_weather_forecast_matches_hour_and_skips_missing() -> None:
    game = _game("SEA", "DEN")
    kickoff = kickoff_datetime(game)
    assert kickoff is not None
    parsed = weather.parse_weather_forecast(_payload(), game, 7, kickoff)
    assert parsed == {
        "game_id": "g-SEA",
        "week": 7,
        "home": "SEA",
        "away": "DEN",
        "kickoff_at": kickoff.isoformat(),
        "temperature_f": 30.0,
        "wind_mph": 20.0,
        "precipitation_probability": 50.0,
        "indoor": False,
    }
    missing = weather.parse_weather_forecast(
        _payload(times=("2026-10-25T17:00",)), game, 7, kickoff
    )
    assert missing is None
    malformed = weather.parse_weather_forecast(
        {"hourly": {"time": ["2026-10-25T18:00"], "temperature_2m": []}},
        game,
        7,
        kickoff,
    )
    assert malformed is None
    assert weather.parse_weather_forecast({"hourly": None}, game, 7, kickoff) is None


def test_fetch_weather_calls_open_meteo_and_skips_indoor() -> None:
    indoor = WeatherHttp({})
    indoor_result = weather.fetch_weather(indoor, 2026, 7, [_game("ARI", "SEA")])
    assert indoor_result.status == "ok"
    assert indoor_result.payload["forecasts"] == []
    assert indoor.calls == []
    fake = WeatherHttp({47.5952: _payload()})
    result = weather.fetch_weather(fake, 2026, 7, [_game("SEA", "DEN")])
    assert result.status == "ok"
    assert result.source == "weather"
    assert result.source_week == 7
    assert result.payload["season"] == 2026
    assert result.payload["week"] == 7
    assert result.payload["source"] == "open_meteo"
    assert result.payload["failed"] == []
    assert len(result.payload["forecasts"]) == 1
    assert result.payload["forecasts"][0]["home"] == "SEA"
    url, params = fake.calls[0]
    assert url == weather.OPEN_METEO_URL
    assert params == {
        "latitude": 47.5952,
        "longitude": -122.3316,
        "hourly": "temperature_2m,precipitation_probability,wind_speed_10m",
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "timezone": "UTC",
        "start_date": "2026-10-25",
        "end_date": "2026-10-25",
    }


def test_fetch_weather_partial_and_all_failure() -> None:
    partial = WeatherHttp({47.5952: _payload(), 39.0489: HttpError("boom")})
    result = weather.fetch_weather(
        partial,
        2026,
        7,
        [_game("SEA", "DEN"), _game("KC", "BUF")],
    )
    assert result.status == "ok"
    assert len(result.payload["forecasts"]) == 1
    assert result.payload["failed"] == [{"home": "KC", "reason": "boom"}]
    failed = WeatherHttp(
        {47.5952: HttpError("boom"), 39.0489: HttpError("boom")},
    )
    error = weather.fetch_weather(
        failed,
        2026,
        7,
        [_game("SEA", "DEN"), _game("KC", "BUF")],
    )
    assert error.status == "error"
    assert error.reason == "weather_fetch_failed:boom;boom"
    assert error.payload is None
    empty = weather.fetch_weather(failed, 2026, 7, [])
    assert empty.status == "error"
    assert empty.reason == "no_schedule_games"


def test_normalize_weather_payload_defaults_and_filters() -> None:
    rows = normalize_weather_payload(
        {
            "forecasts": [
                {"home": "SEA", "away": "DEN", "temperature_f": 30.0},
                {"home": "", "away": "DEN"},
                "bad",
                {
                    "game_id": "g2",
                    "home": "KC",
                    "away": "BUF",
                    "week": 8,
                    "kickoff_at": "2026-10-25T18:00:00Z",
                    "temperature_f": True,
                    "wind_mph": "12",
                    "precipitation_probability": 40.0,
                    "indoor": "yes",
                },
            ]
        },
        2026,
        7,
    )
    assert len(rows) == 2
    first = rows[0]
    assert first.game_id is None
    assert first.week == 7
    assert first.kickoff_at is None
    assert first.temperature_f == 30.0
    assert first.wind_mph is None
    assert first.precipitation_probability is None
    assert first.indoor is False
    second = rows[1]
    assert second.game_id == "g2"
    assert second.week == 8
    assert second.kickoff_at is not None
    assert second.temperature_f is None
    assert second.wind_mph is None
    assert second.precipitation_probability == 40.0
    assert second.indoor is False


def test_snapshot_import_exposes_weather_and_source(tmp_path: Path) -> None:
    copy_policy(tmp_path)
    store = SnapshotStore(tmp_path)
    raw = write_raw_snapshot(tmp_path / "raw")
    (raw / "weather.json").write_text(
        json.dumps(
            {
                "season": 2026,
                "week": 7,
                "source": "open_meteo",
                "forecasts": [
                    {
                        "game_id": "g1",
                        "week": 7,
                        "home": "SEA",
                        "away": "DEN",
                        "kickoff_at": "2026-10-25T18:00:00Z",
                        "temperature_f": 30.0,
                        "wind_mph": 20.0,
                        "precipitation_probability": 50.0,
                        "indoor": False,
                    }
                ],
                "failed": [],
            }
        )
    )
    manifest = store.import_dir(raw, "weather-ok")
    snapshot = store.load(manifest.snapshot_id)
    assert len(snapshot.weather) == 1
    assert snapshot.weather[0].home == "SEA"
    record = snapshot.manifest.source_files["weather"]
    assert record.status == "ok"


def test_weather_error_wrapper_does_not_block_snapshot(tmp_path: Path) -> None:
    copy_policy(tmp_path)
    store = SnapshotStore(tmp_path)
    raw = write_raw_snapshot(tmp_path / "raw-error")
    (raw / "weather.json").write_text(
        json.dumps({"status": "error", "reason": "open_meteo down", "forecasts": []})
    )
    manifest = store.import_dir(raw, "weather-error")
    snapshot = store.load(manifest.snapshot_id)
    assert manifest.complete
    assert snapshot.weather == []
    record = snapshot.manifest.source_files["weather"]
    assert record.status == "error"
    assert record.reason == "open_meteo down"
