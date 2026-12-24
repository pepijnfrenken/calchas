from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from itertools import pairwise
from types import MappingProxyType

from pydantic import SkipValidation, field_validator, model_validator

from ffkb.domain.models import FrozenModel
from ffkb.domain.playoffs import chop_counts, chopped_faab_budget


class ChoppedAmbiguityError(ValueError):
    pass


class ChoppedLeague(FrozenModel):
    teams: SkipValidation[Mapping[str, tuple[str, ...]]]
    faab_budget: int
    rounds_played: int
    survivors: tuple[str, ...]
    eliminated: tuple[str, ...]
    waiver_players: tuple[str, ...]
    champion: str | None

    @field_validator("teams", mode="before")
    @classmethod
    def _freeze_teams(cls, value: Mapping[str, Sequence[str]]) -> Mapping[str, tuple[str, ...]]:
        return MappingProxyType({team: tuple(players) for team, players in value.items()})

    @model_validator(mode="after")
    def _validate_state(self) -> ChoppedLeague:
        counts = chop_counts(len(self.teams))
        if any(not team for team in self.teams):
            raise ValueError("chopped team id must not be empty")
        owner: dict[str, str] = {}
        for team, players in self.teams.items():
            for player in players:
                if player in owner:
                    raise ValueError(
                        f"player {player} is owned more than once: {owner[player]}, {team}"
                    )
                owner[player] = team
        if not 0 <= self.rounds_played <= 4:
            raise ValueError("rounds_played must be between 0 and 4")
        expected_survivors = len(self.teams) - sum(counts[: self.rounds_played])
        if len(self.survivors) != expected_survivors:
            raise ValueError(f"invalid survivor count: expected {expected_survivors}")
        if len(set(self.survivors)) != len(self.survivors) or len(set(self.eliminated)) != len(
            self.eliminated
        ):
            raise ValueError("survivors and eliminated teams must be unique")
        if set(self.survivors) & set(self.eliminated):
            raise ValueError("survivors and eliminated teams must be disjoint")
        if set(self.survivors) | set(self.eliminated) != set(self.teams):
            raise ValueError("survivors and eliminated must partition all teams")
        if self.rounds_played == 4:
            if (
                self.champion != (self.survivors[0] if len(self.survivors) == 1 else None)
                or len(self.survivors) != 1
            ):
                raise ValueError("champion must equal the sole final survivor after round 4")
        elif self.champion is not None:
            raise ValueError("champion is only valid after round 4")
        expected_waivers = tuple(player for team in self.eliminated for player in self.teams[team])
        if self.waiver_players != expected_waivers:
            raise ValueError("waiver_players must match eliminated ownership in elimination order")
        return self

    @property
    def finished(self) -> bool:
        return self.champion is not None

    def advance_round(
        self,
        scores: Mapping[str, float],
        order: Sequence[str] | None = None,
    ) -> ChoppedRound:
        if self.rounds_played == 4:
            raise ValueError("chopped league is finished after all four rounds")
        if self.finished:
            raise ValueError(f"chopped league is finished: champion is {self.champion}")
        number = self.rounds_played + 1
        chop = chop_counts(len(self.teams))[self.rounds_played]
        points = _validated_scores(self, scores)
        ranked = _ranked_survivors(self, points, order, chop, number)
        cut = len(ranked) - chop
        survivors, eliminated = ranked[:cut], ranked[cut:]
        additions = tuple(player for team in eliminated for player in self.teams[team])
        champion = survivors[0] if len(survivors) == 1 else None
        league = ChoppedLeague(
            teams=self.teams,
            faab_budget=self.faab_budget,
            rounds_played=number,
            survivors=survivors,
            eliminated=(*self.eliminated, *eliminated),
            waiver_players=(*self.waiver_players, *additions),
            champion=champion,
        )
        return ChoppedRound(
            number=number,
            survivors=survivors,
            eliminated=eliminated,
            waiver_additions=additions,
            champion=champion,
            league=league,
        )


class ChoppedRound(FrozenModel):
    number: int
    survivors: tuple[str, ...]
    eliminated: tuple[str, ...]
    waiver_additions: tuple[str, ...]
    champion: str | None
    league: ChoppedLeague


def init_chopped_league(teams: Mapping[str, Sequence[str]]) -> ChoppedLeague:
    chop_counts(len(teams))
    owner: dict[str, str] = {}
    rosters: dict[str, tuple[str, ...]] = {}
    for team, players in teams.items():
        if not team:
            raise ValueError("chopped team id must not be empty")
        rosters[team] = tuple(players)
        for player in players:
            if player in owner:
                raise ValueError(
                    f"player {player} is owned more than once: {owner[player]}, {team}"
                )
            owner[player] = team
    return ChoppedLeague(
        teams=rosters,
        faab_budget=chopped_faab_budget(),
        rounds_played=0,
        survivors=tuple(teams),
        eliminated=(),
        waiver_players=(),
        champion=None,
    )


def _validated_scores(
    league: ChoppedLeague,
    scores: Mapping[str, float],
) -> dict[str, float]:
    missing = [team for team in league.survivors if team not in scores]
    if missing:
        raise ValueError(f"missing scores for teams: {', '.join(missing)}")
    points: dict[str, float] = {}
    for team, score in scores.items():
        if team in league.eliminated:
            raise ValueError(f"team {team} is eliminated and cannot be scored again")
        if team not in league.survivors:
            raise ValueError(f"unknown team {team} in scores")
        if not math.isfinite(score):
            raise ValueError(f"score for team {team} is not finite: {score}")
        points[team] = score
    return points


def _tied(first: float, second: float) -> bool:
    return first == second


def _ranked_survivors(
    league: ChoppedLeague,
    points: Mapping[str, float],
    order: Sequence[str] | None,
    chop: int,
    number: int,
) -> tuple[str, ...]:
    if order is not None:
        return _validated_order(league, tuple(order), points)
    ranked = tuple(sorted(league.survivors, key=lambda team: -points[team]))
    cut = len(ranked) - chop
    if _tied(points[ranked[cut - 1]], points[ranked[cut]]):
        tied = [team for team in ranked if _tied(points[team], points[ranked[cut]])]
        boundary = "champion" if cut == 1 else "elimination"
        raise ChoppedAmbiguityError(
            f"round {number} {boundary} boundary tie at {points[ranked[cut]]} between "
            f"{', '.join(tied)}; pass an explicit total order"
        )
    return ranked


def _validated_order(
    league: ChoppedLeague,
    order: tuple[str, ...],
    points: Mapping[str, float],
) -> tuple[str, ...]:
    if sorted(order) != sorted(league.survivors):
        raise ValueError(
            f"order must be a permutation of survivors {list(league.survivors)}; got {list(order)}"
        )
    for higher, lower in pairwise(order):
        if points[higher] < points[lower]:
            raise ValueError(
                f"order contradicts scores: {higher} ranks above {lower} but scored "
                f"{points[higher]} < {points[lower]}"
            )
    return order
