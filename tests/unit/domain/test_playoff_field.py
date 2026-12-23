from __future__ import annotations

from typing import cast

import pytest
from pydantic import ValidationError

from ffkb.domain.playoff_field import (
    PlayoffField,
    PlayoffRound,
    PlayoffTeam,
    constructed_playoff_field,
)


def make_field(
    afc_teams: list[str],
    nfc_teams: list[str],
    afc_seeds: list[int] | None = None,
    nfc_seeds: list[int] | None = None,
) -> PlayoffField:
    afc_seed_values = afc_seeds or list(range(1, len(afc_teams) + 1))
    nfc_seed_values = nfc_seeds or list(range(1, len(nfc_teams) + 1))
    return PlayoffField(
        afc=tuple(
            PlayoffTeam(team=team, seed=seed)
            for team, seed in zip(afc_teams, afc_seed_values, strict=True)
        ),
        nfc=tuple(
            PlayoffTeam(team=team, seed=seed)
            for team, seed in zip(nfc_teams, nfc_seed_values, strict=True)
        ),
    )


def test_constructed_field_is_valid_14_team_field() -> None:
    field = constructed_playoff_field()
    assert len(field.afc) == 7
    assert len(field.nfc) == 7
    assert sorted(team.seed for team in field.afc) == list(range(1, 8))
    assert sorted(team.seed for team in field.nfc) == list(range(1, 8))
    afc_codes = {team.team for team in field.afc}
    nfc_codes = {team.team for team in field.nfc}
    assert len(afc_codes) == 7
    assert len(nfc_codes) == 7
    assert afc_codes.isdisjoint(nfc_codes)
    assert len(field.draft_pool) == 14


def test_constructed_field_is_not_a_specific_real_field() -> None:
    field = constructed_playoff_field()
    assert {team.team for team in field.afc} == {f"AFC{seed}" for seed in range(1, 8)}
    assert {team.team for team in field.nfc} == {f"NFC{seed}" for seed in range(1, 8)}


def test_contract_is_frozen() -> None:
    field = constructed_playoff_field()
    with pytest.raises(ValidationError):
        field.__setattr__("afc", ())


def test_duplicate_team_within_conference_rejected() -> None:
    with pytest.raises(ValueError):
        make_field(
            ["DUP", "DUP", "C", "D", "E", "F", "G"],
            ["N1", "N2", "N3", "N4", "N5", "N6", "N7"],
        )


def test_duplicate_team_across_conferences_rejected() -> None:
    with pytest.raises(ValueError):
        make_field(
            ["X", "A2", "A3", "A4", "A5", "A6", "A7"],
            ["X", "N2", "N3", "N4", "N5", "N6", "N7"],
        )


def test_wrong_conference_counts_rejected() -> None:
    with pytest.raises(ValueError):
        make_field(
            ["A1", "A2", "A3", "A4", "A5", "A6"],
            ["N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8"],
        )
    with pytest.raises(ValueError):
        make_field(
            ["A1", "A2", "A3", "A4", "A5", "A6", "A7"],
            ["N1", "N2", "N3", "N4", "N5", "N6"],
        )


@pytest.mark.parametrize(
    ("seeds", "teams"),
    [
        ([1, 2, 3, 4, 5, 6, 6], ["A1", "A2", "A3", "A4", "A5", "A6", "A7"]),
        ([1, 2, 3, 4, 5, 6, 8], ["A1", "A2", "A3", "A4", "A5", "A6", "A7"]),
        ([1, 2, 3, 4, 5, 7, 7], ["A1", "A2", "A3", "A4", "A5", "A6", "A7"]),
    ],
)
def test_missing_or_duplicate_seeds_rejected(seeds: list[int], teams: list[str]) -> None:
    with pytest.raises(ValueError):
        make_field(
            teams,
            ["N1", "N2", "N3", "N4", "N5", "N6", "N7"],
            afc_seeds=seeds,
        )


def test_seed_zero_or_negative_rejected() -> None:
    with pytest.raises(ValueError):
        make_field(
            ["A1", "A2", "A3", "A4", "A5", "A6", "A7"],
            ["N1", "N2", "N3", "N4", "N5", "N6", "N7"],
            afc_seeds=[0, 1, 2, 3, 4, 5, 6],
        )


def test_blank_team_code_rejected() -> None:
    with pytest.raises(ValueError):
        make_field(
            ["", "A2", "A3", "A4", "A5", "A6", "A7"],
            ["N1", "N2", "N3", "N4", "N5", "N6", "N7"],
        )


def test_bye_teams_are_seed_one_in_each_conference() -> None:
    field = make_field(
        ["B", "C", "D", "E", "F", "G", "H"],
        ["M", "N", "O", "P", "Q", "R", "S"],
        afc_seeds=[2, 3, 4, 5, 6, 7, 1],
        nfc_seeds=[7, 6, 5, 4, 3, 2, 1],
    )
    assert field.bye_teams == ("H", "S")


def test_draft_pool_contains_every_field_team_and_excludes_no_team() -> None:
    field = constructed_playoff_field()
    expected = {team.team for team in field.afc} | {team.team for team in field.nfc}
    assert field.draft_pool == frozenset(expected)
    for team in expected:
        assert field.in_draft_pool(team)
    assert not field.in_draft_pool(None)
    assert not field.in_draft_pool("")
    assert not field.in_draft_pool("FA")
    assert not field.in_draft_pool("AFC99")


@pytest.mark.parametrize("round_name", ["wild_card", "divisional", "conference", "big_game"])
def test_all_four_rounds_without_eliminated_teams(round_name: PlayoffRound) -> None:
    field = constructed_playoff_field()
    eligible = field.round_teams(round_name)
    if round_name == "wild_card":
        expected = field.draft_pool - set(field.bye_teams)
        assert len(expected) == 12
    else:
        expected = field.draft_pool
    assert eligible == expected
    for team in eligible:
        assert field.team_eligible(team, round_name)
    for bye_team in field.bye_teams:
        assert field.team_eligible(bye_team, round_name) is (round_name != "wild_card")


def test_unknown_team_is_not_eligible_in_any_round() -> None:
    field = constructed_playoff_field()
    for round_name in ("wild_card", "divisional", "conference", "big_game"):
        assert not field.team_eligible(None, round_name)
        assert not field.team_eligible("FA", round_name)


def test_wild_card_excludes_byes_and_eliminated_teams() -> None:
    field = make_field(
        ["A1", "A2", "A3", "A4", "A5", "A6", "A7"],
        ["N1", "N2", "N3", "N4", "N5", "N6", "N7"],
    )
    eliminated = {"A2", "N7", "N1"}
    eligible = field.round_teams("wild_card", eliminated)
    assert eligible == frozenset({"A3", "A4", "A5", "A6", "A7", "N2", "N3", "N4", "N5", "N6"})
    assert "A1" not in eligible
    assert "N1" not in eligible
    assert eliminated.isdisjoint(eligible)


@pytest.mark.parametrize("round_name", ["divisional", "conference", "big_game"])
def test_later_rounds_exclude_only_supplied_eliminated_teams(round_name: PlayoffRound) -> None:
    field = constructed_playoff_field()
    eliminated = {"AFC2", "NFC1", "NFC7"}
    eligible = field.round_teams(round_name, eliminated)
    assert eligible == field.draft_pool - eliminated
    assert field.bye_teams[0] in eligible
    assert field.bye_teams[1] not in eligible


def test_eliminated_team_can_include_bye_team_in_divisional_round() -> None:
    field = constructed_playoff_field()
    eliminated = {field.bye_teams[0]}
    eligible = field.round_teams("divisional", eliminated)
    assert field.bye_teams[0] not in eligible
    assert field.bye_teams[1] in eligible


def test_unknown_eliminated_team_rejected() -> None:
    field = constructed_playoff_field()
    with pytest.raises(ValueError):
        field.round_teams("wild_card", {"UNKNOWN"})


def test_unknown_round_rejected() -> None:
    field = constructed_playoff_field()
    with pytest.raises(ValueError):
        field.round_teams(cast(PlayoffRound, "pro_bowl"), set())
