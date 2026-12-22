from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterable
from itertools import combinations
from pathlib import Path

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

POSITIONS = ["QB", "RB", "WR", "TE", "K", "DEF"]
DEFAULT_SIGMA = {"a": 1.5, "b": 0.6}
MIN_POOL_OBS = 50


class CalibrationRow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    season: int
    week: int
    player_id: str
    name: str = ""
    position: str
    team: str | None = None
    mu: float
    actual: float
    source_means: dict[str, float] = Field(default_factory=dict)


class SigmaPower(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    a: float
    b: float
    r2: float
    n: int
    season_min: int | None
    season_max: int | None
    se_b: float | None = None


class CalibrationArtifact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_mae: dict[str, dict[str, float]] = Field(default_factory=dict)
    source_mae_obs: dict[str, int] = Field(default_factory=dict)
    sigma_power: dict[str, SigmaPower] = Field(default_factory=dict)
    residual_pools: dict[str, list[float]] = Field(default_factory=dict)
    mean_thresholds: dict[str, list[float]] = Field(default_factory=dict)
    pair_correlations: dict[str, dict[str, float]] = Field(default_factory=dict)
    scoring_hash: str
    train_seasons: list[int]
    through_week: int
    content_hash: str = ""


def scoring_hash_for(scoring_settings: dict[str, float] | None) -> str:
    if not scoring_settings:
        return "unknown"
    canonical = "|".join(f"{key}={scoring_settings[key]:g}" for key in sorted(scoring_settings))
    return hashlib.sha256(canonical.encode()).hexdigest()


def sigma_for(artifact: CalibrationArtifact, position: str, mu: float) -> float:
    power = artifact.sigma_power.get(position)
    a = power.a if power is not None else float(DEFAULT_SIGMA["a"])
    b = power.b if power is not None else float(DEFAULT_SIGMA["b"])
    return float(a * max(float(mu), 0.1) ** b)


def _content_hash(artifact: CalibrationArtifact) -> str:
    payload = artifact.model_dump(mode="json", exclude={"content_hash"})
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _fit_sigma_power(rows: list[CalibrationRow], position: str) -> SigmaPower:
    by_player: dict[tuple[int, str], list[float]] = defaultdict(list)
    for row in rows:
        if row.position != position:
            continue
        by_player[(row.season, row.player_id)].append(row.actual)
    xs: list[float] = []
    ys: list[float] = []
    seasons: list[int] = []
    for (season, _player_id), actuals in by_player.items():
        if len(actuals) < 5:
            continue
        arr = np.array(actuals, dtype=np.float64)
        mean = float(arr.mean())
        sd = float(arr.std(ddof=1))
        if mean <= 0 or sd <= 0:
            continue
        xs.append(math.log(mean))
        ys.append(math.log(sd))
        seasons.append(season)
    if len(xs) < 2:
        return SigmaPower(
            a=float(DEFAULT_SIGMA["a"]),
            b=float(DEFAULT_SIGMA["b"]),
            r2=0.0,
            n=len(xs),
            season_min=min(seasons) if seasons else None,
            season_max=max(seasons) if seasons else None,
            se_b=None,
        )
    x = np.array(xs, dtype=np.float64)
    y = np.array(ys, dtype=np.float64)
    x_mean = float(x.mean())
    y_mean = float(y.mean())
    denom = float(((x - x_mean) ** 2).sum())
    b = float(((x - x_mean) * (y - y_mean)).sum() / denom) if denom > 0 else 0.0
    log_a = y_mean - b * x_mean
    a = math.exp(log_a)
    pred = log_a + b * x
    ss_res = float(((y - pred) ** 2).sum())
    ss_tot = float(((y - y_mean) ** 2).sum())
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    se_b = math.sqrt(ss_res / max(len(xs) - 2, 1) / denom) if denom > 0 else None
    return SigmaPower(
        a=a,
        b=b,
        r2=r2,
        n=len(xs),
        season_min=min(seasons),
        season_max=max(seasons),
        se_b=se_b,
    )


def _tercile_label(mu: float, thresholds: list[float]) -> str:
    if len(thresholds) >= 2:
        if mu <= thresholds[0]:
            return "low"
        if mu <= thresholds[1]:
            return "mid"
        return "high"
    return "mid"


def _fit_residual_pools(
    rows: list[CalibrationRow],
    sigma_power: dict[str, SigmaPower],
) -> tuple[dict[str, list[float]], dict[str, list[float]]]:
    pools: dict[str, list[float]] = {}
    thresholds: dict[str, list[float]] = {}
    artifact_stub = CalibrationArtifact(
        sigma_power=sigma_power,
        scoring_hash="",
        train_seasons=[],
        through_week=0,
    )
    all_z: list[float] = []
    by_position: dict[str, list[CalibrationRow]] = defaultdict(list)
    for row in rows:
        by_position[row.position].append(row)
    for position, pos_rows in sorted(by_position.items()):
        mus = sorted(row.mu for row in pos_rows)
        if len(mus) >= 3:
            quantiles = np.quantile(np.array(mus), [1 / 3, 2 / 3])
            t = [float(quantiles[0]), float(quantiles[1])]
        else:
            t = [float("inf"), float("inf")]
        thresholds[position] = t
        z_by_tercile: dict[str, list[float]] = {"low": [], "mid": [], "high": []}
        for row in pos_rows:
            sigma = sigma_for(artifact_stub, position, row.mu)
            if sigma <= 0:
                continue
            z = (row.actual - row.mu) / sigma
            if not math.isfinite(z):
                continue
            label = _tercile_label(row.mu, t)
            z_by_tercile[label].append(float(z))
            all_z.append(float(z))
        terciles = [name for name, values in z_by_tercile.items() if values]
        if terciles and all(len(z_by_tercile[name]) >= MIN_POOL_OBS for name in terciles):
            for name in terciles:
                pools[f"{position}:{name}"] = list(z_by_tercile[name])
        else:
            combined = [z for values in z_by_tercile.values() for z in values]
            if combined:
                pools[position] = list(combined)
    if all_z:
        pools["default"] = list(all_z)
    return pools, thresholds


def _fit_pair_correlations(
    rows: list[CalibrationRow],
    shrink_k: float,
) -> dict[str, dict[str, float]]:
    identity = {a: {b: 1.0 if a == b else 0.0 for b in POSITIONS} for a in POSITIONS}
    player_season_mean: dict[tuple[int, str], float] = {}
    by_player: dict[tuple[int, str], list[float]] = defaultdict(list)
    for row in rows:
        by_player[(row.season, row.player_id)].append(row.actual)
    for key, values in by_player.items():
        player_season_mean[key] = sum(values) / len(values)
    by_team_week: dict[tuple[int, int, str], list[tuple[str, float]]] = defaultdict(list)
    for row in rows:
        if not row.team or row.position in ("K", "DEF"):
            continue
        base = player_season_mean.get((row.season, row.player_id), row.actual)
        by_team_week[(row.season, row.week, row.team)].append((row.position, row.actual - base))
    stats: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    total = [0.0, 0.0, 0.0, 0.0]
    for entries in by_team_week.values():
        for (pos_a, val_a), (pos_b, val_b) in combinations(entries, 2):
            if pos_a == pos_b:
                continue
            if pos_a > pos_b:
                pos_a, pos_b = pos_b, pos_a
                val_a, val_b = val_b, val_a
            pair: tuple[str, str] = (pos_a, pos_b)
            xx = val_a * val_a
            yy = val_b * val_b
            xy = val_a * val_b
            bucket = stats[pair]
            bucket[0] += 1.0
            bucket[1] += xx
            bucket[2] += yy
            bucket[3] += xy
            total[0] += 1.0
            total[1] += xx
            total[2] += yy
            total[3] += xy
    pooled = total[3] / math.sqrt(total[1] * total[2]) if total[1] > 0 and total[2] > 0 else 0.0
    matrix = np.eye(len(POSITIONS), dtype=np.float64)
    for (pos_a, pos_b), (count, xx, yy, xy) in stats.items():
        if count <= 0 or xx <= 0 or yy <= 0:
            continue
        r = xy / math.sqrt(xx * yy)
        shrunk = (count * r + shrink_k * pooled) / (count + shrink_k)
        ia = POSITIONS.index(pos_a)
        ib = POSITIONS.index(pos_b)
        matrix[ia, ib] = shrunk
        matrix[ib, ia] = shrunk
    for special in ("K", "DEF"):
        idx = POSITIONS.index(special)
        matrix[idx, :] = 0.0
        matrix[:, idx] = 0.0
        matrix[idx, idx] = 1.0
    eigvals, eigvecs = np.linalg.eigh(matrix)
    eigvals = np.clip(eigvals, 0.0, None)
    matrix = eigvecs @ np.diag(eigvals) @ eigvecs.T
    diag = np.sqrt(np.clip(np.diag(matrix), 1e-9, None))
    matrix = matrix / np.outer(diag, diag)
    np.fill_diagonal(matrix, 1.0)
    for i, pos_a in enumerate(POSITIONS):
        for j, pos_b in enumerate(POSITIONS):
            identity[pos_a][pos_b] = float(round(matrix[i, j], 12))
    return identity


def calibrate(
    history: Iterable[CalibrationRow],
    train_seasons: list[int],
    through_week: int,
    out_path: Path | str | None = None,
    scoring_settings: dict[str, float] | None = None,
) -> CalibrationArtifact:
    rows_all = list(history)
    seasons_set = set(train_seasons)
    latest_season = max(train_seasons) if train_seasons else 0
    rows = [
        row
        for row in rows_all
        if row.season in seasons_set and (row.season < latest_season or row.week <= through_week)
    ]
    sigma_power: dict[str, SigmaPower] = {}
    for position in POSITIONS:
        if any(row.position == position for row in rows):
            sigma_power[position] = _fit_sigma_power(rows, position)
    source_mae: dict[str, dict[str, float]] = defaultdict(dict)
    source_counts: dict[str, int] = defaultdict(int)
    source_errors: dict[tuple[str, str], list[float]] = defaultdict(list)
    for row in rows:
        if row.source_means:
            source_counts[row.position] += 1
        for source, value in row.source_means.items():
            source_errors[(source, row.position)].append(abs(value - row.actual))
    for (source, position), errors in source_errors.items():
        if errors:
            source_mae[source][position] = sum(errors) / len(errors)
    pools, thresholds = _fit_residual_pools(rows, sigma_power)
    correlations = _fit_pair_correlations(rows, 200.0)
    artifact = CalibrationArtifact(
        source_mae={k: dict(sorted(v.items())) for k, v in sorted(source_mae.items())},
        source_mae_obs=dict(sorted(source_counts.items())),
        sigma_power={k: sigma_power[k] for k in sorted(sigma_power)},
        residual_pools={k: pools[k] for k in sorted(pools)},
        mean_thresholds={k: thresholds[k] for k in sorted(thresholds)},
        pair_correlations=correlations,
        scoring_hash=scoring_hash_for(scoring_settings),
        train_seasons=sorted(train_seasons),
        through_week=through_week,
    )
    artifact = artifact.model_copy(update={"content_hash": _content_hash(artifact)})
    if out_path is not None:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(artifact.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
        )
    return artifact


def load_calibration(path: Path | str) -> CalibrationArtifact:
    raw = json.loads(Path(path).read_text())
    return CalibrationArtifact.model_validate(raw)
