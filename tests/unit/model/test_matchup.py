from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ffkb.decide.lineup import decide_lineup
from ffkb.domain.models import (
    Matchup,
    Player,
    Position,
    ProviderProjection,
    Roster,
    ScheduleGame,
    SnapshotManifest,
    TeamStatsRow,
)
from ffkb.ingest.snapshot import Snapshot, scoring_note_for_rules
from ffkb.model.distribution import DistributionModel
from ffkb.model.matchup import (
    build_defense_ratings,
    matchup_factor,
    opponent_map,
)
from ffkb.model.projection import build_projections
from ffkb.report.markdown import render_weekly_report
from tests.unit.model.test_model import make_artifact, make_player, make_rules

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
LAYOUT: list[tuple[Position, float]] = [
    ("QB", 20.0),
    ("RB", 15.0),
    ("RB", 12.0),
    ("WR", 18.0),
    ("WR", 14.0),
    ("TE", 10.0),
    ("K", 8.0),
    ("DEF", 7.0),
]


def _team_stats_row(
    team: str,
    opponent: str,
    week: int,
    attempts: float,
    sacks: float,
    passing_epa: float,
    carries: float,
    rushing_epa: float,
    *,
    season: int = 2026,
    season_type: str = "REG",
) -> TeamStatsRow:
    return TeamStatsRow(
        season=season,
        week=week,
        team=team,
        opponent_team=opponent,
        season_type=season_type,
        game_id=f"g-{team}-{week}",
        attempts=attempts,
        sacks_suffered=sacks,
        passing_epa=passing_epa,
        carries=carries,
        rushing_epa=rushing_epa,
    )


def build_matchup_snapshot() -> Snapshot:
    rules = make_rules()
    scoring_note = scoring_note_for_rules(rules)
    players: dict[str, Player] = {}
    rosters: list[Roster] = []
    projections: list[ProviderProjection] = []
    for team_number, team_name in ((1, "SEA"), (2, "DEN")):
        ids: list[str] = []
        for index, (position, points) in enumerate(LAYOUT):
            pid = f"t{team_number}_{position}{index}"
            players[pid] = make_player(pid, position, team_name)
            ids.append(pid)
            projections.append(
                ProviderProjection(
                    provider="sleeper",
                    provider_id=pid,
                    name=pid,
                    team=team_name,
                    position=position,
                    week=15,
                    points=points,
                    scoring_note=scoring_note,
                    fetched_at=NOW,
                )
            )
        rosters.append(
            Roster(
                roster_id=team_number,
                owner_id=f"owner{team_number}",
                player_ids=ids,
                starters=ids[:7],
                wins=0,
                losses=0,
                points_for=0.0,
            )
        )
    matchups = [
        Matchup(
            week=15,
            roster_id=1,
            matchup_id=1,
            players=rosters[0].player_ids,
            starters=rosters[0].starters,
            players_points={},
        ),
        Matchup(
            week=15,
            roster_id=2,
            matchup_id=1,
            players=rosters[1].player_ids,
            starters=rosters[1].starters,
            players_points={},
        ),
    ]
    schedule = [
        ScheduleGame(week=15, game_id="g1", home="SEA", away="DEN"),
        ScheduleGame(week=14, game_id="g0", home="BUF", away="NYJ"),
    ]
    team_stats = [
        _team_stats_row("SEA", "DEN", 13, 35, 2, 30.0, 20, -5.0),
        _team_stats_row("SEA", "DEN", 14, 35, 2, 30.0, 20, -5.0),
        _team_stats_row("DEN", "SEA", 13, 30, 1, -5.0, 25, 30.0),
        _team_stats_row("DEN", "SEA", 14, 30, 1, -5.0, 25, 30.0),
        _team_stats_row("SEA", "OLD", 13, 35, 2, 999.0, 20, 999.0, season=2025),
        _team_stats_row("SEA", "FUTURE", 15, 35, 2, 999.0, 20, 999.0),
    ]
    manifest = SnapshotManifest(
        snapshot_id="matchup-test",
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
        rosters=rosters,
        matchups=matchups,
        schedule=schedule,
        kickoffs={},
        projections=projections,
        team_stats=team_stats,
        user_roster_id=1,
    )


def test_build_defense_ratings_filters_and_factors() -> None:
    snapshot = build_matchup_snapshot()
    ratings = build_defense_ratings(snapshot)
    assert "OLD" not in ratings
    assert "FUTURE" not in ratings
    den = ratings["DEN"]
    sea = ratings["SEA"]
    assert den.games == 2
    assert den.pass_factor > 1.0
    assert den.rush_factor < 1.0
    assert sea.pass_factor < 1.0
    assert sea.rush_factor > 1.0
    assert opponent_map(snapshot) == {"SEA": "DEN", "DEN": "SEA"}
    assert matchup_factor("QB", "DEN", ratings) == pytest.approx(den.pass_factor)
    assert matchup_factor("WR", "DEN", ratings) == pytest.approx(den.pass_factor)
    assert matchup_factor("TE", "DEN", ratings) == pytest.approx(den.pass_factor)
    assert matchup_factor("RB", "DEN", ratings) == pytest.approx(den.rush_factor)
    assert matchup_factor("K", "DEN", ratings) == 1.0
    assert matchup_factor("DEF", "DEN", ratings) == 1.0
    assert matchup_factor("QB", "UNKNOWN", ratings) == 1.0
    assert matchup_factor("QB", None, ratings) == 1.0


def test_projections_and_start_sit_report_use_matchup() -> None:
    snapshot = build_matchup_snapshot()
    ratings = build_defense_ratings(snapshot)
    artifact = make_artifact(pools={"default": [0.0]}, sigma_default=0.0)
    projections = build_projections(snapshot, artifact)
    qb = projections["t1_QB0"]
    assert qb.consensus_mean == pytest.approx(20.0)
    assert qb.matchup_opponent == "DEN"
    assert qb.matchup_factor == pytest.approx(ratings["DEN"].pass_factor)
    assert qb.consensus_mean is not None
    assert qb.mean == pytest.approx(qb.consensus_mean * qb.matchup_factor)
    rb = projections["t1_RB1"]
    assert rb.consensus_mean == pytest.approx(15.0)
    assert rb.matchup_opponent == "DEN"
    assert rb.matchup_factor == pytest.approx(ratings["DEN"].rush_factor)
    assert rb.consensus_mean is not None
    assert rb.mean == pytest.approx(rb.consensus_mean * rb.matchup_factor)
    kicker = projections["t1_K6"]
    assert kicker.matchup_factor == 1.0
    assert kicker.mean == pytest.approx(kicker.consensus_mean)
    model = DistributionModel(artifact)
    decisions = decide_lineup(snapshot, model, NOW, 100, 1)
    lineup = decisions[0]
    rows = lineup.evidence["matchup_start_sit"]
    assert isinstance(rows, list)
    assert rows
    assert any(row.endswith("|START") for row in rows)
    assert any(row.endswith("|SIT") for row in rows)
    assert any("|soft|" in row for row in rows)
    assert any("|tough|" in row for row in rows)
    assert "matchup-adjusted projections applied" in lineup.rationale
    report = render_weekly_report(
        snapshot=snapshot,
        as_of=NOW,
        decisions=decisions,
        manifest={"run_id": "test"},
        blocked_reasons=[],
    )
    assert "## Start/Sit" in report
    assert "matchup=soft" in report
    assert "matchup=tough" in report
    assert "matchup data unavailable" not in report
    plain = snapshot.model_copy(update={"team_stats": []})
    plain_projections = build_projections(plain, artifact)
    assert plain_projections["t1_QB0"].matchup_factor == 1.0
    assert plain_projections["t1_QB0"].matchup_opponent is None
    assert plain_projections["t1_QB0"].mean == pytest.approx(
        plain_projections["t1_QB0"].consensus_mean
    )
    plain_decisions = decide_lineup(plain, model, NOW, 100, 1)
    assert "matchup_start_sit" not in plain_decisions[0].evidence
    plain_report = render_weekly_report(
        snapshot=plain,
        as_of=NOW,
        decisions=plain_decisions,
        manifest={"run_id": "test"},
        blocked_reasons=[],
    )
    assert "- matchup data unavailable" in plain_report
