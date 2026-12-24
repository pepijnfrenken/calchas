from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import ffkb.cli as cli
from ffkb.decide import trade
from ffkb.decide.lineup import is_available
from ffkb.decide.trade import evaluate_trade, scan_trades
from ffkb.domain.models import Recommendation
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel
from tests.unit.decide.test_waiver import make_artifact, make_snapshot

AS_OF = datetime(2026, 10, 25, 13, 0, tzinfo=UTC)
KICKOFF = datetime(2026, 10, 25, 12, 0, tzinfo=UTC)
SNAPSHOT_TIME = datetime(2026, 10, 25, 11, 0, tzinfo=UTC)


def make_trade_snapshot(*, started: bool = False, update: dict[str, Any] | None = None) -> Snapshot:
    snapshot = make_snapshot(
        roster_positions=["QB", "RB", "WR", "BN"],
        user=[("q1", "QB", 20.0), ("r1", "RB", 5.0), ("w1", "WR", 5.0), ("b1", "WR", 1.0)],
        opponent=[
            ("oq", "QB", 10.0),
            ("or1", "RB", 1000.0 if started else 10.0),
            ("ow", "WR", 10.0),
            ("ob", "WR", 1.0),
        ],
        candidates=[],
    )
    players = dict(snapshot.players)
    changes = dict(update or {})
    if started:
        changes["team"] = "DEN"
    if changes:
        players["or1"] = players["or1"].model_copy(update=changes)
    projections = [
        projection.model_copy(update={"team": players[projection.provider_id].team})
        for projection in snapshot.projections
    ]
    return snapshot.model_copy(
        update={
            "players": players,
            "projections": projections,
            "kickoffs": {"DEN": KICKOFF} if started else {},
        }
    )


def make_model() -> DistributionModel:
    return DistributionModel(make_artifact())


def test_evaluate_trade_blocks_started_player() -> None:
    snapshot = make_trade_snapshot(started=True)
    model = make_model()
    rec = evaluate_trade(snapshot, model, ["r1"], ["or1"], 4, 1)
    assert rec.status == "BLOCKED"
    assert rec.action == "UNAVAILABLE"
    explicit = evaluate_trade(snapshot, model, ["r1"], ["or1"], 4, 1, as_of=AS_OF)
    assert explicit.status == "BLOCKED"
    assert explicit.action == "UNAVAILABLE"


def test_omitted_as_of_uses_snapshot_time_not_wall_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = make_trade_snapshot(started=True)
    snapshot = snapshot.model_copy(
        update={"manifest": snapshot.manifest.model_copy(update={"created_at": SNAPSHOT_TIME})}
    )
    assert is_available(snapshot.players["or1"], snapshot, SNAPSHOT_TIME)
    assert not is_available(snapshot.players["or1"], snapshot, AS_OF)

    class FakeDateTime:
        @staticmethod
        def now(_tz: Any) -> datetime:
            return AS_OF

    monkeypatch.setattr(trade, "datetime", FakeDateTime)
    rec = evaluate_trade(snapshot, make_model(), ["r1"], ["or1"], 4, 1)
    assert rec.status in {"RECOMMEND", "HOLD"}


def test_scan_excludes_started_player_before_candidate_simulation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = make_trade_snapshot(started=True)
    model = make_model()
    original = trade._evaluate_internal
    evaluated: list[tuple[list[str], list[str]]] = []

    def checked_evaluate(
        snapshot: Snapshot,
        model: DistributionModel,
        give_ids: list[str],
        get_ids: list[str],
        *args: Any,
        **kwargs: Any,
    ) -> Recommendation:
        evaluated.append((give_ids, get_ids))
        assert "or1" not in [*give_ids, *get_ids]
        return original(snapshot, model, give_ids, get_ids, *args, **kwargs)

    monkeypatch.setattr(trade, "_evaluate_internal", checked_evaluate)
    recs = scan_trades(snapshot, model, AS_OF, 2, 1)
    assert evaluated
    assert recs
    assert all("or1" not in [*rec.player_ids, *rec.partner_player_ids] for rec in recs)


@pytest.mark.parametrize("unknown_id", ["r1", "or1"])
def test_evaluate_trade_blocks_unknown_player_ids(unknown_id: str) -> None:
    snapshot = make_trade_snapshot()
    players = dict(snapshot.players)
    del players[unknown_id]
    snapshot = snapshot.model_copy(update={"players": players})
    give_ids = [unknown_id] if unknown_id == "r1" else ["r1"]
    get_ids = [unknown_id] if unknown_id == "or1" else ["or1"]
    rec = evaluate_trade(snapshot, make_model(), give_ids, get_ids, 4, 1)
    assert rec.status == "BLOCKED"
    assert rec.action == "UNAVAILABLE"
    assert rec.evidence["unavailable_players"] == [unknown_id]


def test_unavailable_recommendation_deduplicates_player_ids() -> None:
    snapshot = make_trade_snapshot(started=True)
    rec = evaluate_trade(snapshot, make_model(), ["r1", "r1"], ["or1", "or1"], 4, 1, as_of=AS_OF)
    assert rec.status == "BLOCKED"
    assert rec.action == "UNAVAILABLE"
    assert rec.player_ids == ["r1"]
    assert rec.partner_player_ids == ["or1"]


@pytest.mark.parametrize(
    ("as_of_arg", "expected"),
    [(None, None), ("2026-10-25T13:00:00Z", AS_OF)],
)
def test_trade_evaluate_cli_as_of(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    as_of_arg: str | None,
    expected: datetime | None,
) -> None:
    policy = SimpleNamespace(defaults=SimpleNamespace(seed=1, sims=4))
    monkeypatch.setattr(cli, "load_policy", lambda _path: policy)
    monkeypatch.setattr(cli, "SnapshotStore", lambda _root, _policy: object())
    captured: dict[str, Any] = {}

    def fake_single_decision(**kwargs: Any) -> int:
        kwargs["runner"](None, None, kwargs["as_of"], 4, 1, "run")
        return 0

    def fake_evaluate_trade(*_args: Any, **kwargs: Any) -> None:
        captured["evaluate_as_of"] = kwargs.get("as_of")

    monkeypatch.setattr(cli, "_run_single_decision", fake_single_decision)
    monkeypatch.setattr(cli, "evaluate_trade", fake_evaluate_trade)
    args = [
        "--root",
        str(tmp_path),
        "trade",
        "evaluate",
        "--snapshot-id",
        "snap",
        "--give",
        "r1",
        "--get",
        "or1",
    ]
    if as_of_arg is not None:
        args.extend(["--as-of", as_of_arg])
    assert cli.main(args) == 0
    assert captured["evaluate_as_of"] == expected


def test_legal_available_trade_still_evaluates() -> None:
    snapshot = make_trade_snapshot()
    rec = evaluate_trade(snapshot, make_model(), ["r1"], ["or1"], 4, 1)
    assert rec.status in {"RECOMMEND", "HOLD"}
    assert rec.action in {"OFFER", "NEEDS_OVERPAY", "DECLINE"}


@pytest.mark.parametrize("update", [{"status": "OUT"}, {"bye_week": 7}])
def test_evaluate_trade_rejects_out_and_bye_players(update: dict[str, Any]) -> None:
    snapshot = make_trade_snapshot(update=update)
    assert not is_available(snapshot.players["or1"], snapshot, AS_OF)
    rec = evaluate_trade(snapshot, make_model(), ["r1"], ["or1"], 4, 1)
    assert rec.status == "BLOCKED"
    assert rec.action == "UNAVAILABLE"
