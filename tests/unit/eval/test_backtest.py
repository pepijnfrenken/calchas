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
    _evaluate_realized_wins,
    _evaluate_regret,
    _pick_legacy_point_policy,
    _pick_written_rule,
    run_backtest,
)
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel
from tests.unit.model.test_model import make_artifact

WEEK = 7
REALIZED_KEYS = (
    "realized_wins",
    "realized_losses",
    "realized_ties",
    "forgone_win_regret",
    "win_evaluated_rosters",
)
REALIZED_POLICIES = (
    "legacy_point_policy",
    "live_selector",
    "written_rule",
    "sleeper_raw",
    "live_decision",
)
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


def _realized_fixture(
    groups: list[tuple[int, str, str, str]],
    actual: dict[str, float],
    *,
    means: dict[str, float] | None = None,
    starters: dict[int, list[str]] | None = None,
    matchup_rosters: set[int] | None = None,
) -> tuple[Snapshot, dict[str, Any]]:
    resolved_means = dict(means or {})
    players: list[Player] = []
    rosters: list[Roster] = []
    matchups: list[Matchup] = []
    projections: dict[str, PlayerWeekProjection] = {}
    next_roster_id = 1
    for matchup_id, pick, bench, opp in groups:
        offense_id = next_roster_id
        defense_id = next_roster_id + 1
        next_roster_id += 2
        offense_starters = starters.get(offense_id, [pick]) if starters else [pick]
        opp_bench = f"{opp}_bench"
        players.extend(
            [
                _make_player(pick, team=f"T{offense_id}"),
                _make_player(bench, team=f"T{offense_id}"),
                _make_player(opp, team=f"T{defense_id}"),
                _make_player(opp_bench, team=f"T{defense_id}"),
            ]
        )
        rosters.append(
            Roster(
                roster_id=offense_id,
                owner_id=f"o{offense_id}",
                player_ids=[pick, bench],
                starters=offense_starters,
            )
        )
        rosters.append(
            Roster(
                roster_id=defense_id,
                owner_id=f"o{defense_id}",
                player_ids=[opp, opp_bench],
                starters=[opp],
            )
        )
        if matchup_rosters is None or offense_id in matchup_rosters:
            matchups.append(
                Matchup(
                    week=WEEK,
                    roster_id=offense_id,
                    matchup_id=matchup_id,
                    players=[pick, bench],
                    starters=offense_starters,
                    players_points={},
                )
            )
        if matchup_rosters is None or defense_id in matchup_rosters:
            matchups.append(
                Matchup(
                    week=WEEK,
                    roster_id=defense_id,
                    matchup_id=matchup_id,
                    players=[opp, opp_bench],
                    starters=[opp],
                    players_points={},
                )
            )
        for player_id, default in (
            (pick, 20.0),
            (bench, 11.0),
            (opp, 10.0),
            (opp_bench, 5.0),
        ):
            projections[player_id] = _make_projection(
                player_id, resolved_means.get(player_id, default)
            )
    snapshot = _make_snapshot(players, rosters, matchups=matchups, actual_points=actual)
    return snapshot, projections


def _flat_draws(snapshot: Snapshot, projections: dict[str, Any]) -> np.ndarray:
    return np.array(
        [[float(projections[pid].mean) for pid in sorted(snapshot.players)]],
        dtype=np.float64,
    )


def test_realized_wins_counts_win_loss_tie_separately() -> None:
    groups = [
        (1, "w_pick", "w_bench", "w_opp"),
        (2, "l_pick", "l_bench", "l_opp"),
        (3, "t_pick", "t_bench", "t_opp"),
    ]
    actual = {
        "w_pick": 20.0,
        "w_bench": 2.0,
        "w_opp": 10.0,
        "l_pick": 5.0,
        "l_bench": 2.0,
        "l_opp": 10.0,
        "t_pick": 10.0,
        "t_bench": 2.0,
        "t_opp": 10.0,
    }
    snapshot, projections = _realized_fixture(groups, actual)
    model: Any = _FixedDrawsModel(_flat_draws(snapshot, projections))
    first = _evaluate_realized_wins(snapshot, projections, model, 17)
    second = _evaluate_realized_wins(snapshot, projections, model, 17)
    for key in REALIZED_KEYS:
        assert set(first[key]) == set(REALIZED_POLICIES)
    assert first == second
    assert first["realized_wins"]["legacy_point_policy"] == 2
    assert first["realized_losses"]["legacy_point_policy"] == 2
    assert first["realized_ties"]["legacy_point_policy"] == 2
    assert first["win_evaluated_rosters"]["legacy_point_policy"] == 6
    assert first["forgone_win_regret"]["legacy_point_policy"] == pytest.approx(0.0)
    assert first["forgone_win_evaluated_rosters"]["legacy_point_policy"] == 2
    assert first["win_evaluated_rosters"]["live_decision"] == 0
    assert first["realized_wins"]["live_decision"] == 0


def test_realized_forgone_win_regret_full_on_loss_with_optimal_win() -> None:
    snapshot, projections = _realized_fixture(
        [(1, "g_pick", "g_bench", "g_opp")],
        {"g_pick": 5.0, "g_bench": 30.0, "g_opp": 10.0},
    )
    model: Any = _FixedDrawsModel(_flat_draws(snapshot, projections))
    result = _evaluate_realized_wins(snapshot, projections, model, 17)
    assert result["realized_losses"]["legacy_point_policy"] == 1
    assert result["realized_wins"]["legacy_point_policy"] == 1
    assert result["win_evaluated_rosters"]["legacy_point_policy"] == 2
    assert result["forgone_win_evaluated_rosters"]["legacy_point_policy"] == 1
    assert result["forgone_win_regret"]["legacy_point_policy"] == pytest.approx(1.0)


def test_realized_forgone_win_regret_half_on_tie_with_optimal_win() -> None:
    snapshot, projections = _realized_fixture(
        [(1, "g_pick", "g_bench", "g_opp")],
        {"g_pick": 10.0, "g_bench": 30.0, "g_opp": 10.0},
    )
    model: Any = _FixedDrawsModel(_flat_draws(snapshot, projections))
    result = _evaluate_realized_wins(snapshot, projections, model, 17)
    assert result["realized_ties"]["legacy_point_policy"] == 2
    assert result["win_evaluated_rosters"]["legacy_point_policy"] == 2
    assert result["forgone_win_evaluated_rosters"]["legacy_point_policy"] == 1
    assert result["forgone_win_regret"]["legacy_point_policy"] == pytest.approx(0.5)


def test_realized_forgone_win_regret_zero_when_optimal_loses_or_ties() -> None:
    groups = [
        (1, "a_pick", "a_bench", "a_opp"),
        (2, "b_pick", "b_bench", "b_opp"),
    ]
    actual = {
        "a_pick": 5.0,
        "a_bench": 8.0,
        "a_opp": 10.0,
        "b_pick": 10.0,
        "b_bench": 9.0,
        "b_opp": 10.0,
    }
    snapshot, projections = _realized_fixture(groups, actual)
    model: Any = _FixedDrawsModel(_flat_draws(snapshot, projections))
    result = _evaluate_realized_wins(snapshot, projections, model, 17)
    assert result["realized_losses"]["legacy_point_policy"] == 1
    assert result["realized_ties"]["legacy_point_policy"] == 2
    assert result["realized_wins"]["legacy_point_policy"] == 1
    assert result["win_evaluated_rosters"]["legacy_point_policy"] == 4
    assert result["forgone_win_evaluated_rosters"]["legacy_point_policy"] == 2
    assert result["forgone_win_regret"]["legacy_point_policy"] == pytest.approx(0.0)


def test_realized_opponent_score_uses_as_set_starters() -> None:
    snapshot, projections = _realized_fixture(
        [(1, "a_pick", "a_bench", "a_opp")],
        {"a_pick": 20.0, "a_bench": 2.0, "a_opp": 5.0, "a_opp_bench": 50.0},
    )
    model: Any = _FixedDrawsModel(_flat_draws(snapshot, projections))
    result = _evaluate_realized_wins(snapshot, projections, model, 17)
    assert result["realized_wins"]["legacy_point_policy"] == 1
    assert result["realized_losses"]["legacy_point_policy"] == 1
    assert result["win_evaluated_rosters"]["legacy_point_policy"] == 2
    assert result["forgone_win_evaluated_rosters"]["legacy_point_policy"] == 1
    assert result["forgone_win_regret"]["legacy_point_policy"] == pytest.approx(1.0)


def test_realized_wins_exclude_incomplete_cases_and_count_evaluated() -> None:
    groups = [
        (1, "m_pick", "m_bench", "m_opp"),
        (2, "n_pick", "n_bench", "n_opp"),
        (3, "o_pick", "o_bench", "o_opp"),
        (4, "p_pick", "p_bench", "p_opp"),
    ]
    actual = {
        "m_pick": 20.0,
        "m_bench": 2.0,
        "m_opp": 10.0,
        "n_pick": 20.0,
        "n_bench": 2.0,
        "o_bench": 2.0,
        "o_opp": 10.0,
        "p_pick": 20.0,
        "p_bench": 2.0,
        "p_opp": 10.0,
    }
    snapshot, projections = _realized_fixture(
        groups,
        actual,
        starters={5: ["o_pick"]},
        matchup_rosters={1, 3, 4, 5, 6, 7, 8},
    )
    model: Any = _FixedDrawsModel(_flat_draws(snapshot, projections))
    result = _evaluate_realized_wins(snapshot, projections, model, 17)
    for policy in ("legacy_point_policy", "live_selector", "written_rule", "sleeper_raw"):
        assert result["win_evaluated_rosters"][policy] == 2
        assert result["realized_wins"][policy] == 1
        assert result["realized_losses"][policy] == 1
        assert result["realized_ties"][policy] == 0
        assert result["forgone_win_evaluated_rosters"][policy] == 0
        assert result["forgone_win_regret"][policy] == pytest.approx(0.0)


def test_realized_wins_exclude_roster_with_missing_bench_actual() -> None:
    snapshot, projections = _realized_fixture(
        [(1, "b_pick", "b_bench", "b_opp")],
        {"b_pick": 5.0, "b_opp": 10.0, "b_opp_bench": 2.0},
    )
    model: Any = _FixedDrawsModel(_flat_draws(snapshot, projections))
    result = _evaluate_realized_wins(snapshot, projections, model, 17)
    for policy in ("legacy_point_policy", "live_selector", "written_rule", "sleeper_raw"):
        assert result["win_evaluated_rosters"][policy] == 2
        assert result["realized_wins"][policy] == 1
        assert result["realized_losses"][policy] == 1
        assert result["forgone_win_evaluated_rosters"][policy] == 0
        assert result["forgone_win_regret"][policy] == pytest.approx(0.0)


def test_realized_wins_shares_live_selector_lineup_with_regret(monkeypatch: Any) -> None:
    snapshot, projections = _realized_fixture(
        [(1, "s_pick", "s_bench", "s_opp")],
        {"s_pick": 20.0, "s_bench": 2.0, "s_opp": 10.0},
    )
    model: Any = _FixedDrawsModel(_flat_draws(snapshot, projections))
    real = select_lineup
    calls: list[tuple[Any, np.ndarray, np.ndarray | None]] = []

    def spy(
        lineups: list[Any],
        draws: np.ndarray,
        lineup_player_ids: list[str],
        opponent_scores: np.ndarray | None,
    ) -> Any:
        picked = real(lineups, draws, lineup_player_ids, opponent_scores)
        calls.append(
            (
                picked,
                np.array(draws).copy(),
                None if opponent_scores is None else np.array(opponent_scores).copy(),
            )
        )
        return picked

    monkeypatch.setattr("ffkb.eval.backtest.select_lineup", spy)
    _evaluate_regret(snapshot, projections, model, 17)
    regret_calls = calls.copy()
    calls.clear()
    _evaluate_realized_wins(snapshot, projections, model, 17)
    realized_calls = calls.copy()
    assert len(regret_calls) == len(realized_calls) == 2
    for (regret_pick, regret_draws, regret_scores), (
        realized_pick,
        realized_draws,
        realized_scores,
    ) in zip(regret_calls, realized_calls, strict=True):
        assert regret_pick == realized_pick
        assert np.array_equal(regret_draws, realized_draws)
        if realized_scores is None:
            assert regret_scores is None
        else:
            assert regret_scores is not None
            assert np.array_equal(regret_scores, realized_scores)


def test_realized_live_decision_uses_executed_lineups() -> None:
    snapshot = _make_live_fixture(
        set_points=10.0,
        bench_points=25.0,
        opp_points=15.0,
        matchup_starters=["q_set"],
        actual_points={"q_set": 3.0, "q_bench": 1.0, "opp_q": 0.0},
    )
    live = _evaluate_live_decision(snapshot, _deterministic_model(), 99)
    result = _evaluate_realized_wins(snapshot, {}, _deterministic_model(), 99, live)
    assert result["realized_wins"]["live_decision"] == 1
    assert result["realized_losses"]["live_decision"] == 1
    assert result["win_evaluated_rosters"]["live_decision"] == 2
    assert result["forgone_win_evaluated_rosters"]["live_decision"] == 1
    assert result["forgone_win_regret"]["live_decision"] == pytest.approx(0.0)


def test_realized_live_decision_forgone_regret_on_hold_loss() -> None:
    snapshot = _make_live_fixture(
        set_points=10.0,
        bench_points=25.0,
        opp_points=0.0,
        matchup_starters=["q_set"],
        actual_points={"q_set": 0.0, "q_bench": 20.0, "opp_q": 10.0},
    )
    live = _evaluate_live_decision(snapshot, _deterministic_model(), 99)
    assert live.statuses[1] == "HOLD"
    assert live.executed[1] == ["q_set"]
    result = _evaluate_realized_wins(snapshot, {}, _deterministic_model(), 99, live)
    assert result["realized_losses"]["live_decision"] == 1
    assert result["realized_wins"]["live_decision"] == 1
    assert result["win_evaluated_rosters"]["live_decision"] == 2
    assert result["forgone_win_evaluated_rosters"]["live_decision"] == 1
    assert result["forgone_win_regret"]["live_decision"] == pytest.approx(1.0)


def test_realized_live_decision_excludes_blocked_rosters() -> None:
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
    result = _evaluate_realized_wins(snapshot, {}, _deterministic_model(), 99, live)
    assert result["win_evaluated_rosters"]["live_decision"] == 1
    assert result["realized_losses"]["live_decision"] == 1
    assert result["realized_wins"]["live_decision"] == 0
    assert result["forgone_win_evaluated_rosters"]["live_decision"] == 1


def test_realized_metrics_do_not_change_chosen_lineups() -> None:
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
        update={"actual_points": {"q_set": 3.0, "q_bench": 5.0, "opp_q": 4.0}}
    )
    second = _evaluate_live_decision(other, model, 99)
    assert first.executed == second.executed
    assert first.statuses == second.statuses
    result_first = _evaluate_realized_wins(snapshot, {}, model, 99, first)
    result_second = _evaluate_realized_wins(other, {}, model, 99, second)
    assert result_first["win_evaluated_rosters"] == result_second["win_evaluated_rosters"]
    assert result_first["realized_wins"]["live_decision"] == 1
    assert result_first["realized_losses"]["live_decision"] == 1
    assert result_second["realized_wins"]["live_decision"] == 2
    assert result_second["realized_losses"]["live_decision"] == 0


def test_run_backtest_reports_realized_win_metrics(tmp_path: Path) -> None:
    fixture = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "backtest"
    payload = json.loads((fixture / "dataset.json").read_text())
    payload["evaluation_weeks"] = [5]
    payload["snapshots"] = {"5": "snapshots/week5"}
    (tmp_path / "dataset.json").write_text(json.dumps(payload))
    shutil.copytree(fixture / "snapshots" / "week5", tmp_path / "snapshots" / "week5")
    result = run_backtest(tmp_path)
    for key in REALIZED_KEYS:
        assert set(result.metrics[key]) == set(REALIZED_POLICIES)
    assert result.metrics["win_evaluated_rosters"]["legacy_point_policy"] > 0
