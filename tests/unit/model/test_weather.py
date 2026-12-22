from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from ffkb.decide.lineup import decide_lineup
from ffkb.domain.models import (
    Player,
    ProviderProjection,
    SnapshotManifest,
    WeatherForecast,
)
from ffkb.ingest.snapshot import Snapshot, scoring_note_for_rules
from ffkb.model.distribution import DistributionModel
from ffkb.model.projection import build_projections
from ffkb.model.weather import weather_factor, weather_map, weather_note
from ffkb.report.markdown import render_weekly_report
from tests.unit.model.test_matchup import NOW, build_matchup_snapshot
from tests.unit.model.test_model import make_artifact, make_player, make_rules


def _forecast(**updates: Any) -> WeatherForecast:
    values: dict[str, Any] = {
        "week": 15,
        "home": "SEA",
        "away": "DEN",
        "temperature_f": 30.0,
        "wind_mph": 20.0,
        "precipitation_probability": 50.0,
        "indoor": False,
    }
    values.update(updates)
    return WeatherForecast(**values)


def _projection_snapshot() -> Snapshot:
    rules = make_rules()
    note = scoring_note_for_rules(rules)
    players: dict[str, Player] = {
        "sea_qb": make_player("sea_qb", "QB", "SEA"),
        "sea_k": make_player("sea_k", "K", "SEA"),
        "sea_rb": make_player("sea_rb", "RB", "SEA"),
        "den_wr": make_player("den_wr", "WR", "DEN"),
        "den_k": make_player("den_k", "K", "DEN"),
    }
    points = {
        "sea_qb": 20.0,
        "sea_k": 10.0,
        "sea_rb": 10.0,
        "den_wr": 20.0,
        "den_k": 10.0,
    }
    projections = [
        ProviderProjection(
            provider="sleeper",
            provider_id=pid,
            name=pid,
            team=player.team,
            position=player.position,
            week=15,
            points=points[pid],
            scoring_note=note,
            fetched_at=NOW,
        )
        for pid, player in players.items()
    ]
    manifest = SnapshotManifest(
        snapshot_id="weather-test",
        season=2026,
        week=15,
        created_at=NOW,
        league=rules,
        source_files={},
        complete=True,
        blocked_reasons=[],
    )
    return Snapshot(
        manifest=manifest,
        players=players,
        projections=projections,
        weather=[
            _forecast(home="SEA", away="BUF"),
            _forecast(home="DEN", away="KC", indoor=True),
        ],
    )


def test_weather_factor_thresholds_and_floors() -> None:
    forecast = _forecast()
    assert weather_factor("QB", forecast) == pytest.approx(0.858)
    assert weather_factor("WR", forecast) == pytest.approx(0.858)
    assert weather_factor("TE", forecast) == pytest.approx(0.858)
    assert weather_factor("K", forecast) == pytest.approx(0.736)
    assert weather_factor("RB", forecast) == 1.0
    assert weather_factor("DEF", forecast) == 1.0
    assert weather_factor("QB", None) == 1.0
    assert weather_factor("QB", _forecast(indoor=True)) == 1.0
    assert weather_factor("QB", WeatherForecast(week=15, home="SEA", away="DEN")) == 1.0
    extreme = _forecast(wind_mph=200.0, precipitation_probability=100.0, temperature_f=-100.0)
    assert weather_factor("QB", extreme) == 0.75
    assert weather_factor("K", extreme) == 0.65


def test_weather_note_and_map() -> None:
    forecast = _forecast()
    assert weather_note(forecast) == "wind=20.0mph precip=50% temp=30.0F"
    assert weather_note(None) is None
    partial = WeatherForecast(week=15, home="SEA", away="DEN", wind_mph=5.0)
    assert weather_note(partial) == "wind=5.0mph precip=NA temp=NA"
    snapshot = Snapshot(
        manifest=SnapshotManifest(
            snapshot_id="map-test",
            season=2026,
            week=15,
            created_at=NOW,
            league=make_rules(),
            source_files={},
            complete=True,
            blocked_reasons=[],
        ),
        players={},
        weather=[
            _forecast(home="DEN", away="KC", indoor=True),
            _forecast(home="SEA", away="BUF"),
        ],
    )
    mapping = weather_map(snapshot)
    assert set(mapping) == {"SEA", "BUF"}
    assert mapping["SEA"].home == "SEA"


def test_build_projections_applies_weather_and_ignores_indoor() -> None:
    snapshot = _projection_snapshot()
    artifact = make_artifact(pools={"default": [0.0]}, sigma_default=0.0)
    projections = build_projections(snapshot, artifact)
    qb = projections["sea_qb"]
    assert qb.consensus_mean == pytest.approx(20.0)
    assert qb.matchup_factor == 1.0
    assert qb.weather_factor == pytest.approx(0.858)
    assert qb.weather_note == "wind=20.0mph precip=50% temp=30.0F"
    assert qb.mean == pytest.approx(17.16)
    kicker = projections["sea_k"]
    assert kicker.consensus_mean == pytest.approx(10.0)
    assert kicker.weather_factor == pytest.approx(0.736)
    assert kicker.mean == pytest.approx(7.36)
    running_back = projections["sea_rb"]
    assert running_back.weather_factor == 1.0
    assert running_back.weather_note is not None
    assert running_back.mean == pytest.approx(10.0)
    indoor_wr = projections["den_wr"]
    assert indoor_wr.weather_factor == 1.0
    assert indoor_wr.weather_note is None
    assert indoor_wr.mean == pytest.approx(20.0)
    indoor_k = projections["den_k"]
    assert indoor_k.weather_factor == 1.0
    assert indoor_k.mean == pytest.approx(10.0)


def test_build_projections_multiplies_matchup_and_weather() -> None:
    snapshot = build_matchup_snapshot()
    artifact = make_artifact(pools={"default": [0.0]}, sigma_default=0.0)
    with_weather = snapshot.model_copy(update={"weather": [_forecast(home="SEA", away="BUF")]})
    projections = build_projections(with_weather, artifact)
    sea_qb = projections["t1_QB0"]
    assert sea_qb.consensus_mean is not None
    assert sea_qb.matchup_factor != 1.0
    assert sea_qb.weather_factor == pytest.approx(0.858)
    assert sea_qb.mean == pytest.approx(
        sea_qb.consensus_mean * sea_qb.matchup_factor * sea_qb.weather_factor
    )
    sea_k = projections["t1_K6"]
    assert sea_k.consensus_mean is not None
    assert sea_k.weather_factor == pytest.approx(0.736)
    assert sea_k.mean == pytest.approx(
        sea_k.consensus_mean * sea_k.matchup_factor * sea_k.weather_factor
    )
    den_qb = projections["t2_QB0"]
    assert den_qb.weather_factor == 1.0
    assert den_qb.weather_note is None
    assert den_qb.consensus_mean is not None
    assert den_qb.mean == pytest.approx(den_qb.consensus_mean * den_qb.matchup_factor)


def test_lineup_evidence_and_report_surface_weather() -> None:
    snapshot = build_matchup_snapshot().model_copy(
        update={"weather": [_forecast(home="SEA", away="BUF")]}
    )
    artifact = make_artifact(pools={"default": [0.0]}, sigma_default=0.0)
    model = DistributionModel(artifact)
    decisions = decide_lineup(snapshot, model, NOW, 100, 1)
    lineup = decisions[0]
    rows = lineup.evidence["weather_start_sit"]
    assert isinstance(rows, list)
    assert rows
    assert all(len(row.split("|")) == 9 for row in rows)
    assert any(row.endswith("|START") for row in rows)
    assert "weather forecasts considered" in lineup.rationale
    assert "weather-adjusted projections applied" in lineup.rationale
    report = render_weekly_report(
        snapshot=snapshot,
        as_of=NOW,
        decisions=decisions,
        manifest={"run_id": "test"},
        blocked_reasons=[],
    )
    assert "## Weather" in report
    assert "wind=20.0mph precip=50% temp=30.0F" in report
    assert "weather_factor=0.8580" in report
    assert "weather=wind=20.0mph precip=50% temp=30.0F" in report


def test_snapshot_without_weather_is_identity_and_omits_evidence() -> None:
    snapshot = build_matchup_snapshot()
    artifact = make_artifact(pools={"default": [0.0]}, sigma_default=0.0)
    projections = build_projections(snapshot, artifact)
    qb = projections["t1_QB0"]
    assert qb.weather_factor == 1.0
    assert qb.weather_note is None
    assert qb.consensus_mean is not None
    assert qb.mean == pytest.approx(qb.consensus_mean * qb.matchup_factor)
    decisions = decide_lineup(snapshot, DistributionModel(artifact), NOW, 100, 1)
    lineup = decisions[0]
    assert "weather_start_sit" not in lineup.evidence
    assert "weather forecasts considered" not in lineup.rationale
    report = render_weekly_report(
        snapshot=snapshot,
        as_of=datetime(2026, 12, 16, 12, 0, tzinfo=UTC),
        decisions=decisions,
        manifest={"run_id": "test"},
        blocked_reasons=[],
    )
    assert "- weather data unavailable" in report
