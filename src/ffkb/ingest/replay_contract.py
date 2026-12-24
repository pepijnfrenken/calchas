from __future__ import annotations

import json
from typing import Literal

from pydantic import field_validator, model_validator

from ffkb.domain.chopped import init_chopped_league
from ffkb.domain.models import FrozenModel, LeagueRules, Player
from ffkb.domain.points import PlayoffRoundInput
from ffkb.model.playoff_replay import (
    ChoppedReplayResult,
    PointsReplayResult,
    replay_chopped,
    replay_points,
)

ReplayFormat = Literal["chopped", "points"]


class ReplayInput(FrozenModel):
    format: ReplayFormat
    players: dict[str, Player]
    rules: LeagueRules
    rosters: dict[str, tuple[str, ...]]
    rounds: tuple[PlayoffRoundInput, ...]

    @field_validator("rosters")
    @classmethod
    def _freeze_rosters(cls, rosters: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
        return {team: tuple(players) for team, players in rosters.items()}

    @model_validator(mode="after")
    def _validate_contract(self) -> ReplayInput:
        if len(self.rosters) != self.rules.num_teams:
            raise ValueError(
                f"rosters count {len(self.rosters)} does not match rules.num_teams "
                f"{self.rules.num_teams}"
            )
        if self.rules.playoff_format != self.format:
            raise ValueError(
                f"rules.playoff_format {self.rules.playoff_format!r} does not match "
                f"contract format {self.format!r}"
            )
        return self


def parse_replay(
    payload: str,
) -> tuple[ReplayFormat, ChoppedReplayResult | PointsReplayResult]:
    data = json.loads(payload)
    contract = ReplayInput.model_validate(data)
    if contract.format == "chopped":
        league = init_chopped_league(contract.rosters)
        result = replay_chopped(league, contract.players, contract.rules, contract.rounds)
    else:
        result = replay_points(contract.rosters, contract.players, contract.rules, contract.rounds)
    return contract.format, result
