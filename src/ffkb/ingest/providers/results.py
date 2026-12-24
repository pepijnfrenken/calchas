from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

from ffkb.ingest.http import HttpClient
from ffkb.ingest.providers.schedule import NFLVERSE_GAMES, NFLVERSE_STAMP

NFLVERSE_TEAMS = (
    "https://github.com/nflverse/nflverse-data/releases/download/teams/teams_colors_logos.csv"
)
NFLVERSE_STANDINGS = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/standings.csv"
SOURCE_URLS = {
    "schedule": NFLVERSE_GAMES,
    "stamp": NFLVERSE_STAMP,
    "teams": NFLVERSE_TEAMS,
    "standings": NFLVERSE_STANDINGS,
}


def _aware_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC)


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class NflResultsProvenance(FrozenModel):
    season: int = Field(gt=0)
    source_urls: dict[str, str]
    retrieved_at: Annotated[datetime, AfterValidator(_aware_datetime)]
    source_last_updated: str = Field(min_length=1)
    schema_version: int = Field(ge=1)
    content_sha256: dict[str, str]

    @field_validator("season", mode="before")
    @classmethod
    def validate_season(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("season must be a positive integer")
        return value


class NflResultsBundle(FrozenModel):
    provenance: NflResultsProvenance
    schedule_csv: str
    teams_csv: str
    standings_csv: str


def _validate_season(season: object) -> int:
    if isinstance(season, bool) or not isinstance(season, int) or season <= 0:
        raise ValueError("season must be a positive integer")
    return season


def _validate_now(now: object) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime")
    return now.astimezone(UTC)


def _validate_max_age(max_age_seconds: object) -> float:
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, (int, float)):
        raise ValueError("max_age_seconds must be a nonnegative number")
    age = float(max_age_seconds)
    if not math.isfinite(age) or age < 0:
        raise ValueError("max_age_seconds must be a nonnegative finite number")
    return age


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_cache(
    directory: Path, season: int, now: datetime, max_age: float
) -> NflResultsBundle | None:
    if max_age == 0:
        return None
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        provenance = NflResultsProvenance.model_validate(manifest)
        if provenance.schema_version != 1 or provenance.season != season:
            return None
        age = (now - provenance.retrieved_at).total_seconds()
        if age < 0 or age > max_age:
            return None
        raw = {
            name: (directory / f"{name}.csv").read_bytes().decode("utf-8")
            for name in ("schedule", "teams", "standings")
        }
        if any(_sha256(raw[name]) != provenance.content_sha256.get(name) for name in raw):
            return None
        return NflResultsBundle(
            provenance=provenance,
            schedule_csv=raw["schedule"],
            teams_csv=raw["teams"],
            standings_csv=raw["standings"],
        )
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _write_cache(directory: Path, bundle: NflResultsBundle) -> None:
    directory.parent.mkdir(parents=True, exist_ok=True)
    staged = Path(tempfile.mkdtemp(prefix=".nfl-results-", dir=directory.parent))
    backup = directory.with_name(f".{directory.name}.backup")
    try:
        for name, value in (
            ("schedule", bundle.schedule_csv),
            ("teams", bundle.teams_csv),
            ("standings", bundle.standings_csv),
        ):
            (staged / f"{name}.csv").write_bytes(value.encode("utf-8"))
        (staged / "manifest.json").write_text(
            json.dumps(
                bundle.provenance.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
            )
            + "\n",
            encoding="utf-8",
        )
        if backup.exists():
            shutil.rmtree(backup)
        if directory.exists():
            os.replace(directory, backup)
        try:
            os.replace(staged, directory)
        except OSError:
            if backup.exists() and not directory.exists():
                os.replace(backup, directory)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    finally:
        if staged.exists():
            shutil.rmtree(staged)


def load_nfl_results(
    season: int,
    http: HttpClient,
    cache_dir: str | Path,
    now: datetime,
    max_age_seconds: int | float,
    validate_bundle: Callable[[NflResultsBundle], object] | None = None,
) -> NflResultsBundle:
    validated_season = _validate_season(season)
    validated_now = _validate_now(now)
    max_age = _validate_max_age(max_age_seconds)
    directory = Path(cache_dir) / "nfl_results" / str(validated_season)
    cached = _load_cache(directory, validated_season, validated_now, max_age)
    if cached is not None:
        if validate_bundle is not None:
            validate_bundle(cached)
        return cached
    stamp = http.get_json(NFLVERSE_STAMP)
    last_updated: Any = stamp.get("last_updated") if isinstance(stamp, dict) else None
    if not isinstance(last_updated, str) or not last_updated.strip():
        raise ValueError("NFLverse timestamp last_updated must be a nonempty string")
    schedule = http.get_text(NFLVERSE_GAMES)
    teams = http.get_text(NFLVERSE_TEAMS)
    standings = http.get_text(NFLVERSE_STANDINGS)
    raw = {"schedule": schedule, "teams": teams, "standings": standings}
    provenance = NflResultsProvenance(
        season=validated_season,
        source_urls=SOURCE_URLS,
        retrieved_at=validated_now,
        source_last_updated=last_updated,
        schema_version=1,
        content_sha256={name: _sha256(value) for name, value in raw.items()},
    )
    bundle = NflResultsBundle(
        provenance=provenance,
        schedule_csv=schedule,
        teams_csv=teams,
        standings_csv=standings,
    )
    if validate_bundle is not None:
        validate_bundle(bundle)
    _write_cache(directory, bundle)
    return bundle
