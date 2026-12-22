from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ffkb.decide.waiver import decide_waivers, roster_is_legal
from ffkb.domain.models import (
    LeagueRules,
    Matchup,
    Player,
    Position,
    ProviderProjection,
    Recommendation,
    Roster,
    SnapshotManifest,
)
from ffkb.ingest.snapshot import Snapshot, scoring_note_for_rules
from ffkb.model.calibrate import CalibrationArtifact, SigmaPower
from ffkb.model.distribution import DistributionModel

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
POSITIONS = ["QB", "RB", "WR", "TE", "K", "DEF"]


def make_rules(**updates: Any) -> LeagueRules:
    base: dict[str, Any] = {
        "season": 2026,
        "league_id": "L",
        "num_teams": 2,
        "roster_positions": ["QB", "RB", "WR", "BN"],
        "scoring_settings": {
            "rec": 1.0,
            "rush_yd": 0.1,
            "rush_td": 6.0,
            "pass_yd": 0.04,
            "pass_td": 4.0,
            "pass_int": -1.0,
        },
        "playoff_teams": 2,
        "playoff_week_start": 1,
        "trade_deadline": None,
        "waiver_type": "rolling",
    }
    base.update(updates)
    return LeagueRules.model_validate(base)


def make_artifact() -> CalibrationArtifact:
    sigma_power = {
        position: SigmaPower(a=0.0, b=0.0, r2=1.0, n=10, season_min=2025, season_max=2026)
        for position in POSITIONS
    }
    return CalibrationArtifact(
        source_mae={},
        source_mae_obs={},
        sigma_power=sigma_power,
        residual_pools={"default": [0.0]},
        mean_thresholds={},
        pair_correlations={a: {b: 1.0 if a == b else 0.0 for b in POSITIONS} for a in POSITIONS},
        scoring_hash="test",
        train_seasons=[2026],
        through_week=6,
    )


def make_player(player_id: str, position: Position, team: str = "SEA") -> Player:
    return Player(
        player_id=player_id,
        name=player_id,
        team=team,
        position=position,
        status="ACTIVE",
        bye_week=None,
    )


def add_projections(
    projections: list[ProviderProjection],
    scoring_note: str,
    player_id: str,
    position: Position,
    points: float,
) -> None:
    for provider in ("sleeper", "fantasypros"):
        projections.append(
            ProviderProjection(
                provider=provider,
                provider_id=player_id,
                name=player_id,
                team="SEA",
                position=position,
                week=7,
                points=points,
                scoring_note=scoring_note,
                fetched_at=NOW,
            )
        )


def make_snapshot(
    *,
    roster_positions: list[str],
    user: list[tuple[str, Position, float]],
    opponent: list[tuple[str, Position, float]],
    candidates: list[tuple[str, Position, float]],
) -> Snapshot:
    rules = make_rules(roster_positions=roster_positions)
    scoring_note = scoring_note_for_rules(rules)
    players: dict[str, Player] = {}
    projections: list[ProviderProjection] = []
    for specs in (user, opponent, candidates):
        for player_id, position, points in specs:
            players[player_id] = make_player(player_id, position)
            add_projections(projections, scoring_note, player_id, position, points)
    user_ids = [player_id for player_id, _, _ in user]
    opponent_ids = [player_id for player_id, _, _ in opponent]
    rosters = [
        Roster(
            roster_id=1,
            owner_id="owner1",
            player_ids=user_ids,
            starters=user_ids,
            wins=0,
            losses=0,
            points_for=0.0,
        ),
        Roster(
            roster_id=2,
            owner_id="owner2",
            player_ids=opponent_ids,
            starters=opponent_ids,
            wins=0,
            losses=0,
            points_for=0.0,
        ),
    ]
    matchups = [
        Matchup(
            week=7,
            roster_id=1,
            matchup_id=1,
            players=user_ids,
            starters=user_ids,
            players_points={},
        ),
        Matchup(
            week=7,
            roster_id=2,
            matchup_id=1,
            players=opponent_ids,
            starters=opponent_ids,
            players_points={},
        ),
    ]
    manifest = SnapshotManifest(
        snapshot_id="test-w7",
        season=2026,
        week=7,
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
        kickoffs={},
        state_week=7,
        state_season=2026,
        projections=projections,
        user_roster_id=1,
    )


def run_waivers(snapshot: Snapshot, seed: int = 1, n: int = 50) -> list[Recommendation]:
    model = DistributionModel(make_artifact())
    return decide_waivers(snapshot, model, NOW, n, seed, run_id="waiver-test")


def test_no_positive_gain_moves_returns_empty() -> None:
    snapshot = make_snapshot(
        roster_positions=["QB", "RB", "WR", "BN"],
        user=[("q1", "QB", 20.0), ("r1", "RB", 5.0), ("w1", "WR", 5.0), ("b1", "WR", 1.0)],
        opponent=[
            ("oq", "QB", 10.0),
            ("or1", "RB", 10.0),
            ("ow", "WR", 10.0),
            ("ob", "WR", 1.0),
        ],
        candidates=[("fa", "WR", 2.0), ("fb", "WR", 4.0)],
    )
    assert run_waivers(snapshot) == []


def test_zero_gain_moves_filtered_before_simulation() -> None:
    snapshot = make_snapshot(
        roster_positions=["QB", "RB", "WR", "BN"],
        user=[("q1", "QB", 20.0), ("r1", "RB", 5.0), ("w1", "WR", 5.0), ("b1", "WR", 1.0)],
        opponent=[
            ("oq", "QB", 12.0),
            ("or1", "RB", 10.0),
            ("ow", "WR", 10.0),
            ("ob", "WR", 1.0),
        ],
        candidates=[("fp", "WR", 10.0), ("fq", "WR", 8.0), ("fz", "WR", 5.0)],
    )
    recs = run_waivers(snapshot)
    assert sorted(rec.player_ids[0] for rec in recs) == ["fp", "fq"]
    evidence = recs[0].evidence
    assert evidence["candidates_considered"] == 3
    assert evidence["legal_moves_considered"] == 2
    assert evidence["simulated_moves"] == 2


def test_conflicting_recommendable_moves_downgraded_to_hold() -> None:
    snapshot = make_snapshot(
        roster_positions=["QB", "RB", "WR", "BN"],
        user=[("q1", "QB", 20.0), ("r1", "RB", 4.0), ("w1", "WR", 5.0), ("b1", "WR", 8.0)],
        opponent=[
            ("oq", "QB", 14.0),
            ("or1", "RB", 13.0),
            ("ow", "WR", 13.0),
            ("ob", "WR", 1.0),
        ],
        candidates=[("fa", "WR", 20.0), ("fb", "WR", 19.0), ("fc", "RB", 30.0)],
    )
    recs = run_waivers(snapshot)
    by_add = {rec.player_ids[0]: rec for rec in recs}
    assert set(by_add) == {"fa", "fb", "fc"}
    assert by_add["fa"].status == "RECOMMEND"
    assert by_add["fc"].status == "RECOMMEND"
    conflicted = by_add["fb"]
    assert conflicted.status == "HOLD"
    expected_conflict = f"conflict=drop w1 already accepted in {by_add['fa'].decision_id}"
    assert expected_conflict in conflicted.rationale
    accepted_roster = ["q1", "r1", "w1", "b1"]
    for rec in recs:
        if rec.status == "RECOMMEND":
            accepted_roster = [pid for pid in accepted_roster if pid != rec.partner_player_ids[0]]
            accepted_roster.append(rec.player_ids[0])
    assert roster_is_legal(snapshot, accepted_roster)
    again = run_waivers(snapshot)
    assert [rec.model_dump() for rec in again] == [rec.model_dump() for rec in recs]
