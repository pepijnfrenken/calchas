from __future__ import annotations

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError


class ConfigError(RuntimeError):
    pass


class LeagueConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    league_id: str
    user_roster_id: int


class DefaultsConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    sims: int
    seed: int
    trade_scan_sims: int
    trade_scan_prefilter: int
    bootstrap_samples: int


class FreshnessConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    state_hours: float
    projection_hours: float
    injury_hours: float
    schedule_hours: float
    news_hours: float
    weather_hours: float
    min_projection_sources: int


class ModelConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    lambda_n0: float
    min_games_for_volatility: int
    correlation_shrink_k: float


class Policy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    league: LeagueConfig
    defaults: DefaultsConfig
    freshness: FreshnessConfig
    model: ModelConfig


def load_policy(path: Path | None = None) -> Policy:
    candidate = path or Path(os.environ.get("FFKB_POLICY", "config/policy.toml"))
    if not candidate.exists():
        raise ConfigError(f"policy file not found: {candidate}")
    try:
        raw = tomllib.loads(candidate.read_text())
        return Policy.model_validate(raw)
    except (tomllib.TOMLDecodeError, ValidationError, OSError) as exc:
        raise ConfigError(str(exc)) from exc
