from __future__ import annotations

from pathlib import Path
from typing import Any

from ffkb.cli import main
from ffkb.model.calibrate import CalibrationRow, calibrate, load_calibration

HISTORY: list[dict[str, Any]] = [
    {
        "season": 2024,
        "week": week,
        "player_id": f"p{index}",
        "name": f"P{index}",
        "position": ["QB", "RB", "WR", "TE", "K", "DEF"][index % 6],
        "team": f"T{index % 4}",
        "mu": 10.0 + index + week * 0.1,
        "actual": 11.0 + index + week * 0.2,
        "source_means": {"sleeper": 10.5 + index, "fantasypros": 9.5 + index},
    }
    for week in range(1, 9)
    for index in range(12)
]


def test_calibrate_produces_deterministic_artifact(tmp_path: Path) -> None:
    rows = [CalibrationRow.model_validate(row) for row in HISTORY]
    first = calibrate(rows, [2024, 2026], 4, tmp_path / "a.json", {"rec": 1.0})
    second = calibrate(rows, [2024, 2026], 4, tmp_path / "b.json", {"rec": 1.0})
    assert first.content_hash == second.content_hash
    assert first.content_hash
    loaded = load_calibration(tmp_path / "a.json")
    assert loaded.content_hash == first.content_hash
    assert loaded.scoring_hash
    assert set(loaded.pair_correlations) == {"QB", "RB", "WR", "TE", "K", "DEF"}
    for position in ("QB", "RB", "WR", "TE", "K", "DEF"):
        if position != "K":
            assert loaded.pair_correlations["K"][position] == 0.0
        if position != "DEF":
            assert loaded.pair_correlations[position]["DEF"] == 0.0
        assert "default" in loaded.residual_pools


def test_calibrate_ignores_rows_at_or_after_evaluation_week() -> None:
    rows = [CalibrationRow.model_validate(row) for row in HISTORY]
    base = calibrate(rows, [2024, 2026], 4, None, {"rec": 1.0})
    mutated_rows = []
    for row in rows:
        if row.season == 2026 and row.week >= 5:
            mutated_rows.append(row.model_copy(update={"actual": row.actual + 50.0}))
        else:
            mutated_rows.append(row)
    mutated_rows.append(
        CalibrationRow(
            season=2026,
            week=5,
            player_id="new",
            name="New",
            position="WR",
            team="T1",
            mu=12.0,
            actual=99.0,
        )
    )
    mutated = calibrate(mutated_rows, [2024, 2026], 4, None, {"rec": 1.0})
    assert mutated.content_hash == base.content_hash


def test_backtest_gate_passes_on_fixture(tmp_path: Path) -> None:
    out = tmp_path / "backtest.md"
    code = main(
        [
            "--root",
            str(Path(__file__).resolve().parents[3]),
            "backtest",
            "--dataset",
            "tests/fixtures/backtest",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    text = out.read_text()
    assert "FAIL" not in text
    assert text.count("PASS") >= 7


def test_residual_pools_preserve_observed_bias() -> None:
    rows = [CalibrationRow.model_validate(row) for row in HISTORY]
    biased = [row.model_copy(update={"actual": row.actual + 3.0}) for row in rows]
    artifact = calibrate(biased, [2024, 2026], 4, None, {"rec": 1.0})
    default_pool = artifact.residual_pools["default"]
    assert sum(default_pool) / len(default_pool) > 0.0
    position_pools = [
        values for key, values in artifact.residual_pools.items() if key != "default" and values
    ]
    assert any(sum(values) / len(values) > 0.0 for values in position_pools)


def test_pair_correlations_and_factor_preserve_unit_variance() -> None:
    import numpy as np

    from ffkb.model.calibrate import _fit_pair_correlations
    from ffkb.model.distribution import _deterministic_factor

    rows = [CalibrationRow.model_validate(row) for row in HISTORY]
    corr = _fit_pair_correlations(rows, shrink_k=200.0)
    for pos in ("QB", "RB", "WR", "TE", "K", "DEF"):
        assert corr[pos][pos] == 1.0
        for other in ("QB", "RB", "WR", "TE", "K", "DEF"):
            assert -1.0 <= corr[pos][other] <= 1.0
    shipped = load_calibration(
        Path(__file__).resolve().parents[3] / "models" / "distribution_v1.json"
    )
    for pos in ("QB", "RB", "WR", "TE", "K", "DEF"):
        assert shipped.pair_correlations[pos][pos] == 1.0
        for other in ("QB", "RB", "WR", "TE", "K", "DEF"):
            if pos != other:
                assert abs(shipped.pair_correlations[pos][other]) < 0.5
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
    row_variances = np.sum(factor * factor, axis=1)
    assert np.allclose(row_variances, 1.0, atol=1e-9)
