from __future__ import annotations

import math

from ffkb.domain.identity import PlayerResolver
from ffkb.domain.models import Player, PlayerWeekProjection, UnresolvedPlayer
from ffkb.domain.scoring import score_stat_line
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.calibrate import CalibrationArtifact
from ffkb.model.matchup import build_defense_ratings, matchup_factor, opponent_map
from ffkb.model.weather import weather_factor, weather_map, weather_note

AVAILABILITY = {
    "ACTIVE": 1.0,
    "QUESTIONABLE": 0.75,
    "DOUBTFUL": 0.0,
    "OUT": 0.0,
    "IR": 0.0,
    "PUP": 0.0,
    "SUSPENDED": 0.0,
    "UNKNOWN": 0.0,
}
DEFAULT_SOURCE_MAE = 5.0


def availability_probability(player: Player, snapshot: Snapshot) -> float:
    if player.bye_week == snapshot.week or (
        player.team is not None and player.team in snapshot.bye_teams
    ):
        return 0.0
    return AVAILABILITY.get(player.status, 0.0)


def _resolve_sources(
    snapshot: Snapshot,
) -> dict[str, dict[str, float]]:
    resolver = PlayerResolver(snapshot.players.values())
    by_player: dict[str, dict[str, float]] = {}
    for record in sorted(
        snapshot.projections, key=lambda r: (r.provider, r.fetched_at.isoformat())
    ):
        resolved = resolver.resolve(
            record.provider,
            {
                "provider_id": record.provider_id,
                "name": record.name,
                "team": record.team,
                "position": record.position,
            },
        )
        if isinstance(resolved, UnresolvedPlayer):
            continue
        if record.stats:
            points = score_stat_line(record.stats, snapshot.league)
        elif record.points is not None:
            points = float(record.points)
        else:
            continue
        by_player.setdefault(resolved.player_id, {})[record.provider] = points
    return {
        player_id: {provider: value for provider, value in sorted(sources.items())}
        for player_id, sources in sorted(by_player.items())
    }


def source_weights(
    sources: list[str],
    position: str,
    calibration: CalibrationArtifact,
) -> dict[str, float]:
    if not sources:
        return {}
    n_obs = calibration.source_mae_obs.get(position, 0)
    lam = 20.0 / (20.0 + n_obs)
    raw_weights = {}
    for source in sources:
        mae = calibration.source_mae.get(source, {}).get(position, DEFAULT_SOURCE_MAE)
        raw_weights[source] = 1.0 / (mae + 1e-6)
    total_raw = sum(raw_weights.values())
    k = len(sources)
    weights = {}
    for source in sources:
        weight = (1.0 - lam) * (raw_weights[source] / total_raw) + lam / k
        weights[source] = weight
    total = sum(weights.values())
    return {source: weight / total for source, weight in weights.items()}


def build_projections(
    snapshot: Snapshot,
    calibration: CalibrationArtifact,
) -> dict[str, PlayerWeekProjection]:
    source_map = _resolve_sources(snapshot)
    ratings = build_defense_ratings(snapshot)
    opponents = opponent_map(snapshot)
    weather_by_team = weather_map(snapshot)
    projections: dict[str, PlayerWeekProjection] = {}
    for player_id in sorted(snapshot.players):
        player = snapshot.players[player_id]
        availability = availability_probability(player, snapshot)
        source_means = source_map.get(player_id, {})
        forecast = weather_by_team.get(player.team or "")
        wfactor = weather_factor(player.position, forecast)
        wnote = weather_note(forecast)
        if not source_means:
            projections[player_id] = PlayerWeekProjection(
                player_id=player_id,
                week=snapshot.week,
                mean=0.0,
                source_means={},
                source_count=0,
                agreement_sd=None,
                availability_probability=availability,
                projection_status="none",
                consensus_mean=None,
                matchup_factor=1.0,
                matchup_opponent=None,
                weather_factor=wfactor,
                weather_note=wnote,
            )
            continue
        sources = sorted(source_means)
        weights = source_weights(sources, player.position, calibration)
        raw_mean = sum(weights[source] * source_means[source] for source in sources)
        opponent = opponents.get(player.team or "")
        factor = matchup_factor(player.position, opponent, ratings)
        mean = raw_mean * factor * wfactor
        if len(sources) >= 2:
            variance = sum(
                weights[source] * (source_means[source] - raw_mean) ** 2 for source in sources
            )
            denom = 1.0 - sum(weight**2 for weight in weights.values())
            agreement_sd = math.sqrt(variance / denom) if denom > 1e-9 else 0.0
            status = "consensus"
        else:
            agreement_sd = None
            status = "single_source"
        projections[player_id] = PlayerWeekProjection(
            player_id=player_id,
            week=snapshot.week,
            mean=mean,
            source_means={source: source_means[source] for source in sources},
            source_count=len(sources),
            agreement_sd=agreement_sd,
            availability_probability=availability,
            projection_status=status,
            consensus_mean=raw_mean,
            matchup_factor=factor,
            matchup_opponent=opponent if opponent in ratings else None,
            weather_factor=wfactor,
            weather_note=wnote,
        )
    return projections
