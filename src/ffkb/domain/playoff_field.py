from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

PlayoffRound = Literal["wild_card", "divisional", "conference", "big_game"]

PLAYOFF_ROUNDS: tuple[PlayoffRound, ...] = (
    "wild_card",
    "divisional",
    "conference",
    "big_game",
)

CONFERENCE_TEAM_COUNT = 7
CONFERENCE_SEEDS = tuple(range(1, CONFERENCE_TEAM_COUNT + 1))
BYE_SEED = 1


class PlayoffTeam(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    team: str
    seed: int

    @field_validator("team")
    @classmethod
    def validate_team_code(cls, team: str) -> str:
        if not team.strip():
            raise ValueError("team code must not be empty")
        return team


class PlayoffField(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    afc: tuple[PlayoffTeam, ...]
    nfc: tuple[PlayoffTeam, ...]

    @model_validator(mode="after")
    def validate_field(self) -> PlayoffField:
        self._validate_conference("AFC", self.afc)
        self._validate_conference("NFC", self.nfc)
        teams = [entry.team for entry in (*self.afc, *self.nfc)]
        if len(teams) != 14 or len(set(teams)) != 14:
            raise ValueError("playoff field must contain 14 unique teams")
        return self

    @staticmethod
    def _validate_conference(label: str, entries: tuple[PlayoffTeam, ...]) -> None:
        if len(entries) != CONFERENCE_TEAM_COUNT:
            raise ValueError(f"{label} must contain exactly {CONFERENCE_TEAM_COUNT} teams")
        if sorted(entry.seed for entry in entries) != list(CONFERENCE_SEEDS):
            raise ValueError(f"{label} seeds must be 1-7 exactly once")

    @staticmethod
    def _seed_one(entries: tuple[PlayoffTeam, ...]) -> str:
        return next(entry.team for entry in entries if entry.seed == BYE_SEED)

    @property
    def draft_pool(self) -> frozenset[str]:
        return frozenset(entry.team for entry in (*self.afc, *self.nfc))

    @property
    def bye_teams(self) -> tuple[str, str]:
        return (self._seed_one(self.afc), self._seed_one(self.nfc))

    def in_draft_pool(self, team: str | None) -> bool:
        return team is not None and team in self.draft_pool

    def round_teams(
        self,
        round: PlayoffRound,
        eliminated: Iterable[str] = (),
    ) -> frozenset[str]:
        if round not in PLAYOFF_ROUNDS:
            raise ValueError(f"unknown playoff round: {round}")
        eliminated_teams = set(eliminated)
        unknown = eliminated_teams - self.draft_pool
        if unknown:
            raise ValueError(f"eliminated teams not in field: {sorted(unknown)}")
        eligible = self.draft_pool
        if round == "wild_card":
            eligible = eligible - set(self.bye_teams)
        return frozenset(eligible - eliminated_teams)

    def team_eligible(
        self,
        team: str | None,
        round: PlayoffRound,
        eliminated: Iterable[str] = (),
    ) -> bool:
        return team is not None and team in self.round_teams(round, eliminated)


def constructed_playoff_field() -> PlayoffField:
    afc = tuple(PlayoffTeam(team=f"AFC{seed}", seed=seed) for seed in CONFERENCE_SEEDS)
    nfc = tuple(PlayoffTeam(team=f"NFC{seed}", seed=seed) for seed in CONFERENCE_SEEDS)
    return PlayoffField(afc=afc, nfc=nfc)
