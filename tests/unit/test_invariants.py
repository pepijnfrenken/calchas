from __future__ import annotations

import json
from pathlib import Path

import httpx
import numpy as np
import pytest

from ffkb.decide import trade
from ffkb.domain import identity
from ffkb.ingest.http import HttpError, HttpxClient
from ffkb.ingest.providers import bookmakers, schedule
from ffkb.ledger import build_scorecard, settle, sync_ledger
from ffkb.model.calibrate import POSITIONS, _content_hash, load_calibration
from ffkb.model.distribution import _deterministic_factor
from tests.unit.ingest.fixture_builder import copy_policy, write_raw_snapshot

ROOT = Path(__file__).resolve().parents[2]


def test_shipped_model_artifacts_satisfy_copula_invariants() -> None:
    model_paths = sorted((ROOT / "models").glob("*.json"))
    assert model_paths
    for path in model_paths:
        artifact = load_calibration(path)
        assert artifact.content_hash == _content_hash(artifact)
        mat = np.array(
            [[artifact.pair_correlations[a][b] for b in POSITIONS] for a in POSITIONS],
            dtype=np.float64,
        )
        assert np.allclose(mat, mat.T, atol=1e-12)
        assert np.allclose(np.diag(mat), 1.0, atol=1e-12)
        eigvals = np.linalg.eigvalsh(mat)
        assert float(np.min(eigvals)) >= -1e-9
        off_diag = mat[~np.eye(len(POSITIONS), dtype=bool)]
        assert float(np.max(np.abs(off_diag))) < 0.85
    indefinite = np.array(
        [
            [1.0, 0.0, 0.8, 0.8],
            [0.0, 1.0, 0.8, 0.8],
            [0.8, 0.8, 1.0, 0.0],
            [0.8, 0.8, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    factor = _deterministic_factor(indefinite)
    assert np.allclose(np.sum(factor * factor, axis=1), 1.0, atol=1e-9)


def test_all_32_nfl_teams_and_aliases_normalize_without_collision() -> None:
    assert len(bookmakers.TEAM_PAIRS) == 32
    for abbr, full_name in bookmakers.TEAM_PAIRS:
        assert bookmakers.team_abbr(abbr) == abbr
        assert bookmakers.team_abbr(full_name) == abbr
        nickname = full_name.split()[-1]
        assert bookmakers.team_abbr(nickname) == abbr
        city = " ".join(full_name.split()[:-1]).lower()
        if bookmakers.CITY_COUNTS.get(city) == 1:
            assert bookmakers.team_abbr(city.title()) == abbr
    for alias, canonical in bookmakers.ALIASES.items():
        assert bookmakers.team_abbr(alias) == canonical
        assert identity.normalize_team(alias) == canonical


def test_bookmaker_spread_sign_semantics_home_favorite() -> None:
    lines = bookmakers.bookmaker_lines_from_schedule(
        [
            {
                "game_id": "g-fav",
                "week": 7,
                "home": "BUF",
                "away": "CHI",
                "spread_line": 3.5,
                "total_line": 47.5,
            }
        ],
        7,
    )
    assert len(lines) == 1
    line = lines[0]
    assert line["spread_home"] == -3.5
    assert line["spread_away"] == 3.5
    assert line["home_implied"] > line["away_implied"]


def test_trade_prefilter_covers_all_four_shapes() -> None:
    user_ids = [f"u{i}" for i in range(8)]
    rival_ids = [f"r{i}" for i in range(8)]
    means = {f"u{i}": float(i + 1) for i in range(8)}
    means.update({f"r{i}": float(i + 9) for i in range(8)})
    selected = trade._candidate_shapes(user_ids, rival_ids, means, 25)
    shapes = {(len(give), len(get)) for _score, give, get in selected}
    assert shapes == {(1, 1), (1, 2), (2, 1), (2, 2)}


def test_ledger_trade_sign_and_hold_exclusion_invariant(tmp_path: Path) -> None:
    copy_policy(tmp_path)
    raw = write_raw_snapshot(tmp_path / "raw-act")
    (raw / "actuals.json").write_text(
        json.dumps({"players": {"p1": 5.0, "p2": 20.0, "p3": 30.0, "p4": 2.0}})
    )
    from ffkb.config import load_policy
    from ffkb.ingest.snapshot import SnapshotStore

    policy = load_policy(tmp_path / "config" / "policy.toml")
    store = SnapshotStore(tmp_path, policy)
    store.import_dir(raw, "snap-act")
    run_dir = tmp_path / "runs" / "2026-w7" / "snap-act" / "run-inv"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "manifest.json").write_text(
        json.dumps(
            {
                "season": 2026,
                "week": 7,
                "model_artifact_hash": "mhash12345678",
                "policy_hash": "phash12345678",
            }
        )
    )
    (run_dir / "decisions.json").write_text(
        json.dumps(
            [
                {
                    "decision_id": "trade-rec",
                    "kind": "trade",
                    "status": "RECOMMEND",
                    "action": "OFFER",
                    "player_ids": ["p1"],
                    "partner_player_ids": ["p2"],
                    "expected_delta": 0.1,
                    "ci95": [0.02, 0.18],
                    "snapshot_id": "snap-act",
                    "run_id": "run-inv",
                },
                {
                    "decision_id": "trade-hold",
                    "kind": "trade",
                    "status": "HOLD",
                    "action": "NEEDS_OVERPAY",
                    "player_ids": ["p3"],
                    "partner_player_ids": ["p4"],
                    "expected_delta": 0.05,
                    "ci95": [-0.01, 0.11],
                    "snapshot_id": "snap-act",
                    "run_id": "run-inv",
                },
            ]
        )
    )
    sync_ledger(tmp_path, "run-inv")
    outcomes = settle(tmp_path, 2026, 7, "snap-act")
    by_id = {row["decision_id"]: row for row in outcomes}
    assert by_id["trade-rec"]["realized_delta"] == pytest.approx(15.0)
    assert by_id["trade-hold"]["realized_delta"] == pytest.approx(-28.0)
    scorecard_text, ok = build_scorecard(tmp_path, 2026, None)
    assert ok
    assert "- trade_realized_delta_points: 15.0000" in scorecard_text
    assert "trade-hold" not in scorecard_text
    assert "trade-rec" not in scorecard_text


@pytest.mark.parametrize("param_name", ["apiKey", "api_key", "token", "key"])
@pytest.mark.parametrize("method", ["get_json", "get_text"])
def test_http_error_redacts_all_secret_query_params(param_name: str, method: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, request=request)

    client = HttpxClient(
        attempts=1,
        backoff_base=0.0,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(HttpError) as exc_info:
        getattr(client, method)(
            "https://api.example.test/v1/odds",
            params={param_name: "secret-sentinel-xyz", "region": "us"},
        )
    message = str(exc_info.value)
    assert "secret-sentinel-xyz" not in message
    assert "REDACTED" in message


def test_schedule_converts_edt_and_est_to_utc_and_handles_invalid_times() -> None:
    csv_text = (
        "game_id,season,game_type,week,gameday,gametime,home_team,away_team,status\n"
        "g-edt,2026,REG,7,2026-10-25,13:00,SEA,DEN,scheduled\n"
        "g-est,2026,REG,15,2026-12-20,13:00,BUF,MIA,scheduled\n"
        "g-na,2026,REG,16,2026-12-27,NA,KC,LV,scheduled\n"
        "g-bad,2026,REG,17,NA,NA,ARI,SF,scheduled\n"
    )
    games = schedule.parse_nflverse_games(csv_text, 2026)
    by_id = {game["game_id"]: game for game in games}
    edt_dt = schedule.kickoff_datetime(by_id["g-edt"])
    est_dt = schedule.kickoff_datetime(by_id["g-est"])
    na_dt = schedule.kickoff_datetime(by_id["g-na"])
    bad_dt = schedule.kickoff_datetime(by_id["g-bad"])
    assert edt_dt is not None and edt_dt.hour == 17
    assert est_dt is not None and est_dt.hour == 18
    assert na_dt is not None and na_dt.hour == 0
    assert bad_dt is None
