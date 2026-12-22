from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from ffkb.domain.models import PlayerWeekProjection
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.calibrate import CalibrationArtifact, load_calibration, sigma_for

EPS = 1e-9


def _deterministic_factor(corr: np.ndarray) -> np.ndarray:
    n = corr.shape[0]
    a = [[float(corr[i, j]) for j in range(n)] for i in range(n)]
    v = [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    for _ in range(100 * n * n):
        p = 0
        q = 1
        largest = 0.0
        for i in range(n):
            for j in range(i + 1, n):
                value = abs(a[i][j])
                if value > largest:
                    largest = value
                    p = i
                    q = j
        if largest < 1e-15:
            break
        apq = a[p][q]
        app = a[p][p]
        aqq = a[q][q]
        tau = (aqq - app) / (2.0 * apq)
        if tau >= 0.0:
            t = 1.0 / (tau + math.sqrt(1.0 + tau * tau))
        else:
            t = -1.0 / (-tau + math.sqrt(1.0 + tau * tau))
        c = 1.0 / math.sqrt(1.0 + t * t)
        s = t * c
        for k in range(n):
            if k in (p, q):
                continue
            akp = a[k][p]
            akq = a[k][q]
            new_p = c * akp - s * akq
            new_q = s * akp + c * akq
            a[k][p] = new_p
            a[p][k] = new_p
            a[k][q] = new_q
            a[q][k] = new_q
        a[p][p] = app - t * apq
        a[q][q] = aqq + t * apq
        a[p][q] = 0.0
        a[q][p] = 0.0
        for k in range(n):
            vkp = v[k][p]
            vkq = v[k][q]
            v[k][p] = c * vkp - s * vkq
            v[k][q] = s * vkp + c * vkq
    values = [a[i][i] for i in range(n)]
    order = sorted(range(n), key=lambda index: (-values[index], index))
    factor = np.zeros((n, n), dtype=np.float64)
    for new_col, old_col in enumerate(order):
        scale = math.sqrt(max(values[old_col], 0.0))
        column = [v[row][old_col] for row in range(n)]
        pivot = max(range(n), key=lambda row: abs(column[row]))
        if column[pivot] < 0.0:
            column = [-entry for entry in column]
        for row in range(n):
            factor[row, new_col] = scale * column[row]
    row_norms = np.linalg.norm(factor, axis=1, keepdims=True)
    safe_norms = np.where(row_norms > EPS, row_norms, 1.0)
    return np.where(row_norms > EPS, factor / safe_norms, factor)


def sorted_player_ids(snapshot: Snapshot) -> list[str]:
    return sorted(snapshot.players)


def _antithetic_uniforms(rng: np.random.Generator, n: int, cols: int) -> np.ndarray:
    half = n // 2
    if half == 0:
        return rng.random((n, cols))
    first = rng.random((half, cols))
    paired = np.vstack((first, 1.0 - first))
    if n % 2 == 1:
        return np.vstack((paired, rng.random((1, cols))))
    return paired


def _antithetic_normals(rng: np.random.Generator, n: int, cols: int) -> np.ndarray:
    half = n // 2
    if half == 0:
        return rng.standard_normal((n, cols))
    first = rng.standard_normal((half, cols))
    paired = np.vstack((first, -first))
    if n % 2 == 1:
        return np.vstack((paired, rng.standard_normal((1, cols))))
    return paired


def _norm_cdf(x: np.ndarray) -> np.ndarray:
    t = 1.0 / (1.0 + 0.2316419 * np.abs(x))
    d = 0.3989422804014327 * np.exp(-0.5 * x * x)
    poly = t * (
        0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429)))
    )
    upper = 1.0 - d * poly
    return np.where(x >= 0, upper, 1.0 - upper)


def _norm_ppf(p: np.ndarray) -> np.ndarray:
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]
    plow = 0.02425
    phigh = 1.0 - plow
    x = np.zeros_like(p, dtype=np.float64)
    lower = p < plow
    upper = p > phigh
    mid = ~(lower | upper)
    if np.any(lower):
        q = np.sqrt(-2.0 * np.log(np.clip(p[lower], EPS, None)))
        x[lower] = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if np.any(upper):
        q = np.sqrt(-2.0 * np.log(np.clip(1.0 - p[upper], EPS, None)))
        x[upper] = -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if np.any(mid):
        q = p[mid] - 0.5
        r = q * q
        x[mid] = ((((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q) / (
            ((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0
        )
    return x


class DistributionModel:
    def __init__(self, artifact: CalibrationArtifact) -> None:
        self.artifact = artifact
        self._pools_sorted: dict[str, np.ndarray] = {
            key: np.sort(np.array(values, dtype=np.float64))
            for key, values in artifact.residual_pools.items()
            if values
        }
        self._factor_cache: dict[tuple[str, ...], np.ndarray] = {}

    @classmethod
    def from_file(cls, path: Path | str) -> DistributionModel:
        return cls(load_calibration(path))

    def _pool_for(self, position: str, mu: float, thresholds: list[float]) -> np.ndarray | None:
        label = "mid"
        if len(thresholds) >= 2:
            if mu <= thresholds[0]:
                label = "low"
            elif mu <= thresholds[1]:
                label = "mid"
            else:
                label = "high"
        for key in (f"{position}:{label}", position, "default"):
            pool = self._pools_sorted.get(key)
            if pool is not None and pool.size > 0:
                return pool
        return None

    def _empirical_from_uniform(
        self,
        u: np.ndarray,
        position: str,
        mu: float,
    ) -> np.ndarray:
        thresholds = self.artifact.mean_thresholds.get(position, [])
        pool = self._pool_for(position, mu, thresholds)
        if pool is None:
            return _norm_ppf(u)
        count = pool.size
        grid = (np.arange(count, dtype=np.float64) + 0.5) / count
        return np.interp(u, grid, pool)

    def sample(
        self,
        snapshot: Snapshot,
        projections: dict[str, PlayerWeekProjection],
        n: int,
        seed: int,
    ) -> np.ndarray:
        ids = sorted_player_ids(snapshot)
        n_players = len(ids)
        draws = np.zeros((n, n_players), dtype=np.float64)
        if n_players == 0 or n == 0:
            return draws
        rng = np.random.default_rng(seed)
        play_uniforms = _antithetic_uniforms(rng, n, n_players)
        availability = np.zeros(n_players, dtype=np.float64)
        for j, pid in enumerate(ids):
            projection = projections.get(pid)
            if projection is not None:
                availability[j] = projection.availability_probability
        active = play_uniforms < availability[None, :]
        team_groups: dict[str, list[int]] = {}
        for j, pid in enumerate(ids):
            player = snapshot.players[pid]
            team_key = player.team or f"__{pid}"
            team_groups.setdefault(team_key, []).append(j)
        for team_key in sorted(team_groups):
            indices = team_groups[team_key]
            positions = [snapshot.players[ids[j]].position for j in indices]
            k = len(indices)
            corr = np.eye(k, dtype=np.float64)
            for a in range(k):
                for b in range(a + 1, k):
                    pos_a = positions[a]
                    pos_b = positions[b]
                    value = (
                        self.artifact.pair_correlations.get(pos_a, {}).get(pos_b, 0.0)
                        if pos_a != pos_b
                        and pos_a not in ("K", "DEF")
                        and pos_b not in ("K", "DEF")
                        else 0.0
                    )
                    corr[a, b] = value
                    corr[b, a] = value
            key = tuple(positions)
            factor = self._factor_cache.get(key)
            if factor is None:
                factor = _deterministic_factor(corr)
                self._factor_cache[key] = factor
            base = _antithetic_normals(rng, n, k)
            gaussian = np.zeros((n, k), dtype=np.float64)
            for row_index in range(k):
                acc = np.zeros(n, dtype=np.float64)
                for column_index in range(k):
                    acc = acc + base[:, column_index] * factor[row_index, column_index]
                gaussian[:, row_index] = acc
            uniforms = np.clip(_norm_cdf(gaussian), EPS, 1.0 - EPS)
            for local, j in enumerate(indices):
                pid = ids[j]
                projection = projections.get(pid)
                if projection is None or projection.projection_status == "none":
                    continue
                if availability[j] <= 0.0:
                    continue
                mu = projection.mean
                position = snapshot.players[pid].position
                z = self._empirical_from_uniform(uniforms[:, local], position, mu)
                sigma = sigma_for(self.artifact, position, mu)
                raw_scores = mu + sigma * z
                draws[:, j] = np.where(active[:, j], raw_scores, 0.0)
        return draws


def shrink_pair_correlation(artifact: CalibrationArtifact, positions: list[str]) -> np.ndarray:
    k = len(positions)
    matrix = np.eye(k, dtype=np.float64)
    for a in range(k):
        for b in range(a + 1, k):
            value = artifact.pair_correlations.get(positions[a], {}).get(positions[b], 0.0)
            if positions[a] in ("K", "DEF") or positions[b] in ("K", "DEF"):
                value = 0.0
            matrix[a, b] = value
            matrix[b, a] = value
    return matrix


def normal_cdf(x: np.ndarray) -> np.ndarray:
    return _norm_cdf(x)


def standard_normal_ppf(p: np.ndarray) -> np.ndarray:
    return _norm_ppf(p)


def math_erf(value: float) -> float:
    return math.erf(value)
