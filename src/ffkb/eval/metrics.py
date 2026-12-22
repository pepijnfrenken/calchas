from __future__ import annotations

import numpy as np


def empirical_crps_rows(samples: np.ndarray, actual: np.ndarray) -> np.ndarray:
    ordered = np.sort(samples, axis=1)
    m = ordered.shape[1]
    mean_abs = np.mean(np.abs(ordered - actual[:, None]), axis=1)
    coefficients = 2.0 * np.arange(1, m + 1, dtype=np.float64) - m - 1.0
    spread = (ordered @ coefficients) / (m * m)
    return mean_abs - spread


def crps(samples: np.ndarray, actual: np.ndarray) -> float:
    return float(np.mean(empirical_crps_rows(samples, actual)))


def interval_coverage(samples: np.ndarray, actual: np.ndarray, level: float = 0.8) -> float:
    alpha = (1.0 - level) / 2.0
    low = np.quantile(samples, alpha, axis=1)
    high = np.quantile(samples, 1.0 - alpha, axis=1)
    return float(np.mean((actual >= low) & (actual <= high)))


def brier_score(probabilities: np.ndarray, outcomes: np.ndarray) -> float:
    return float(np.mean((probabilities - outcomes) ** 2))


def expected_calibration_error(
    probabilities: np.ndarray,
    outcomes: np.ndarray,
    bins: int = 10,
) -> float:
    total = len(probabilities)
    if total == 0:
        return 0.0
    edges = np.linspace(0.0, 1.0, bins + 1)
    error = 0.0
    for index in range(bins):
        low = edges[index]
        high = edges[index + 1]
        if index == bins - 1:
            mask = (probabilities >= low) & (probabilities <= high)
        else:
            mask = (probabilities >= low) & (probabilities < high)
        count = int(mask.sum())
        if count == 0:
            continue
        mean_prob = float(probabilities[mask].mean())
        mean_outcome = float(outcomes[mask].mean())
        error += (count / total) * abs(mean_prob - mean_outcome)
    return error


def mae(predicted: np.ndarray, actual: np.ndarray) -> float:
    return float(np.mean(np.abs(predicted - actual)))


def rmse(predicted: np.ndarray, actual: np.ndarray) -> float:
    return float(np.sqrt(np.mean((predicted - actual) ** 2)))


def fit_logistic_margin(
    margins: np.ndarray,
    outcomes: np.ndarray,
    iterations: int = 200,
) -> tuple[float, float]:
    x = np.column_stack([np.ones(len(margins)), margins])
    beta = np.zeros(2, dtype=np.float64)
    for _ in range(iterations):
        linear = x @ beta
        probs = 1.0 / (1.0 + np.exp(-np.clip(linear, -30.0, 30.0)))
        gradient = x.T @ (probs - outcomes) + 1e-3 * np.array([0.0, beta[1]])
        weights = probs * (1.0 - probs)
        hessian = x.T @ (x * weights[:, None]) + 1e-3 * np.eye(2)
        step = np.linalg.solve(hessian, gradient)
        beta = beta - step
        if float(np.max(np.abs(step))) < 1e-8:
            break
    return float(beta[0]), float(beta[1])


def predict_logistic(intercept: float, slope: float, margins: np.ndarray) -> np.ndarray:
    linear = intercept + slope * margins
    return 1.0 / (1.0 + np.exp(-np.clip(linear, -30.0, 30.0)))
