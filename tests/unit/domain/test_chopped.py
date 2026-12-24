from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from typing import cast

import pytest

from ffkb.domain.chopped import (
    ChoppedAmbiguityError,
    ChoppedLeague,
    ChoppedRound,
    init_chopped_league,
)
from ffkb.domain.playoffs import chop_counts, chopped_faab_budget

FIVE_TEAMS: dict[str, tuple[str, ...]] = {
    "alpha": ("a-qb", "a-rb"),
    "bravo": ("b-qb", "b-rb"),
    "charlie": ("c-qb", "c-rb"),
    "delta": ("d-qb", "d-rb"),
    "echo": ("e-qb", "e-rb"),
}

FIVE_WEEKS: list[dict[str, float]] = [
    {"alpha": 100.0, "bravo": 90.0, "charlie": 80.0, "delta": 70.0, "echo": 60.0},
    {"alpha": 101.0, "bravo": 95.0, "charlie": 88.0, "delta": 65.0},
    {"alpha": 99.0, "bravo": 96.0, "charlie": 90.0},
    {"alpha": 120.0, "bravo": 110.0},
]

TWELVE_TEAMS: dict[str, tuple[str, ...]] = {
    f"team-{n:02d}": (f"p{n:02d}-a", f"p{n:02d}-b") for n in range(1, 13)
}


def _ranked_scores(teams: Sequence[str]) -> dict[str, float]:
    return {team: float(100 - 5 * index) for index, team in enumerate(teams)}


def _play(league: ChoppedLeague, weeks: Sequence[Mapping[str, float]]) -> list[ChoppedRound]:
    rounds: list[ChoppedRound] = []
    for scores in weeks:
        result = league.advance_round(scores)
        rounds.append(result)
        league = result.league
    return rounds


def test_new_league_starts_with_every_team_alive() -> None:
    league = init_chopped_league(FIVE_TEAMS)
    assert league.survivors == tuple(FIVE_TEAMS)
    assert league.rounds_played == 0
    assert league.eliminated == ()
    assert league.waiver_players == ()
    assert league.champion is None
    assert not league.finished


def test_five_team_league_crowns_one_champion_with_published_chops() -> None:
    rounds = _play(init_chopped_league(FIVE_TEAMS), FIVE_WEEKS)
    assert [round_.eliminated for round_ in rounds] == [
        ("echo",),
        ("delta",),
        ("charlie",),
        ("bravo",),
    ]
    assert [round_.survivors for round_ in rounds] == [
        ("alpha", "bravo", "charlie", "delta"),
        ("alpha", "bravo", "charlie"),
        ("alpha", "bravo"),
        ("alpha",),
    ]
    assert [round_.champion for round_ in rounds] == [None, None, None, "alpha"]
    assert [round_.number for round_ in rounds] == [1, 2, 3, 4]
    final = rounds[-1].league
    assert final.champion == "alpha"
    assert final.survivors == ("alpha",)
    assert final.eliminated == ("echo", "delta", "charlie", "bravo")
    assert final.rounds_played == 4
    assert final.finished


def test_twelve_team_league_crowns_one_champion_with_published_chops() -> None:
    names = list(TWELVE_TEAMS)
    weeks = [_ranked_scores(names[:alive]) for alive in (12, 8, 4, 2)]
    rounds = _play(init_chopped_league(TWELVE_TEAMS), weeks)
    assert [round_.eliminated for round_ in rounds] == [
        ("team-09", "team-10", "team-11", "team-12"),
        ("team-05", "team-06", "team-07", "team-08"),
        ("team-03", "team-04"),
        ("team-02",),
    ]
    assert rounds[-1].champion == "team-01"
    assert rounds[-1].survivors == ("team-01",)
    assert rounds[-1].league.eliminated == (
        "team-09",
        "team-10",
        "team-11",
        "team-12",
        "team-05",
        "team-06",
        "team-07",
        "team-08",
        "team-03",
        "team-04",
        "team-02",
    )


@pytest.mark.parametrize("size", range(5, 13))
def test_every_published_size_ends_with_one_champion(size: int) -> None:
    teams = {f"t{n:02d}": (f"p{n:02d}",) for n in range(1, size + 1)}
    names = list(teams)
    weeks: list[dict[str, float]] = []
    chopped: list[str] = []
    alive = size
    for chop in chop_counts(size):
        weeks.append(_ranked_scores(names[:alive]))
        chopped.extend(names[alive - chop : alive])
        alive -= chop
    rounds = _play(init_chopped_league(teams), weeks)
    final = rounds[-1].league
    assert alive == 1
    assert [len(round_.eliminated) for round_ in rounds] == list(chop_counts(size))
    assert final.champion == names[0]
    assert final.survivors == (names[0],)
    assert final.eliminated == tuple(chopped)
    assert final.rounds_played == 4
    assert final.finished


def test_eliminated_team_is_never_scored_or_eliminated_twice() -> None:
    first = init_chopped_league(FIVE_TEAMS).advance_round(FIVE_WEEKS[0])
    assert first.eliminated == ("echo",)
    with pytest.raises(ValueError, match="echo is eliminated"):
        first.league.advance_round({**FIVE_WEEKS[1], "echo": 50.0})
    final = _play(first.league, FIVE_WEEKS[1:])[-1].league
    assert len(set(final.eliminated)) == len(final.eliminated) == 4
    assert not set(final.eliminated) & set(final.survivors)
    assert set(final.eliminated) | set(final.survivors) == set(FIVE_TEAMS)


def test_waiver_players_accumulate_once_in_elimination_order() -> None:
    rounds = _play(init_chopped_league(FIVE_TEAMS), FIVE_WEEKS)
    assert [round_.waiver_additions for round_ in rounds] == [
        FIVE_TEAMS["echo"],
        FIVE_TEAMS["delta"],
        FIVE_TEAMS["charlie"],
        FIVE_TEAMS["bravo"],
    ]
    final = rounds[-1].league
    expected = (
        *FIVE_TEAMS["echo"],
        *FIVE_TEAMS["delta"],
        *FIVE_TEAMS["charlie"],
        *FIVE_TEAMS["bravo"],
    )
    assert final.waiver_players == expected
    assert len(set(final.waiver_players)) == len(final.waiver_players)
    assert not set(final.waiver_players) & set(FIVE_TEAMS["alpha"])
    for round_ in rounds:
        assert round_.league.waiver_players == tuple(
            player for done in rounds[: round_.number] for player in done.waiver_additions
        )


BOUNDARY_TIE: dict[str, float] = {
    "alpha": 100.0,
    "bravo": 90.0,
    "charlie": 80.0,
    "delta": 70.0,
    "echo": 70.0,
}


def test_boundary_tie_without_order_raises_ambiguity() -> None:
    with pytest.raises(ChoppedAmbiguityError, match=r"round 1 elimination boundary.*delta.*echo"):
        init_chopped_league(FIVE_TEAMS).advance_round(BOUNDARY_TIE)


def test_ambiguity_error_is_a_value_error() -> None:
    assert issubclass(ChoppedAmbiguityError, ValueError)


def test_boundary_tie_resolves_with_explicit_order() -> None:
    order = ("alpha", "bravo", "charlie", "echo", "delta")
    result = init_chopped_league(FIVE_TEAMS).advance_round(BOUNDARY_TIE, order=order)
    assert result.eliminated == ("delta",)
    assert result.survivors == ("alpha", "bravo", "charlie", "echo")
    assert result.waiver_additions == FIVE_TEAMS["delta"]


def test_tie_away_from_elimination_boundary_needs_no_order() -> None:
    scores = {"alpha": 100.0, "bravo": 90.0, "charlie": 90.0, "delta": 80.0, "echo": 70.0}
    result = init_chopped_league(FIVE_TEAMS).advance_round(scores)
    assert result.eliminated == ("echo",)
    assert result.survivors == ("alpha", "bravo", "charlie", "delta")


def test_three_way_boundary_tie_names_every_tied_team() -> None:
    scores = {"alpha": 100.0, "bravo": 90.0, "charlie": 80.0, "delta": 80.0, "echo": 80.0}
    with pytest.raises(ChoppedAmbiguityError, match=r"charlie.*delta.*echo"):
        init_chopped_league(FIVE_TEAMS).advance_round(scores)


def test_champion_tie_without_order_raises_ambiguity() -> None:
    big_game = _play(init_chopped_league(FIVE_TEAMS), FIVE_WEEKS[:3])[-1].league
    with pytest.raises(ChoppedAmbiguityError, match=r"round 4 champion boundary.*alpha.*bravo"):
        big_game.advance_round({"alpha": 110.0, "bravo": 110.0})


def test_champion_tie_resolves_with_explicit_order() -> None:
    big_game = _play(init_chopped_league(FIVE_TEAMS), FIVE_WEEKS[:3])[-1].league
    result = big_game.advance_round({"alpha": 110.0, "bravo": 110.0}, order=("bravo", "alpha"))
    assert result.champion == "bravo"
    assert result.survivors == ("bravo",)
    assert result.eliminated == ("alpha",)
    assert result.waiver_additions == FIVE_TEAMS["alpha"]
    assert result.league.champion == "bravo"
    assert result.league.finished


def test_finished_league_rejects_another_round() -> None:
    final = _play(init_chopped_league(FIVE_TEAMS), FIVE_WEEKS)[-1].league
    with pytest.raises(ValueError, match="finished"):
        final.advance_round({"alpha": 1.0})


@pytest.mark.parametrize(
    ("scores", "message"),
    [
        (
            {"alpha": 1.0, "bravo": 2.0, "charlie": 3.0, "delta": 4.0},
            r"missing scores.*echo",
        ),
        ({**FIVE_WEEKS[0], "zeta": 1.0}, "unknown team zeta"),
        (
            {"alpha": 1.0, "bravo": 2.0, "charlie": 3.0, "delta": 4.0, "echo": float("nan")},
            "echo is not finite",
        ),
    ],
)
def test_invalid_scores_are_rejected(scores: dict[str, float], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        init_chopped_league(FIVE_TEAMS).advance_round(scores)


@pytest.mark.parametrize(
    "order",
    [
        ("alpha", "bravo", "charlie", "delta"),
        ("alpha", "bravo", "charlie", "delta", "zeta"),
        ("alpha", "alpha", "bravo", "charlie", "delta"),
    ],
)
def test_order_that_is_not_a_permutation_of_survivors_is_rejected(
    order: tuple[str, ...],
) -> None:
    with pytest.raises(ValueError, match="permutation of survivors"):
        init_chopped_league(FIVE_TEAMS).advance_round(FIVE_WEEKS[0], order=order)


def test_order_that_contradicts_scores_is_rejected() -> None:
    order = ("bravo", "alpha", "charlie", "delta", "echo")
    with pytest.raises(ValueError, match=r"contradicts scores.*bravo.*alpha"):
        init_chopped_league(FIVE_TEAMS).advance_round(FIVE_WEEKS[0], order=order)


def test_order_may_be_supplied_without_a_tie() -> None:
    order = ("alpha", "bravo", "charlie", "delta", "echo")
    result = init_chopped_league(FIVE_TEAMS).advance_round(FIVE_WEEKS[0], order=order)
    assert result.eliminated == ("echo",)


@pytest.mark.parametrize("size", [4, 13])
def test_init_rejects_sizes_outside_the_published_table(size: int) -> None:
    teams = {f"t{n}": (f"p{n}",) for n in range(size)}
    with pytest.raises(ValueError, match="unsupported chopped league size"):
        init_chopped_league(teams)


def test_init_rejects_player_owned_by_more_than_one_team() -> None:
    teams = {**FIVE_TEAMS, "alpha": ("a-qb", "b-rb")}
    with pytest.raises(ValueError, match="b-rb"):
        init_chopped_league(teams)


def test_init_rejects_empty_team_id() -> None:
    with pytest.raises(ValueError, match="team id"):
        init_chopped_league({"": ("x",), **FIVE_TEAMS})


def test_faab_budget_is_carried_as_contract_data_and_never_mutated() -> None:
    league = init_chopped_league(FIVE_TEAMS)
    assert league.faab_budget == chopped_faab_budget() == 1000
    for scores in FIVE_WEEKS:
        league = league.advance_round(scores).league
        assert league.faab_budget == 1000


def test_direct_construction_freezes_team_ownership() -> None:
    teams = dict(FIVE_TEAMS)
    league = ChoppedLeague(
        teams=teams,
        faab_budget=1000,
        rounds_played=0,
        survivors=tuple(teams),
        eliminated=(),
        waiver_players=(),
        champion=None,
    )
    teams["alpha"] = ("changed",)
    assert league.teams["alpha"] == FIVE_TEAMS["alpha"]
    with pytest.raises(TypeError):
        cast(MutableMapping[str, tuple[str, ...]], league.teams)["alpha"] = ("changed",)
    advanced = league.advance_round(FIVE_WEEKS[0]).league
    with pytest.raises(TypeError):
        cast(MutableMapping[str, tuple[str, ...]], advanced.teams)["alpha"] = ("changed",)
    assert advanced.teams["alpha"] == FIVE_TEAMS["alpha"]


def test_near_tie_higher_score_survives_even_with_reverse_order() -> None:
    scores = {"alpha": 100.0, "bravo": 90.0, "charlie": 80.0, "delta": 70.0, "echo": 70.0 + 5e-10}
    result = init_chopped_league(FIVE_TEAMS).advance_round(scores)
    assert result.eliminated == ("delta",)
    with pytest.raises(ValueError, match="contradicts scores"):
        init_chopped_league(FIVE_TEAMS).advance_round(
            scores, order=("alpha", "bravo", "charlie", "delta", "echo")
        )


def test_direct_construction_rejects_invalid_round_state() -> None:
    with pytest.raises(ValueError, match="survivor count"):
        ChoppedLeague(
            teams=FIVE_TEAMS,
            faab_budget=1000,
            rounds_played=1,
            survivors=tuple(FIVE_TEAMS),
            eliminated=(),
            waiver_players=(),
            champion=None,
        )


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"rounds_played": 5}, "rounds_played"),
        ({"champion": "alpha"}, "only valid after round 4"),
        ({"survivors": ("alpha", "alpha", "charlie", "delta", "echo")}, "must be unique"),
        ({"waiver_players": ("a-qb",)}, "waiver_players"),
        ({"teams": {**FIVE_TEAMS, "bravo": ("a-qb",)}}, "owned more than once"),
    ],
)
def test_direct_construction_rejects_invalid_state(
    updates: dict[str, object], message: str
) -> None:
    state: dict[str, object] = {
        "teams": FIVE_TEAMS,
        "faab_budget": 1000,
        "rounds_played": 0,
        "survivors": tuple(FIVE_TEAMS),
        "eliminated": (),
        "waiver_players": (),
        "champion": None,
    }
    state.update(updates)
    with pytest.raises(ValueError, match=message):
        ChoppedLeague(**state)


def test_completed_round_count_rejects_advance_even_without_champion() -> None:
    finished = _play(init_chopped_league(FIVE_TEAMS), FIVE_WEEKS)[-1].league
    inconsistent = finished.model_copy(update={"champion": None})
    with pytest.raises(ValueError, match="all four rounds"):
        inconsistent.advance_round({"alpha": 1.0})


def test_advance_round_returns_a_new_league_and_leaves_the_old_one_untouched() -> None:
    before = init_chopped_league(FIVE_TEAMS)
    after = before.advance_round(FIVE_WEEKS[0]).league
    assert after is not before
    assert before.rounds_played == 0
    assert before.survivors == tuple(FIVE_TEAMS)
    assert before.eliminated == ()
    assert before.waiver_players == ()
    assert before.champion is None
