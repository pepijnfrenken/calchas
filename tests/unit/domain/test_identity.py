from __future__ import annotations

from ffkb.domain.identity import PlayerResolver, normalize_name, normalize_team
from ffkb.domain.models import Player, Position, UnresolvedPlayer


def make_player(
    player_id: str,
    name: str,
    team: str | None,
    position: Position = "WR",
) -> Player:
    return Player(
        player_id=player_id,
        name=name,
        team=team,
        position=position,
        status="ACTIVE",
        bye_week=None,
    )


def test_normalized_name_strips_punctuation_and_accents() -> None:
    assert normalize_name("A.J. Brown") == "ajbrown"
    assert normalize_name("AJ Brown") == "ajbrown"
    assert normalize_name("Amon-Ra St. Brown") == "amonrastbrown"


def test_provider_id_resolves_even_after_team_change() -> None:
    player = make_player("1", "A.J. Brown", "PHI")
    resolver = PlayerResolver([player], provider_ids={"fp": {"999": "1"}})
    resolved = resolver.resolve("fp", {"provider_id": "999", "name": "A.J. Brown", "team": "TEN"})
    assert resolved == player


def test_unique_name_team_position_resolves() -> None:
    player = make_player("2", "Bijan Robinson", "ATL", "RB")
    resolver = PlayerResolver([player])
    resolved = resolver.resolve("fp", {"name": "Bijan Robinson", "team": "ATL", "position": "RB"})
    assert resolved == player


def test_duplicate_normalized_names_are_ambiguous() -> None:
    first = make_player("3", "A.J. Brown", "PHI")
    second = make_player("4", "AJ Brown", "PHI")
    resolver = PlayerResolver([first, second])
    resolved = resolver.resolve("fp", {"name": "A.J. Brown", "team": "PHI", "position": "WR"})
    assert isinstance(resolved, UnresolvedPlayer)
    assert set(resolved.candidates) == {"3", "4"}


def test_changed_team_without_provider_id_is_unresolved() -> None:
    player = make_player("5", "Bijan Robinson", "ATL", "RB")
    resolver = PlayerResolver([player])
    resolved = resolver.resolve("fp", {"name": "Bijan Robinson", "team": "CLE", "position": "RB"})
    assert isinstance(resolved, UnresolvedPlayer)
    assert resolved.candidates == []


def test_team_defenses_resolve_by_team_position() -> None:
    seattle = make_player("SEA", "Seattle Seahawks", "SEA", "DEF")
    resolver = PlayerResolver([seattle])
    resolved = resolver.resolve(
        "espn",
        {"name": "Seattle Seahawks", "team": "SEA", "position": "DST"},
    )
    assert resolved == seattle


def test_unmatched_rookie_is_unresolved() -> None:
    resolver = PlayerResolver([make_player("6", "Existing Player", "DAL", "WR")])
    resolved = resolver.resolve("fp", {"name": "New Rookie", "team": "DAL", "position": "WR"})
    assert isinstance(resolved, UnresolvedPlayer)
    assert resolved.candidates == []


def test_normalize_team_maps_provider_aliases() -> None:
    assert normalize_team("wsh") == "WAS"
    assert normalize_team("JAC") == "JAX"
    assert normalize_team("LA") == "LAR"
    player = make_player("7", "Terry McLaurin", "WAS", "WR")
    resolver = PlayerResolver([player])
    resolved = resolver.resolve(
        "fantasypros",
        {"name": "Terry McLaurin", "team": "WSH", "position": "WR"},
    )
    assert resolved == player
