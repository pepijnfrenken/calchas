from __future__ import annotations

import pytest

from ffkb.domain.lineup import can_form_legal_lineup, legal_lineups, slot_accepts, starting_slots
from ffkb.domain.models import LeagueRules, Player, Position
from ffkb.domain.playoffs import (
    CHOP_COUNTS,
    PlayoffFormat,
    chop_counts,
    default_roster_positions,
    transactions_disabled,
)


def test_chop_counts_match_sleeper_published_table() -> None:
    published = {
        12: (4, 4, 2, 1),
        11: (4, 3, 2, 1),
        10: (4, 2, 2, 1),
        9: (3, 2, 2, 1),
        8: (3, 1, 2, 1),
        7: (2, 1, 2, 1),
        6: (1, 1, 2, 1),
        5: (1, 1, 1, 1),
    }
    assert published == CHOP_COUNTS
    for size, counts in published.items():
        assert chop_counts(size) == counts


@pytest.mark.parametrize("size", [1, 2, 3, 4, 13, 14, 20])
def test_chop_counts_reject_sizes_outside_5_to_12(size: int) -> None:
    assert size not in CHOP_COUNTS
    with pytest.raises(ValueError):
        chop_counts(size)


def test_format_defaults_to_standard() -> None:
    rules = LeagueRules(
        season=2026,
        league_id="L",
        num_teams=8,
        roster_positions=["QB", "RB", "WR", "BN"],
        scoring_settings={},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=None,
        waiver_type="rolling",
    )
    assert rules.playoff_format == "standard"


def test_formats_are_closed_set() -> None:
    assert set(PlayoffFormat.__args__) == {"standard", "chopped", "points"}


def test_transactions_disabled_only_for_points() -> None:
    assert not transactions_disabled("standard")
    assert not transactions_disabled("chopped")
    assert transactions_disabled("points")


def test_default_roster_positions_chopped_shape() -> None:
    assert default_roster_positions("chopped", 6) == [
        "SF",
        "RB",
        "WR",
        "FLEX",
        "FLEX",
        "FLEX",
        "BN",
    ]


def test_default_roster_positions_points_bench_scales() -> None:
    assert default_roster_positions("points", 8) == [
        "SF",
        "RB",
        "WR",
        "FLEX",
        "FLEX",
        "BN",
        "BN",
        "BN",
        "BN",
    ]
    assert default_roster_positions("points", 9) == [
        "SF",
        "RB",
        "WR",
        "FLEX",
        "FLEX",
        "BN",
        "BN",
    ]


@pytest.mark.parametrize("size", [5, 12])
def test_chopped_default_roster_accepts_published_sizes(size: int) -> None:
    assert default_roster_positions("chopped", size) == [
        "SF",
        "RB",
        "WR",
        "FLEX",
        "FLEX",
        "FLEX",
        "BN",
    ]


@pytest.mark.parametrize("size", [4, 13])
def test_chopped_default_roster_rejects_out_of_table_sizes(size: int) -> None:
    with pytest.raises(ValueError):
        default_roster_positions("chopped", size)


@pytest.mark.parametrize("size", [4, 8])
def test_points_default_roster_bench_four_for_small_sizes(size: int) -> None:
    assert default_roster_positions("points", size) == [
        "SF",
        "RB",
        "WR",
        "FLEX",
        "FLEX",
        "BN",
        "BN",
        "BN",
        "BN",
    ]


@pytest.mark.parametrize("size", [9, 12])
def test_points_default_roster_bench_two_for_large_sizes(size: int) -> None:
    assert default_roster_positions("points", size) == [
        "SF",
        "RB",
        "WR",
        "FLEX",
        "FLEX",
        "BN",
        "BN",
    ]


@pytest.mark.parametrize("size", [3, 13])
def test_points_default_roster_rejects_out_of_table_sizes(size: int) -> None:
    with pytest.raises(ValueError):
        default_roster_positions("points", size)


def test_chopped_faab_budget_is_published_default() -> None:
    from ffkb.domain.playoffs import CHOPPED_FAAB_BUDGET, PlayoffContract, chopped_faab_budget

    assert CHOPPED_FAAB_BUDGET == 1000
    assert chopped_faab_budget() == 1000
    chopped = PlayoffContract(format="chopped", num_teams=6)
    assert chopped.default_faab_budget == 1000
    assert PlayoffContract(format="points", num_teams=6).default_faab_budget is None


def test_standard_format_raises_for_default_roster_positions() -> None:
    with pytest.raises(ValueError):
        default_roster_positions("standard", 8)


def test_default_roster_contract_method_returns_format_defaults() -> None:
    from ffkb.domain.playoffs import PlayoffContract

    assert PlayoffContract(format="standard", num_teams=12).default_roster() is None
    assert PlayoffContract(format="chopped", num_teams=None).default_roster() is None
    assert PlayoffContract(
        format="chopped", num_teams=12
    ).default_roster() == default_roster_positions("chopped", 12)
    assert PlayoffContract(format="points", num_teams=8).default_roster() == (
        default_roster_positions("points", 8)
    )


def test_chopped_faab_budget_requires_published_league_size() -> None:
    from ffkb.domain.playoffs import PlayoffContract

    assert PlayoffContract(format="chopped", num_teams=None).default_faab_budget is None
    assert PlayoffContract(format="chopped", num_teams=4).default_faab_budget is None
    assert PlayoffContract(format="chopped", num_teams=12).default_faab_budget == 1000


def test_sf_accepts_identical_positions_to_super_flex() -> None:
    for position in ("QB", "RB", "WR", "TE"):
        assert slot_accepts("SF", position) is slot_accepts("SUPER_FLEX", position)
    for position in ("K", "DEF"):
        assert slot_accepts("SF", position) is slot_accepts("SUPER_FLEX", position)


def _rules_with_slot(slot: str) -> LeagueRules:
    return LeagueRules(
        season=2026,
        league_id="L",
        num_teams=12,
        roster_positions=["QB", slot, "RB", "WR", "TE", "FLEX", "BN"],
        scoring_settings={},
        playoff_teams=6,
        playoff_week_start=15,
        trade_deadline=None,
        waiver_type="rolling",
    )


def test_sf_and_super_flex_rules_produce_identical_legality() -> None:
    players = _make_players()
    sf_rules = _rules_with_slot("SF")
    super_rules = _rules_with_slot("SUPER_FLEX")
    assert starting_slots(sf_rules) == [
        "QB",
        "SF",
        "RB",
        "WR",
        "TE",
        "FLEX",
    ]
    sf_lineups = legal_lineups(list(players), players, sf_rules)
    super_lineups = legal_lineups(list(players), players, super_rules)
    assert sf_lineups
    assert super_lineups
    assert [sorted(lineup.player_ids) for lineup in sf_lineups] == [
        sorted(lineup.player_ids) for lineup in super_lineups
    ]
    assert can_form_legal_lineup(list(players), players, sf_rules)
    assert can_form_legal_lineup(list(players), players, super_rules)


def _player(player_id: str, position: Position) -> Player:
    return Player(
        player_id=player_id,
        name=player_id,
        team="X",
        position=position,
        status="ACTIVE",
        bye_week=None,
    )


def _make_players() -> dict[str, Player]:
    specs: list[tuple[str, Position]] = [
        ("q", "QB"),
        ("r1", "RB"),
        ("r2", "RB"),
        ("w1", "WR"),
        ("w2", "WR"),
        ("te", "TE"),
        ("te2", "TE"),
        ("bench", "WR"),
    ]
    return {pid: _player(pid, position) for pid, position in specs}


def test_production_chopped_roster_forms_legal_lineup_with_sf() -> None:
    rules = LeagueRules(
        season=2026,
        league_id="L",
        num_teams=12,
        roster_positions=default_roster_positions("chopped", 12),
        scoring_settings={},
        playoff_teams=12,
        playoff_week_start=0,
        trade_deadline=None,
        waiver_type="faab",
    )
    players = {
        "q": _player("q", "QB"),
        "r1": _player("r1", "RB"),
        "w1": _player("w1", "WR"),
        "f1": _player("f1", "WR"),
        "f2": _player("f2", "RB"),
        "f3": _player("f3", "TE"),
        "b1": _player("b1", "WR"),
    }
    assert slot_accepts("SF", "QB")
    assert can_form_legal_lineup(list(players), players, rules)


def test_league_rules_accepts_explicit_nonstandard_format() -> None:
    rules = LeagueRules(
        season=2026,
        league_id="L",
        num_teams=12,
        roster_positions=["SF", "RB", "WR", "FLEX", "BN"],
        scoring_settings={},
        playoff_teams=12,
        playoff_week_start=0,
        trade_deadline=None,
        waiver_type="faab",
        playoff_format="points",
    )
    assert rules.playoff_format == "points"


def _raw_league(playoff_format: object = None) -> dict:
    return {
        "season": "2026",
        "league_id": "L",
        "total_rosters": 12,
        "roster_positions": ["QB", "RB", "BN"],
        "settings": {"num_teams": 12, "playoff_teams": 6, "playoff_week_start": 15},
        "scoring_settings": {},
        **({"playoff_format": playoff_format} if playoff_format is not None else {}),
    }


def test_normalize_league_defaults_to_standard_when_key_absent() -> None:
    from ffkb.ingest.snapshot import normalize_league

    rules = normalize_league(_raw_league())
    assert rules.playoff_format == "standard"


def test_normalize_league_reads_explicit_points_format() -> None:
    from ffkb.ingest.snapshot import normalize_league

    rules = normalize_league(_raw_league("points"))
    assert rules.playoff_format == "points"


def test_normalize_league_rejects_unknown_format_key() -> None:
    from ffkb.ingest.snapshot import normalize_league

    with pytest.raises(ValueError):
        normalize_league(_raw_league("bracket"))


@pytest.mark.parametrize(
    "value",
    [
        pytest.param([], id="list"),
        pytest.param({}, id="dict"),
        pytest.param(3, id="number"),
    ],
)
def test_normalize_league_rejects_non_string_format(value: object) -> None:
    from ffkb.ingest.snapshot import normalize_league

    with pytest.raises(ValueError):
        normalize_league(_raw_league(value))
