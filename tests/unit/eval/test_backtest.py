from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from ffkb.decide.lineup import decide_lineup, select_lineup
from ffkb.domain.lineup import Lineup
from ffkb.domain.models import (
    LeagueRules,
    Matchup,
    Player,
    PlayerStatus,
    PlayerWeekProjection,
    ProviderProjection,
    Roster,
    SnapshotManifest,
)
from ffkb.eval.backtest import (
    BACKTEST_SAMPLES,
    _evaluate_games,
    _evaluate_live_decision,
    _evaluate_regret,
    _pick_legacy_point_policy,
    _pick_written_rule,
    run_backtest,
)
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel
from tests.unit.model.test_model import make_artifact

WEEK = 7
CREATED_AT = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)


def test_regret_policy_uses_head_to_head_win_probability() -> None:
    players = [_make_player("high"), _make_player("low"), _make_player("opponent")]
    rosters = [
        Roster(roster_id=1, owner_id="o1", player_ids=["high", "low"], starters=["high"]),
        Roster(roster_id=2, owner_id="o2", player_ids=["opponent"], starters=["opponent"]),
    ]
    snapshot = _make_snapshot(
        players,
        rosters,
        matchups=[
            Matchup(
                week=WEEK,
                roster_id=1,
                matchup_id=1,
                players=["high", "low"],
                starters=["high"],
                players_points={},
            ),
            Matchup(
                week=WEEK,
                roster_id=2,
                matchup_id=1,
                players=["opponent"],
                starters=["opponent"],
                players_points={},
            ),
        ],
        actual_points={"high": 0.0, "low": 20.0, "opponent": 0.0},
    )
    projections = {
        "high": _make_projection("high", 15.0),
        "low": _make_projection("low", 11.0),
        "opponent": _make_projection("opponent", 10.0),
    }
    draws = np.array([[0.0, 11.0, 10.0], [30.0, 11.0, 10.0]])
    assert draws[:, 0].mean() > draws[:, 1].mean()
    model: Any = _FixedDrawsModel(draws)
    regrets = _evaluate_regret(snapshot, projections, model, 17)
    assert regrets["legacy_point_policy"][1] == pytest.approx(20.0)
    assert regrets["live_selector"][1] == pytest.approx(0.0)


def test_named_lineup_selectors_use_point_and_win_probability_objectives() -> None:
    high = Lineup(slot_players=(("QB", "high"),))
    low = Lineup(slot_players=(("QB", "low"),))
    lineups = [high, low]
    draws = np.array([[0.0, 11.0], [30.0, 11.0]])
    opponent_scores = np.array([10.0, 10.0])

    assert _pick_legacy_point_policy(lineups, {"high": 15.0, "low": 11.0}) == high
    assert select_lineup(lineups, draws, ["high", "low"], opponent_scores) == low


def test_select_lineup_breaks_win_probability_ties_on_expected_points() -> None:
    higher_points = Lineup(slot_players=(("QB", "higher"),))
    lower_points = Lineup(slot_players=(("QB", "lower"),))
    draws = np.array([[12.0, 11.0], [2.0, 1.0], [12.0, 11.0], [2.0, 1.0]])
    opponent_scores = np.array([10.0, 10.0, 10.0, 10.0])
    wins = draws > opponent_scores[:, None]
    assert wins[:, 0].sum() == wins[:, 1].sum()
    assert draws[:, 0].mean() > draws[:, 1].mean()

    picked = select_lineup(
        [lower_points, higher_points], draws, ["higher", "lower"], opponent_scores
    )
    assert picked == higher_points


def _make_rules() -> LeagueRules:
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


def _make_player(
    player_id: str,
    *,
    status: PlayerStatus = "ACTIVE",
    bye_week: int | None = None,
    team: str = "AAA",
) -> Player:
    return Player(
        player_id=player_id,
        name=player_id,
        team=team,
        position="QB",
        status=status,
        bye_week=bye_week,
    )


def _make_projection(
    player_id: str,
    mean: float,
    *,
    availability: float = 1.0,
    status: str = "consensus",
    source_means: dict[str, float] | None = None,
) -> PlayerWeekProjection:
    sources = dict(source_means or {})
    return PlayerWeekProjection(
        player_id=player_id,
        week=WEEK,
        mean=mean,
        source_means=sources,
        source_count=len(sources),
        agreement_sd=None,
        availability_probability=availability,
        projection_status=status,
    )


def _make_snapshot(
    players: list[Player],
    rosters: list[Roster],
    *,
    matchups: list[Matchup] | None = None,
    actual_points: dict[str, float] | None = None,
) -> Snapshot:
    manifest = SnapshotManifest(
        snapshot_id="backtest-unit",
        season=2026,
        week=WEEK,
        created_at=datetime(2026, 10, 25, 12, 0, tzinfo=UTC),
        league=_make_rules(),
        source_files={},
        complete=True,
        blocked_reasons=[],
    )
    return Snapshot(
        manifest=manifest,
        players={player.player_id: player for player in players},
        rosters=rosters,
        matchups=matchups or [],
        actual_points=dict(actual_points or {}),
    )


def test_regret_selection_respects_availability_and_weights_questionable() -> None:
    players = [
        _make_player("out_active"),
        _make_player("out_benched", status="OUT"),
        _make_player("bye_active"),
        _make_player("bye_benched", bye_week=WEEK),
        _make_player("none_active"),
        _make_player("none_benched"),
        _make_player("q_active"),
        _make_player("q_questionable", status="QUESTIONABLE"),
    ]
    rosters = [
        Roster(
            roster_id=1,
            owner_id="o1",
            player_ids=["out_active", "out_benched"],
            starters=["out_active"],
        ),
        Roster(
            roster_id=2,
            owner_id="o2",
            player_ids=["bye_active", "bye_benched"],
            starters=["bye_active"],
        ),
        Roster(
            roster_id=3,
            owner_id="o3",
            player_ids=["none_active", "none_benched"],
            starters=["none_active"],
        ),
        Roster(
            roster_id=4,
            owner_id="o4",
            player_ids=["q_active", "q_questionable"],
            starters=["q_active"],
        ),
    ]
    projections = {
        "out_active": _make_projection("out_active", 5.0),
        "out_benched": _make_projection("out_benched", 20.0, availability=0.0),
        "bye_active": _make_projection("bye_active", 5.0),
        "bye_benched": _make_projection("bye_benched", 20.0),
        "none_active": _make_projection("none_active", 5.0),
        "none_benched": _make_projection("none_benched", 20.0, status="none"),
        "q_active": _make_projection("q_active", 10.0, source_means={"sleeper": 10.0}),
        "q_questionable": _make_projection(
            "q_questionable", 12.0, availability=0.75, source_means={"sleeper": 12.0}
        ),
    }
    actual_points = {
        "out_active": 4.0,
        "out_benched": 0.0,
        "bye_active": 4.0,
        "bye_benched": 0.0,
        "none_active": 4.0,
        "none_benched": 0.0,
        "q_active": 10.0,
        "q_questionable": 20.0,
    }
    snapshot = _make_snapshot(players, rosters, actual_points=actual_points)
    draws = np.array([[0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 10.0, 9.0]])
    model: Any = _FixedDrawsModel(draws)
    regrets = _evaluate_regret(snapshot, projections, model, 17)
    for roster_id in (1, 2, 3):
        for method in ("legacy_point_policy", "live_selector", "written_rule", "sleeper_raw"):
            assert regrets[method][roster_id] == pytest.approx(0.0)
    for method in ("legacy_point_policy", "live_selector", "written_rule", "sleeper_raw"):
        assert regrets[method][4] == pytest.approx(10.0)


def test_pick_written_rule_weights_availability() -> None:
    questionable_lineup = Lineup(slot_players=(("QB", "questionable"),))
    active_lineup = Lineup(slot_players=(("QB", "active"),))
    picked = _pick_written_rule(
        [questionable_lineup, active_lineup],
        {"questionable": 18.0, "active": 16.0},
        (),
        {"questionable": 0.75, "active": 1.0},
    )
    assert picked == active_lineup


def _live_projection(player_id: str, points: float, team: str) -> ProviderProjection:
    return ProviderProjection(
        provider="sleeper",
        provider_id=player_id,
        name=player_id,
        team=team,
        position="QB",
        week=WEEK,
        points=points,
        scoring_note=None,
        fetched_at=CREATED_AT,
    )


def _make_live_fixture(
    *,
    set_points: float,
    bench_points: float,
    opp_points: float,
    matchup_starters: list[str],
    set_status: PlayerStatus = "ACTIVE",
    bench_status: PlayerStatus = "ACTIVE",
    actual_points: dict[str, float],
) -> Snapshot:
    players = [
        _make_player("q_set", status=set_status),
        _make_player("q_bench", status=bench_status),
        _make_player("opp_q", team="BBB"),
    ]
    projections = [
        _live_projection("q_set", set_points, "AAA"),
        _live_projection("q_bench", bench_points, "AAA"),
        _live_projection("opp_q", opp_points, "BBB"),
    ]
    manifest = SnapshotManifest(
        snapshot_id="backtest-live",
        season=2026,
        week=WEEK,
        created_at=CREATED_AT,
        league=_make_rules(),
        source_files={},
        complete=True,
        blocked_reasons=[],
    )
    return Snapshot(
        manifest=manifest,
        players={player.player_id: player for player in players},
        rosters=[
            Roster(
                roster_id=1,
                owner_id="o1",
                player_ids=["q_set", "q_bench"],
                starters=["q_set"],
            ),
            Roster(roster_id=2, owner_id="o2", player_ids=["opp_q"], starters=["opp_q"]),
        ],
        matchups=[
            Matchup(
                week=WEEK,
                roster_id=1,
                matchup_id=1,
                players=["q_set", "q_bench"],
                starters=matchup_starters,
                players_points={},
            ),
            Matchup(
                week=WEEK,
                roster_id=2,
                matchup_id=1,
                players=["opp_q"],
                starters=["opp_q"],
                players_points={},
            ),
        ],
        actual_points=dict(actual_points),
        projections=projections,
    )


def _deterministic_model() -> DistributionModel:
    return DistributionModel(make_artifact(pools={"default": [0.0]}, sigma_default=0.0))


def test_live_decision_executes_recommend_pick_through_decide_lineup() -> None:
    snapshot = _make_live_fixture(
        set_points=10.0,
        bench_points=25.0,
        opp_points=15.0,
        matchup_starters=["q_set"],
        actual_points={"q_set": 3.0, "q_bench": 1.0, "opp_q": 0.0},
    )
    model = _deterministic_model()
    live = _evaluate_live_decision(snapshot, model, 99)
    direct = decide_lineup(
        snapshot.model_copy(update={"user_roster_id": 1}),
        model,
        as_of=CREATED_AT,
        n=BACKTEST_SAMPLES,
        seed=99,
    )[0]
    assert live.statuses[1] == "RECOMMEND"
    assert live.executed[1] == direct.player_ids == ["q_bench"]
    assert live.regrets[1] == pytest.approx(2.0)
    assert live.regrets[2] == pytest.approx(0.0)
    assert live.blocked_rosters == []


def test_live_decision_hold_executes_as_set_lineup() -> None:
    snapshot = _make_live_fixture(
        set_points=10.0,
        bench_points=25.0,
        opp_points=0.0,
        matchup_starters=["q_set"],
        actual_points={"q_set": 2.0, "q_bench": 0.0, "opp_q": 0.0},
    )
    live = _evaluate_live_decision(snapshot, _deterministic_model(), 99)
    assert live.statuses[1] == "HOLD"
    assert live.executed[1] == ["q_set"]
    assert live.regrets[1] == pytest.approx(0.0)


def test_live_decision_omits_and_counts_blocked_rosters() -> None:
    snapshot = _make_live_fixture(
        set_points=10.0,
        bench_points=25.0,
        opp_points=15.0,
        matchup_starters=["q_set"],
        set_status="OUT",
        bench_status="OUT",
        actual_points={"q_set": 3.0, "q_bench": 1.0, "opp_q": 0.0},
    )
    live = _evaluate_live_decision(snapshot, _deterministic_model(), 99)
    assert live.statuses[1] == "BLOCKED"
    assert live.blocked_rosters == [1]
    assert 1 not in live.regrets
    assert 1 not in live.executed
    assert live.statuses[2] == "HOLD"
    assert live.regrets[2] == pytest.approx(0.0)


def test_live_decision_executed_lineup_ignores_actual_points() -> None:
    snapshot = _make_live_fixture(
        set_points=10.0,
        bench_points=25.0,
        opp_points=15.0,
        matchup_starters=["q_set"],
        actual_points={"q_set": 3.0, "q_bench": 1.0, "opp_q": 0.0},
    )
    model = _deterministic_model()
    first = _evaluate_live_decision(snapshot, model, 99)
    other = snapshot.model_copy(
        update={"actual_points": {"q_set": -50.0, "q_bench": 500.0, "opp_q": 12.0}}
    )
    second = _evaluate_live_decision(other, model, 99)
    assert second.statuses == first.statuses
    assert second.executed == first.executed


def test_live_decision_is_deterministic() -> None:
    snapshot = _make_live_fixture(
        set_points=10.0,
        bench_points=25.0,
        opp_points=15.0,
        matchup_starters=["q_set"],
        actual_points={"q_set": 3.0, "q_bench": 1.0, "opp_q": 0.0},
    )
    model = _deterministic_model()
    first = _evaluate_live_decision(snapshot, model, 99)
    second = _evaluate_live_decision(snapshot, model, 99)
    assert first == second


def test_live_decision_calls_real_decide_lineup_with_live_inputs(monkeypatch: Any) -> None:
    snapshot = _make_live_fixture(
        set_points=10.0,
        bench_points=25.0,
        opp_points=15.0,
        matchup_starters=["q_set"],
        actual_points={"q_set": 3.0, "q_bench": 1.0, "opp_q": 0.0},
    )
    model = _deterministic_model()
    real = decide_lineup
    calls: list[tuple[int, datetime, int, int]] = []

    def spy(
        live_snapshot: Snapshot,
        lineup_model: Any,
        *,
        as_of: datetime,
        n: int,
        seed: int,
    ) -> Any:
        assert live_snapshot.user_roster_id is not None
        calls.append((live_snapshot.user_roster_id, as_of, n, seed))
        return real(live_snapshot, lineup_model, as_of=as_of, n=n, seed=seed)

    monkeypatch.setattr("ffkb.eval.backtest.decide_lineup", spy)
    live = _evaluate_live_decision(snapshot, model, 99)
    assert calls == [
        (1, CREATED_AT, BACKTEST_SAMPLES, 99),
        (2, CREATED_AT, BACKTEST_SAMPLES, 99),
    ]
    assert live.statuses[1] == "RECOMMEND"


def test_run_backtest_reports_live_decision(tmp_path: Path) -> None:
    fixture = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "backtest"
    payload = json.loads((fixture / "dataset.json").read_text())
    payload["evaluation_weeks"] = [5]
    payload["snapshots"] = {"5": "snapshots/week5"}
    (tmp_path / "dataset.json").write_text(json.dumps(payload))
    shutil.copytree(fixture / "snapshots" / "week5", tmp_path / "snapshots" / "week5")
    result = run_backtest(tmp_path)
    assert "live_decision" in result.metrics["regret_totals"]
    assert "live_decision" in result.metrics["weekly_regret"][5]
    assert "live_decision_blocked" in result.metrics


class _FixedDrawsModel:
    def __init__(self, draws: np.ndarray) -> None:
        self.draws = draws

    def sample(
        self,
        snapshot: Snapshot,
        projections: dict[str, Any],
        n: int,
        seed: int,
    ) -> np.ndarray:
        return self.draws


def test_game_evaluation_uses_fixed_starters_and_expected_margin() -> None:
    players = [
        _make_player("a_starter", team="AAA"),
        _make_player("a_bench", team="AAA"),
        _make_player("b_starter", team="BBB"),
        _make_player("b_bench", team="BBB"),
    ]
    rosters = [
        Roster(
            roster_id=1,
            owner_id="o1",
            player_ids=["a_starter", "a_bench"],
            starters=["a_starter"],
        ),
        Roster(
            roster_id=2,
            owner_id="o2",
            player_ids=["b_starter", "b_bench"],
            starters=["b_starter"],
        ),
    ]
    matchups = [
        Matchup(
            week=WEEK,
            roster_id=1,
            matchup_id=1,
            players=["a_starter", "a_bench"],
            starters=["a_starter"],
            players_points={},
        ),
        Matchup(
            week=WEEK,
            roster_id=2,
            matchup_id=1,
            players=["b_starter", "b_bench"],
            starters=["b_starter"],
            players_points={},
        ),
    ]
    projections = {
        "a_starter": _make_projection("a_starter", 3.0),
        "a_bench": _make_projection("a_bench", 100.0),
        "b_starter": _make_projection("b_starter", 2.0),
        "b_bench": _make_projection("b_bench", 50.0),
    }
    snapshot = _make_snapshot(
        players,
        rosters,
        matchups=matchups,
        actual_points={"a_starter": 15.0, "b_starter": 10.0, "a_bench": 30.0},
    )
    draws = np.array(
        [
            [0.0, 10.0, 0.0, 8.0],
            [20.0, 0.0, 0.0, 8.0],
        ],
        dtype=np.float64,
    )
    model: Any = _FixedDrawsModel(draws)
    first = _evaluate_games(snapshot, projections, model, 11)
    second = _evaluate_games(snapshot, projections, model, 11)
    assert first == second
    assert len(first) == 1
    row = first[0]
    assert row["prob"] == pytest.approx(0.5)
    assert row["margin"] == pytest.approx(1.0)
    assert row["outcome"] == pytest.approx(1.0)
