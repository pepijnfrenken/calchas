from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from ffkb.decide.trade import evaluate_trade, scan_trades
from ffkb.decide.waiver import decide_waivers
from tests.unit.decide.test_trade import make_model, make_trade_snapshot
from tests.unit.decide.test_waiver import make_snapshot

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)


def _points_snapshot():
    snapshot = make_trade_snapshot()
    return snapshot.model_copy(
        update={
            "manifest": snapshot.manifest.model_copy(
                update={
                    "league": snapshot.manifest.league.model_copy(
                        update={"playoff_format": "points"}
                    )
                }
            )
        }
    )


def test_decide_waivers_blocks_points_format() -> None:
    snapshot = _points_snapshot()
    recs = decide_waivers(snapshot, make_model(), NOW, 4, 1, run_id="waiver-test")
    assert len(recs) == 1
    assert recs[0].kind == "waiver"
    assert recs[0].status == "BLOCKED"
    assert recs[0].action == "PLAYOFF_POINTS_NO_WAIVERS"
    assert "playoff points" in recs[0].rationale[0]


def test_evaluate_trade_blocks_points_format() -> None:
    snapshot = _points_snapshot()
    rec = evaluate_trade(snapshot, make_model(), ["r1"], ["or1"], 4, 1)
    assert rec.kind == "trade"
    assert rec.status == "BLOCKED"
    assert rec.action == "PLAYOFF_POINTS_NO_TRADES"


def test_scan_trades_blocks_points_format() -> None:
    snapshot = _points_snapshot()
    recs = scan_trades(snapshot, make_model(), NOW, 4, 1)
    assert len(recs) == 1
    assert recs[0].kind == "trade"
    assert recs[0].status == "BLOCKED"
    assert recs[0].action == "PLAYOFF_POINTS_NO_TRADES"


def _standard_snapshot():
    snapshot = make_trade_snapshot()
    assert snapshot.manifest.league.playoff_format == "standard"
    return snapshot


def test_standard_waiver_path_is_unchanged() -> None:
    snapshot = _standard_snapshot()
    snapshot = make_snapshot(
        roster_positions=["QB", "RB", "WR", "BN"],
        user=[("q1", "QB", 20.0), ("r1", "RB", 4.0), ("w1", "WR", 5.0), ("b1", "WR", 8.0)],
        opponent=[
            ("oq", "QB", 14.0),
            ("or1", "RB", 13.0),
            ("ow", "WR", 13.0),
            ("ob", "WR", 1.0),
        ],
        candidates=[("fa", "WR", 20.0)],
    )
    recs = decide_waivers(snapshot, make_model(), NOW, 4, 1, run_id="waiver-test")
    assert recs
    assert all(rec.status in {"RECOMMEND", "HOLD"} for rec in recs)
    assert all(rec.action != "PLAYOFF_POINTS_NO_WAIVERS" for rec in recs)


def _points_waiver_snapshot():
    snapshot = make_snapshot(
        roster_positions=["QB", "RB", "WR", "BN"],
        user=[("q1", "QB", 20.0), ("r1", "RB", 5.0), ("w1", "WR", 5.0), ("b1", "WR", 1.0)],
        opponent=[
            ("oq", "QB", 10.0),
            ("or1", "RB", 10.0),
            ("ow", "WR", 10.0),
            ("ob", "WR", 1.0),
        ],
        candidates=[("fa", "WR", 2.0)],
    )
    return snapshot.model_copy(
        update={
            "manifest": snapshot.manifest.model_copy(
                update={
                    "league": snapshot.manifest.league.model_copy(
                        update={"playoff_format": "points"}
                    )
                }
            )
        }
    )


def test_points_waiver_snapshot_emits_waiver_blocker() -> None:
    snapshot = _points_waiver_snapshot()
    recs = decide_waivers(snapshot, make_model(), NOW, 4, 1, run_id="waiver-test")
    assert len(recs) == 1
    assert recs[0].kind == "waiver"
    assert recs[0].status == "BLOCKED"
    assert recs[0].action == "PLAYOFF_POINTS_NO_WAIVERS"
    assert "playoff points" in recs[0].rationale[0]


def test_chopped_format_allows_transactions() -> None:
    snapshot = _points_waiver_snapshot()
    chopped = snapshot.model_copy(
        update={
            "manifest": snapshot.manifest.model_copy(
                update={
                    "league": snapshot.manifest.league.model_copy(
                        update={"playoff_format": "chopped"}
                    )
                }
            )
        }
    )
    recs = decide_waivers(chopped, make_model(), NOW, 4, 1, run_id="waiver-test")
    assert all(rec.status in {"RECOMMEND", "HOLD"} for rec in recs)
    assert all(rec.action != "PLAYOFF_POINTS_NO_WAIVERS" for rec in recs)


def test_weekly_composes_points_blockers_for_waiver_and_trade(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from types import SimpleNamespace

    import ffkb.decide.weekly as weekly
    from ffkb.config import Policy

    policy = Policy.model_validate(
        {
            "league": {"league_id": "L", "user_roster_id": 1},
            "defaults": {
                "sims": 4,
                "seed": 1,
                "trade_scan_sims": 4,
                "trade_scan_prefilter": 3,
                "bootstrap_samples": 3,
            },
            "freshness": {
                "state_hours": 1.0,
                "projection_hours": 1.0,
                "injury_hours": 1.0,
                "schedule_hours": 1.0,
                "news_hours": 1.0,
                "weather_hours": 1.0,
                "min_projection_sources": 1,
            },
            "model": {
                "lambda_n0": 1.0,
                "min_games_for_volatility": 1,
                "correlation_shrink_k": 1.0,
            },
        }
    )
    snapshot = _points_waiver_snapshot()

    class FakeStore:
        def load(self, snapshot_id: str):
            return snapshot

    class FakeModel:
        artifact = SimpleNamespace(content_hash="test-hash")

        @classmethod
        def from_file(cls, path):
            return FakeModel()

    monkeypatch.setattr(weekly, "load_policy", lambda _path: policy)
    monkeypatch.setattr(weekly, "SnapshotStore", lambda _root, _policy: FakeStore())
    monkeypatch.setattr(weekly, "DistributionModel", FakeModel)
    monkeypatch.setattr(weekly, "decide_lineup", lambda *_a, **_k: [])

    model_path = tmp_path / "model.json"
    model_path.write_text("{}")
    result = weekly.run_weekly(
        "s",
        NOW,
        seed=1,
        sims=4,
        out_dir=tmp_path / "runs",
        root=tmp_path,
        policy=policy,
        model_path=str(model_path),
    )
    assert result.exit_code == 0
    kinds = {rec.kind: rec for rec in result.decisions}
    assert set(kinds) == {"waiver", "trade"}
    assert kinds["waiver"].status == "BLOCKED"
    assert kinds["waiver"].action == "PLAYOFF_POINTS_NO_WAIVERS"
    assert kinds["trade"].status == "BLOCKED"
    assert kinds["trade"].action == "PLAYOFF_POINTS_NO_TRADES"


@pytest.mark.parametrize(
    ("command", "expected_action"),
    [
        ("waiver", "PLAYOFF_POINTS_NO_WAIVERS"),
        ("trade-scan", "PLAYOFF_POINTS_NO_TRADES"),
        ("trade-evaluate", "PLAYOFF_POINTS_NO_TRADES"),
    ],
)
def test_cli_boundary_blocks_points_transaction_without_model_or_runner(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    command: str,
    expected_action: str,
) -> None:
    import json
    from datetime import UTC
    from datetime import datetime as dt

    import ffkb.cli as cli
    from ffkb.config import Policy

    policy = Policy.model_validate(
        {
            "league": {"league_id": "L", "user_roster_id": 1},
            "defaults": {
                "sims": 4,
                "seed": 1,
                "trade_scan_sims": 4,
                "trade_scan_prefilter": 3,
                "bootstrap_samples": 3,
            },
            "freshness": {
                "state_hours": 1.0,
                "projection_hours": 1.0,
                "injury_hours": 1.0,
                "schedule_hours": 1.0,
                "news_hours": 1.0,
                "weather_hours": 1.0,
                "min_projection_sources": 1,
            },
            "model": {
                "lambda_n0": 1.0,
                "min_games_for_volatility": 1,
                "correlation_shrink_k": 1.0,
            },
        }
    )
    snapshot = _points_waiver_snapshot()
    as_of = dt(2026, 10, 25, 12, 0, tzinfo=UTC)

    class FakeStore:
        def load(self, snapshot_id: str):
            return snapshot

    monkeypatch.setattr(cli, "load_policy", lambda _root: policy)
    monkeypatch.setattr(cli, "SnapshotStore", lambda _root, _policy: FakeStore())
    monkeypatch.setattr(cli, "validate_snapshot", lambda _snapshot, _as_of, _policy: [])
    monkeypatch.setattr(
        cli,
        "_resolve_model",
        lambda _root, _arg: AssertionError("model must not be resolved for points"),
    )
    monkeypatch.setattr(
        cli,
        "DistributionModel",
        lambda: AssertionError("model must not be loaded for points"),
    )
    calls: list[str] = []

    def never_runner(*_args, **_kwargs):
        calls.append("runner-called")
        raise AssertionError(f"runner must not run for points {command}")

    out = tmp_path / "runs"
    exit_code = cli._run_single_decision(
        root=tmp_path,
        policy=policy,
        command=command,
        snapshot_id="s",
        as_of=as_of,
        seed=1,
        sims=4,
        out_arg=str(out),
        model_arg=None,
        runner=never_runner,
    )
    assert calls == []
    assert exit_code == 0
    written = list(out.rglob("decisions.json"))
    assert written
    decisions = json.loads(written[0].read_text())
    assert decisions[0]["status"] == "BLOCKED"
    assert decisions[0]["action"] == expected_action
