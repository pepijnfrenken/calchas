from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from typing import cast

import pytest
from pydantic import ValidationError

from ffkb.domain.chopped import init_chopped_league
from ffkb.domain.chopped_faab import (
    ChoppedFaabSpend,
    ChoppedFaabState,
    advance_chopped_faab_state,
    apply_chopped_faab_add,
    init_chopped_faab_state,
)
from ffkb.domain.models import LeagueRules, Player, PlayerWeekProjection
from ffkb.domain.points import PlayoffRoundInput


def make_player(player_id: str) -> Player:
    return Player(
        player_id=player_id,
        name=player_id,
        team="T1",
        position="QB",
        status="ACTIVE",
        bye_week=None,
    )


def make_rules() -> LeagueRules:
    return LeagueRules(
        season=2024,
        league_id="chopped_faab",
        num_teams=5,
        roster_positions=["QB"],
        scoring_settings={"pass_td": 4.0},
        playoff_teams=5,
        playoff_week_start=15,
        trade_deadline=12,
        waiver_type="faab",
    )


def make_round(player_ids: tuple[str, ...], round_index: int = 0) -> PlayoffRoundInput:
    return PlayoffRoundInput(
        round_index=round_index,
        week=15 + round_index,
        eligible_player_ids=frozenset(player_ids),
        projections={
            player_id: PlayerWeekProjection(
                player_id=player_id,
                week=15 + round_index,
                mean=10.0,
                source_means={"provider": 10.0},
                source_count=1,
                agreement_sd=None,
                availability_probability=1.0,
                projection_status="ok",
            )
            for player_id in player_ids
        },
    )


def make_state() -> ChoppedFaabState:
    league = init_chopped_league(
        {
            "A": ("A-QB",),
            "B": ("B-QB",),
            "C": ("C-QB",),
            "D": ("D-QB",),
            "E": ("E-QB",),
        }
    )
    state = init_chopped_faab_state(
        league,
        {team: 23 for team in league.teams},
        minimum_bid=2,
        bid_increment=3,
    )
    return state.model_copy(update={"waiver_players": ("W-QB",)})


def test_custom_budgets_are_frozen_and_explicit() -> None:
    league = init_chopped_league({team: (f"{team}-QB",) for team in "ABCDE"})
    budgets = dict.fromkeys(league.teams, 9)
    state = init_chopped_faab_state(league, budgets, minimum_bid=2, bid_increment=3)
    budgets["A"] = 100
    assert state.initial_budget_by_team["A"] == 9
    assert state.remaining_budget_by_team["A"] == 9
    with pytest.raises(TypeError):
        cast(MutableMapping[str, int], state.remaining_budget_by_team)["A"] = 1


@pytest.mark.parametrize("bad", [{"A": -1}, {"A": True}])
def test_invalid_or_missing_budgets_are_rejected(bad: Mapping[str, int]) -> None:
    league = init_chopped_league({team: (f"{team}-QB",) for team in "ABCDE"})
    budgets = {team: 10 for team in league.teams}
    budgets.update(bad)
    with pytest.raises((ValueError, ValidationError)):
        init_chopped_faab_state(league, budgets, minimum_bid=1, bid_increment=1)
    with pytest.raises(ValueError):
        init_chopped_faab_state(league, {"A": 10}, minimum_bid=1, bid_increment=1)


@pytest.mark.parametrize("minimum,increment", [(0, 1), (1, 0), (True, 1), (1, True)])
def test_invalid_bid_grid_is_rejected(minimum: int, increment: int) -> None:
    league = init_chopped_league({team: (f"{team}-QB",) for team in "ABCDE"})
    with pytest.raises((ValueError, ValidationError)):
        init_chopped_faab_state(
            league,
            dict.fromkeys(league.teams, 10),
            minimum_bid=minimum,
            bid_increment=increment,
        )


def test_direct_state_rejects_wrong_survivor_count() -> None:
    state = make_state()
    data = state.model_dump(warnings=False)
    data["rosters"] = {**data["rosters"], "D": (), "E": ()}
    data["survivors"] = ("A", "B", "C")
    data["eliminated"] = ("D", "E")
    with pytest.raises(ValidationError, match="survivor count"):
        ChoppedFaabState(**data)


def test_direct_state_rejects_roster_for_eliminated_team() -> None:
    state = make_state()
    league = init_chopped_league(state.rosters)
    chopped_round = league.advance_round(
        {team: score for team, score in zip(league.survivors, (5, 4, 3, 2, 1), strict=True)}
    )
    advanced = advance_chopped_faab_state(state, chopped_round)
    data = advanced.model_dump(warnings=False)
    eliminated = chopped_round.eliminated[0]
    player_id = state.rosters[eliminated][0]
    data["rosters"] = {**data["rosters"], eliminated: (player_id,)}
    data["waiver_players"] = tuple(pid for pid in data["waiver_players"] if pid != player_id)
    with pytest.raises(ValidationError, match="eliminated teams must have empty rosters"):
        ChoppedFaabState(**data)


def test_final_champion_cannot_make_faab_add() -> None:
    state = make_state()
    league = init_chopped_league(state.rosters)
    for _ in range(4):
        scores = {team: score for score, team in enumerate(league.survivors, 1)}
        chopped_round = league.advance_round(scores)
        state = advance_chopped_faab_state(state, chopped_round)
        league = chopped_round.league
    team_id = state.survivors[0]
    drop_player_id = state.rosters[team_id][0]
    players = {player_id: make_player(player_id) for player_id in (drop_player_id, "W-QB")}
    with pytest.raises(ValueError, match="cannot transact after round 4"):
        apply_chopped_faab_add(
            state,
            team_id,
            "W-QB",
            drop_player_id,
            2,
            players,
            make_rules(),
            make_round((drop_player_id, "W-QB"), round_index=3),
        )


def test_add_replaces_drop_and_records_exact_spend_in_order() -> None:
    state = make_state()
    players = {player_id: make_player(player_id) for player_id in ("A-QB", "W-QB")}
    players.update({f"{team}-QB": make_player(f"{team}-QB") for team in "BCDE"})
    result = apply_chopped_faab_add(
        state,
        "A",
        "W-QB",
        "A-QB",
        5,
        players,
        make_rules(),
        make_round(("A-QB", "W-QB")),
    )
    assert result.rosters["A"] == ("W-QB",)
    assert result.waiver_players == ("A-QB",)
    assert result.remaining_budget_by_team["A"] == 18
    with pytest.raises(TypeError):
        cast(MutableMapping[str, tuple[str, ...]], result.rosters)["A"] = ("A-QB",)
    assert result.winning_spend_ledger == (
        ChoppedFaabSpend(
            sequence=1, team_id="A", add_player_id="W-QB", drop_player_id="A-QB", bid=5
        ),
    )
    assert state.rosters["A"] == ("A-QB",)
    assert state.waiver_players == ("W-QB",)
    assert state.remaining_budget_by_team["A"] == 23


def test_add_rejects_bad_bid_player_and_ownership_cases() -> None:
    state = make_state()
    players = {player_id: make_player(player_id) for player_id in ("A-QB", "B-QB", "W-QB", "X-QB")}
    round_input = make_round(("A-QB", "B-QB", "W-QB", "X-QB"))
    args = (state, "A", "W-QB", "A-QB", 5, players, make_rules(), round_input)
    for bid in (1, 4, 26, True):
        with pytest.raises(ValueError):
            apply_chopped_faab_add(*args[:4], bid, *args[5:])
    with pytest.raises(ValueError):
        apply_chopped_faab_add(*args[:4], 22, *args[5:])
    with pytest.raises(ValueError):
        apply_chopped_faab_add(state, "A", "missing", "A-QB", 5, players, make_rules(), round_input)
    with pytest.raises(ValueError):
        apply_chopped_faab_add(state, "A", "X-QB", "A-QB", 5, players, make_rules(), round_input)
    with pytest.raises(ValueError):
        apply_chopped_faab_add(state, "A", "B-QB", "A-QB", 5, players, make_rules(), round_input)
    with pytest.raises(ValueError):
        apply_chopped_faab_add(state, "A", "A-QB", "A-QB", 5, players, make_rules(), round_input)


def test_elimination_waives_current_rosters_without_duplicating_a_transferred_player() -> None:
    state = make_state()
    players = {player_id: make_player(player_id) for player_id in ("A-QB", "W-QB")}
    players.update({f"{team}-QB": make_player(f"{team}-QB") for team in "BCDE"})
    after_add = apply_chopped_faab_add(
        state,
        "A",
        "W-QB",
        "A-QB",
        5,
        players,
        make_rules(),
        make_round(("A-QB", "W-QB")),
    )
    after_transfer = apply_chopped_faab_add(
        after_add,
        "B",
        "A-QB",
        "B-QB",
        2,
        players,
        make_rules(),
        make_round(("A-QB", "B-QB")),
    )
    league = init_chopped_league(state.rosters)
    chopped_round = league.advance_round(
        {team: score for team, score in zip(league.survivors, (1, 5, 4, 3, 2), strict=True)}
    )
    advanced = advance_chopped_faab_state(after_transfer, chopped_round)
    assert advanced.rosters["A"] == ()
    assert advanced.waiver_players == ("B-QB", "W-QB")
    assert advanced.remaining_budget_by_team == after_transfer.remaining_budget_by_team
    assert advanced.winning_spend_ledger == after_transfer.winning_spend_ledger


def test_eliminated_team_cannot_transact_and_round_number_is_sequential() -> None:
    state = make_state()
    league = init_chopped_league(state.rosters)
    chopped_round = league.advance_round(
        {team: score for team, score in zip(league.survivors, (5, 4, 3, 2, 1), strict=True)}
    )
    advanced = advance_chopped_faab_state(state, chopped_round)
    players = {f"{team}-QB": make_player(f"{team}-QB") for team in "ABCDE"}
    players["W-QB"] = make_player("W-QB")
    with pytest.raises(ValueError):
        apply_chopped_faab_add(
            advanced,
            "E",
            "W-QB",
            "E-QB",
            2,
            players,
            make_rules(),
            make_round(("E-QB", "W-QB")),
        )
    with pytest.raises(ValueError):
        advance_chopped_faab_state(advanced, chopped_round)


def _twelve_team_state() -> ChoppedFaabState:
    league = init_chopped_league({f"t{n:02d}": (f"p{n:02d}",) for n in range(1, 13)})
    return init_chopped_faab_state(
        league,
        {team: 23 for team in league.teams},
        minimum_bid=2,
        bid_increment=3,
    )


def test_advance_rejects_round_with_mismatched_league_survivors() -> None:
    state = make_state()
    league = init_chopped_league(state.rosters)
    chopped_round = league.advance_round(
        {team: score for team, score in zip(league.survivors, (5, 4, 3, 2, 1), strict=True)}
    )
    fabricated = chopped_round.model_copy(
        update={"survivors": tuple(reversed(chopped_round.survivors))}
    )
    with pytest.raises(ValueError, match="survivors must match its embedded league"):
        advance_chopped_faab_state(state, fabricated)


def test_advance_rejects_round_with_mismatched_champion() -> None:
    state = make_state()
    league = init_chopped_league(state.rosters)
    for _ in range(3):
        chopped_round = league.advance_round(
            {team: float(index) for index, team in enumerate(league.survivors, 1)}
        )
        state = advance_chopped_faab_state(state, chopped_round)
        league = chopped_round.league
    chopped_round = league.advance_round(
        {team: float(index) for index, team in enumerate(league.survivors, 1)}
    )
    other = next(team for team in state.survivors if team != chopped_round.champion)
    fabricated = chopped_round.model_copy(update={"champion": other})
    with pytest.raises(ValueError, match="champion must match its embedded league"):
        advance_chopped_faab_state(state, fabricated)


def test_advance_rejects_round_with_mismatched_league_eliminated_history() -> None:
    state = _twelve_team_state()
    league = init_chopped_league(state.rosters)
    chopped_round = league.advance_round(
        {team: float(100 - 5 * index) for index, team in enumerate(league.survivors)}
    )
    fabricated = chopped_round.model_copy(
        update={"eliminated": tuple(reversed(chopped_round.eliminated))}
    )
    with pytest.raises(ValueError, match="eliminated history"):
        advance_chopped_faab_state(state, fabricated)


def test_advance_rejects_round_with_mismatched_waiver_additions() -> None:
    state = _twelve_team_state()
    league = init_chopped_league(state.rosters)
    chopped_round = league.advance_round(
        {team: float(100 - 5 * index) for index, team in enumerate(league.survivors)}
    )
    fabricated = chopped_round.model_copy(
        update={"waiver_additions": tuple(reversed(chopped_round.waiver_additions))}
    )
    with pytest.raises(ValueError, match="waiver additions"):
        advance_chopped_faab_state(state, fabricated)
