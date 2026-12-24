from datetime import UTC, datetime

from ffkb.domain.models import (
    LeagueRules,
    Player,
    ProviderProjection,
    SnapshotManifest,
)
from ffkb.eval.backtest import _pre_kickoff_projections
from ffkb.ingest.snapshot import Snapshot

KICKOFF = datetime(2026, 10, 8, 23, 20, tzinfo=UTC)


def _rules() -> LeagueRules:
    return LeagueRules(
        season=2026,
        league_id="L",
        num_teams=2,
        roster_positions=["QB", "BN"],
        scoring_settings={"pass_td": 4.0},
        playoff_teams=2,
        playoff_week_start=2,
        trade_deadline=None,
        waiver_type="faab",
    )


def _player(pid: str, team: str) -> Player:
    return Player(
        player_id=pid,
        name=pid,
        team=team,
        position="QB",
        status="ACTIVE",
        bye_week=None,
    )


def _record(pid: str, team: str | None, fetched: datetime) -> ProviderProjection:
    return ProviderProjection(
        provider="firefantasy",
        provider_id=pid,
        name=pid,
        team=team,
        position="QB",
        week=5,
        points=10.0,
        scoring_note="ffkb-scoring:test",
        fetched_at=fetched,
    )


def _snapshot(records: list[ProviderProjection], kickoffs: dict[str, datetime]) -> Snapshot:
    players = {f"p{i}": _player(f"p{i}", record.team or "UNK") for i, record in enumerate(records)}
    manifest = SnapshotManifest(
        snapshot_id="censor-unit",
        season=2026,
        week=5,
        created_at=datetime(2026, 10, 8, 12, 0, tzinfo=UTC),
        league=_rules(),
        source_files={},
        complete=True,
        blocked_reasons=[],
    )
    return Snapshot(
        manifest=manifest,
        players=players,
        kickoffs=kickoffs,
        projections=records,
    )


def test_post_kickoff_projection_is_censored_and_pre_kickoff_control_retained() -> None:
    pre = _record("p0", "DAL", datetime(2026, 10, 8, 12, 0, tzinfo=UTC))
    post = _record("p1", "TB", datetime(2026, 10, 10, 7, 49, tzinfo=UTC))
    bound = _record("p2", "DAL", KICKOFF)
    snapshot = _snapshot(
        [pre, post, bound],
        {"DAL": KICKOFF, "TB": KICKOFF},
    )
    kept = _pre_kickoff_projections(snapshot)
    kept_ids = {record.provider_id for record in kept.projections}
    assert kept_ids == {"p0"}
    assert post not in kept.projections
    assert bound not in kept.projections


def test_missing_kickoff_is_conservatively_excluded() -> None:
    unknown_team = _record("p3", "DAL", datetime(2026, 10, 6, 12, 0, tzinfo=UTC))
    teamless = _record("p4", None, datetime(2026, 10, 6, 12, 0, tzinfo=UTC))
    snapshot = _snapshot([unknown_team, teamless], {"TB": KICKOFF})
    kept = _pre_kickoff_projections(snapshot)
    assert kept.projections == []


def test_missing_kickoff_never_kept_even_when_fetched_early() -> None:
    early = _record("p5", "DAL", datetime(2026, 10, 6, 12, 0, tzinfo=UTC))
    snapshot = _snapshot([early], {})
    kept = _pre_kickoff_projections(snapshot)
    assert kept.projections == []


def test_date_only_kickoff_censors_same_day_and_next_day_fetches() -> None:
    date_only = datetime(2026, 10, 8, 0, 0, tzinfo=UTC)
    before_game = _record("p6", "DAL", datetime(2026, 10, 7, 23, 59, tzinfo=UTC))
    same_day = _record("p7", "DAL", datetime(2026, 10, 8, 15, 0, tzinfo=UTC))
    next_day = _record("p8", "DAL", datetime(2026, 10, 9, 0, 0, tzinfo=UTC))
    snapshot = _snapshot([before_game, same_day, next_day], {"DAL": date_only})
    kept = _pre_kickoff_projections(snapshot)
    kept_ids = {record.provider_id for record in kept.projections}
    assert kept_ids == {"p6"}
    assert same_day not in kept.projections
    assert next_day not in kept.projections


def test_date_only_kickoff_no_exact_time_means_no_same_day_claim() -> None:
    date_only = datetime(2026, 10, 8, 0, 0, tzinfo=UTC)
    at_game_day_start = _record("p9", "DAL", datetime(2026, 10, 8, 0, 0, tzinfo=UTC))
    snapshot = _snapshot([at_game_day_start], {"DAL": date_only})
    kept = _pre_kickoff_projections(snapshot)
    assert kept.projections == []


def test_time_precise_kickoff_still_censors_after_exact_time() -> None:
    precise = datetime(2026, 10, 8, 20, 15, tzinfo=UTC)
    before = _record("p8", "DAL", datetime(2026, 10, 8, 20, 14, tzinfo=UTC))
    after = _record("p9", "DAL", datetime(2026, 10, 8, 20, 15, tzinfo=UTC))
    snapshot = _snapshot([before, after], {"DAL": precise})
    kept = _pre_kickoff_projections(snapshot)
    assert [record.provider_id for record in kept.projections] == ["p8"]
