from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from pydantic import SkipValidation, field_validator, model_validator

from ffkb.domain.chopped import ChoppedLeague, ChoppedRound
from ffkb.domain.models import FrozenModel, LeagueRules, Player
from ffkb.domain.playoffs import chop_counts
from ffkb.domain.points import PlayoffRoundInput, evaluate_playoff_round


class ChoppedFaabSpend(FrozenModel):
    sequence: int
    team_id: str
    add_player_id: str
    drop_player_id: str
    bid: int

    @field_validator("sequence", "bid", mode="before")
    @classmethod
    def _integer_spend_values(cls, value: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("spend sequence and winning bid must be integers")
        return value

    @model_validator(mode="after")
    def _validate_spend(self) -> ChoppedFaabSpend:
        if isinstance(self.sequence, bool) or self.sequence < 1:
            raise ValueError("spend sequence must be a positive integer")
        if isinstance(self.bid, bool) or self.bid < 1:
            raise ValueError("winning bid must be a positive integer")
        if not self.team_id or not self.add_player_id or not self.drop_player_id:
            raise ValueError("spend identifiers must not be empty")
        if self.add_player_id == self.drop_player_id:
            raise ValueError("added and dropped players must differ")
        return self


class ChoppedFaabState(FrozenModel):
    rosters: SkipValidation[Mapping[str, tuple[str, ...]]]
    waiver_players: tuple[str, ...]
    initial_budget_by_team: SkipValidation[Mapping[str, int]]
    remaining_budget_by_team: SkipValidation[Mapping[str, int]]
    winning_spend_ledger: tuple[ChoppedFaabSpend, ...]
    minimum_bid: int
    bid_increment: int
    rounds_played: int
    survivors: tuple[str, ...]
    eliminated: tuple[str, ...]

    @field_validator("rosters", mode="before")
    @classmethod
    def _freeze_rosters(cls, value: Mapping[str, Sequence[str]]) -> Mapping[str, tuple[str, ...]]:
        return MappingProxyType({team: tuple(players) for team, players in value.items()})

    @field_validator("initial_budget_by_team", "remaining_budget_by_team", mode="before")
    @classmethod
    def _freeze_budgets(cls, value: Mapping[str, int]) -> Mapping[str, int]:
        return MappingProxyType(dict(value))

    @field_validator("minimum_bid", "bid_increment", mode="before")
    @classmethod
    def _positive_grid_value(cls, value: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError("bid grid values must be positive integers")
        return value

    @model_validator(mode="after")
    def _validate_state(self) -> ChoppedFaabState:
        teams = set(self.rosters)
        if not teams or any(not team for team in teams):
            raise ValueError("rosters must contain nonempty team ids")
        if set(self.initial_budget_by_team) != teams or set(self.remaining_budget_by_team) != teams:
            raise ValueError("budget keys must match roster team ids")
        for budgets in (self.initial_budget_by_team, self.remaining_budget_by_team):
            if any(
                isinstance(amount, bool) or not isinstance(amount, int) or amount < 0
                for amount in budgets.values()
            ):
                raise ValueError("budgets must be nonnegative integers")
        owner: dict[str, str] = {}
        for team, roster in self.rosters.items():
            if len(set(roster)) != len(roster):
                raise ValueError(f"roster for {team} contains duplicate players")
            for player_id in roster:
                if player_id in owner:
                    raise ValueError(
                        f"player {player_id} is owned more than once: {owner[player_id]}, {team}"
                    )
                owner[player_id] = team
        if len(set(self.waiver_players)) != len(self.waiver_players):
            raise ValueError("waiver players must be unique")
        overlap = set(owner) & set(self.waiver_players)
        if overlap:
            raise ValueError(f"waiver players cannot be owned: {', '.join(sorted(overlap))}")
        if len(set(self.survivors)) != len(self.survivors) or len(set(self.eliminated)) != len(
            self.eliminated
        ):
            raise ValueError("survivors and eliminated teams must be unique")
        if set(self.survivors) & set(self.eliminated):
            raise ValueError("survivors and eliminated teams must be disjoint")
        if set(self.survivors) | set(self.eliminated) != teams:
            raise ValueError("survivors and eliminated must partition all teams")
        if isinstance(self.rounds_played, bool) or not 0 <= self.rounds_played <= 4:
            raise ValueError("rounds_played must be between 0 and 4")
        expected_survivors = len(teams) - sum(chop_counts(len(teams))[: self.rounds_played])
        if len(self.survivors) != expected_survivors:
            raise ValueError(f"invalid survivor count: expected {expected_survivors}")
        if self.rounds_played == 4 and len(self.survivors) != 1:
            raise ValueError("exactly one survivor must remain after round 4")
        if any(self.rosters[team] for team in self.eliminated):
            raise ValueError("eliminated teams must have empty rosters")
        if any(
            spend.sequence != sequence
            for sequence, spend in enumerate(self.winning_spend_ledger, 1)
        ):
            raise ValueError("winning spend ledger sequences must be consecutive from 1")
        if any(spend.team_id not in teams for spend in self.winning_spend_ledger):
            raise ValueError("winning spend ledger contains an unknown team")
        spent = {team: 0 for team in teams}
        for spend in self.winning_spend_ledger:
            spent[spend.team_id] += spend.bid
        if any(
            self.remaining_budget_by_team[team] != self.initial_budget_by_team[team] - spent[team]
            for team in teams
        ):
            raise ValueError("remaining budgets must equal initial budgets minus winning spend")
        return self


def init_chopped_faab_state(
    league: ChoppedLeague,
    initial_budget_by_team: Mapping[str, int],
    minimum_bid: int,
    bid_increment: int,
) -> ChoppedFaabState:
    if set(initial_budget_by_team) != set(league.teams):
        raise ValueError("initial budget keys must match league team ids")
    rosters = {
        team: league.teams[team] if team in league.survivors else () for team in league.teams
    }
    budgets = dict(initial_budget_by_team)
    return ChoppedFaabState(
        rosters=rosters,
        waiver_players=league.waiver_players,
        initial_budget_by_team=budgets,
        remaining_budget_by_team=budgets,
        winning_spend_ledger=(),
        minimum_bid=minimum_bid,
        bid_increment=bid_increment,
        rounds_played=league.rounds_played,
        survivors=league.survivors,
        eliminated=league.eliminated,
    )


def apply_chopped_faab_add(
    state: ChoppedFaabState,
    team_id: str,
    add_player_id: str,
    drop_player_id: str,
    bid: int,
    players: Mapping[str, Player],
    rules: LeagueRules,
    round_input: PlayoffRoundInput,
) -> ChoppedFaabState:
    if state.rounds_played == 4:
        raise ValueError("teams cannot transact after round 4")
    if team_id not in state.survivors:
        raise ValueError(f"team {team_id} is not a surviving team")
    if isinstance(bid, bool) or not isinstance(bid, int):
        raise ValueError("bid must be an integer")
    if bid < state.minimum_bid or (bid - state.minimum_bid) % state.bid_increment:
        raise ValueError("bid is not on the configured bid grid")
    if bid > state.remaining_budget_by_team[team_id]:
        raise ValueError("bid exceeds remaining budget")
    if add_player_id not in state.waiver_players:
        raise ValueError(f"player {add_player_id} is not available on waivers")
    if add_player_id in {player_id for roster in state.rosters.values() for player_id in roster}:
        raise ValueError(f"player {add_player_id} is already owned")
    if drop_player_id not in state.rosters[team_id]:
        raise ValueError(f"player {drop_player_id} is not owned by team {team_id}")
    if add_player_id == drop_player_id:
        raise ValueError("added and dropped players must differ")
    if add_player_id not in players or drop_player_id not in players:
        raise ValueError("added and dropped players must exist in players")
    roster = state.rosters[team_id]
    replaced = tuple(
        add_player_id if player_id == drop_player_id else player_id for player_id in roster
    )
    evaluate_playoff_round(replaced, players, rules, round_input)
    rosters = dict(state.rosters)
    rosters[team_id] = replaced
    remaining = dict(state.remaining_budget_by_team)
    remaining[team_id] -= bid
    spend = ChoppedFaabSpend(
        sequence=len(state.winning_spend_ledger) + 1,
        team_id=team_id,
        add_player_id=add_player_id,
        drop_player_id=drop_player_id,
        bid=bid,
    )
    return ChoppedFaabState(
        rosters=rosters,
        waiver_players=(
            *(player_id for player_id in state.waiver_players if player_id != add_player_id),
            drop_player_id,
        ),
        initial_budget_by_team=state.initial_budget_by_team,
        remaining_budget_by_team=remaining,
        winning_spend_ledger=(*state.winning_spend_ledger, spend),
        minimum_bid=state.minimum_bid,
        bid_increment=state.bid_increment,
        rounds_played=state.rounds_played,
        survivors=state.survivors,
        eliminated=state.eliminated,
    )


def advance_chopped_faab_state(
    state: ChoppedFaabState,
    chopped_round: ChoppedRound,
) -> ChoppedFaabState:
    if chopped_round.number != state.rounds_played + 1:
        raise ValueError("chopped round number must follow the FAAB state round")
    league = chopped_round.league
    if chopped_round.number != league.rounds_played:
        raise ValueError("chopped round number must match its embedded league")
    if chopped_round.survivors != league.survivors:
        raise ValueError("chopped round survivors must match its embedded league")
    if chopped_round.champion != league.champion:
        raise ValueError("chopped round champion must match its embedded league")
    if league.eliminated != (*state.eliminated, *chopped_round.eliminated):
        raise ValueError("chopped round must extend the embedded league eliminated history")
    expected_waivers = tuple(
        player for team in chopped_round.eliminated for player in league.teams[team]
    )
    if chopped_round.waiver_additions != expected_waivers:
        raise ValueError("chopped round waiver additions must match eliminated bracket ownership")
    newly_eliminated = chopped_round.eliminated
    if (
        len(set(newly_eliminated)) != len(newly_eliminated)
        or any(team not in state.survivors for team in newly_eliminated)
        or set(chopped_round.survivors) != set(state.survivors) - set(newly_eliminated)
    ):
        raise ValueError("chopped round must partition the current survivors")
    rosters = dict(state.rosters)
    additions: list[str] = []
    for team in newly_eliminated:
        additions.extend(rosters[team])
        rosters[team] = ()
    survivors = chopped_round.survivors
    eliminated = (*state.eliminated, *newly_eliminated)
    return ChoppedFaabState(
        rosters=rosters,
        waiver_players=(*state.waiver_players, *additions),
        initial_budget_by_team=state.initial_budget_by_team,
        remaining_budget_by_team=state.remaining_budget_by_team,
        winning_spend_ledger=state.winning_spend_ledger,
        minimum_bid=state.minimum_bid,
        bid_increment=state.bid_increment,
        rounds_played=chopped_round.number,
        survivors=survivors,
        eliminated=eliminated,
    )
