from __future__ import annotations

from collections import Counter
from itertools import permutations
from typing import cast

import numpy as np
import pytest

from ffkb.domain.lineup import (
    Lineup,
    can_form_legal_lineup,
    legal_lineups,
    legal_slots,
    optimal_indices_for_simulations,
    optimal_lineup,
    projected_lineup_value,
    validate_lineup,
)
from ffkb.domain.models import LeagueRules, Player, PlayerStatus, Position
from tests.unit.domain.test_scoring import load_rules


def make_player(
    player_id: str,
    position: Position,
    name: str | None = None,
    team: str = "XXX",
    status: PlayerStatus = "ACTIVE",
    bye_week: int | None = None,
) -> Player:
    return Player(
        player_id=player_id,
        name=name or player_id,
        team=team,
        position=position,
        status=status,
        bye_week=bye_week,
    )


def roster_for_rules(rules: LeagueRules) -> dict[str, Player]:
    counts = Counter(slot for slot in rules.roster_positions if slot not in {"FLEX", "SUPER_FLEX"})
    counts.pop("BN", None)
    counts.pop("IR", None)
    counts.pop("TAXI", None)
    players: dict[str, Player] = {}
    for position, count in counts.items():
        for i in range(count):
            pid = f"{position}{i}"
            players[pid] = make_player(pid, cast(Position, position), team=f"T{i % 8}")
    flex_slots = [slot for slot in rules.roster_positions if slot in {"FLEX", "SUPER_FLEX"}]
    flex_positions: list[Position] = ["RB", "WR", "TE", "QB"]
    for i, _ in enumerate(flex_slots):
        pos = flex_positions[i % len(flex_positions)]
        pid = f"FX{i}{pos}"
        players[pid] = make_player(pid, pos, team=f"F{i % 8}")
    for i in range(4):
        pid = f"BENCH{i}"
        players[pid] = make_player(pid, "WR", team="B0")
    return players


def test_legal_slots_from_roster_positions() -> None:
    rules = load_rules()
    assert legal_slots("RB", rules) == frozenset({"RB", "FLEX"})
    assert legal_slots("QB", rules) == frozenset({"QB"})
    assert legal_slots("TE", rules) == frozenset({"TE", "FLEX"})
    assert legal_slots("K", rules) == frozenset({"K"})
    assert legal_slots("DEF", rules) == frozenset({"DEF"})
    super_rules = rules.model_copy(update={"roster_positions": ["QB", "SUPER_FLEX", "BN"]})
    assert legal_slots("WR", super_rules) == frozenset({"SUPER_FLEX"})
    assert legal_slots("QB", super_rules) == frozenset({"QB", "SUPER_FLEX"})


def test_legal_lineups_cover_eight_team_roster_shape() -> None:
    rules = load_rules()
    players = roster_for_rules(rules)
    lineups = legal_lineups(list(players), players, rules)
    assert lineups
    slots = [slot for slot in rules.roster_positions if slot not in {"BN", "IR", "TAXI"}]
    for lineup in lineups:
        assert len(lineup.player_ids) == len(slots)
        assert len(set(lineup.player_ids)) == len(lineup.player_ids)
        assert validate_lineup(lineup, players, rules)
    assert all(len(lineup.slot_players) == len(slots) for lineup in lineups)


def test_legal_lineups_reject_missing_required_position() -> None:
    rules = load_rules()
    players = {pid: p for pid, p in roster_for_rules(rules).items() if p.position != "K"}
    assert legal_lineups(list(players), players, rules) == []


def test_validate_rejects_duplicate_ineligible_inactive_and_bye() -> None:
    rules = load_rules()
    players = roster_for_rules(rules)
    slots = [slot for slot in rules.roster_positions if slot not in {"BN", "IR", "TAXI"}]
    base = legal_lineups(list(players), players, rules)[0]
    duplicated = Lineup(slot_players=tuple((slot, base.slot_players[0][1]) for slot in slots))
    assert not validate_lineup(duplicated, players, rules)
    ineligible = Lineup(
        slot_players=(
            ("QB", next(pid for pid, p in players.items() if p.position == "K")),
            *base.slot_players[1:],
        )
    )
    assert not validate_lineup(ineligible, players, rules)
    qb_pid = base.slot_players[0][1]
    inactive_players = dict(players)
    inactive_players[qb_pid] = players[qb_pid].model_copy(update={"status": "OUT"})
    assert not validate_lineup(base, inactive_players, rules)
    assert validate_lineup(base, inactive_players, rules, as_set_audit=True)
    bye_players = dict(players)
    bye_players[qb_pid] = players[qb_pid].model_copy(update={"bye_week": 7})
    assert not validate_lineup(base, bye_players, rules, week=7)
    assert validate_lineup(base, bye_players, rules, week=7, as_set_audit=True)


def test_optimal_lineup_matches_bruteforce_and_matrix_evaluation() -> None:
    rules = load_rules()
    players = roster_for_rules(rules)
    lineups = legal_lineups(list(players), players, rules)
    player_ids = list(players)
    rng = np.random.default_rng(7)
    scores = rng.normal(10.0, 5.0, size=len(player_ids))
    best = optimal_lineup(scores, lineups, player_ids)
    brute = max(
        range(len(lineups)),
        key=lambda i: sum(scores[player_ids.index(pid)] for pid in lineups[i].player_ids),
    )
    assert best == brute
    sims = rng.normal(10.0, 5.0, size=(20, len(player_ids)))
    indices = optimal_indices_for_simulations(sims, lineups, player_ids)
    for row, chosen in enumerate(indices):
        single = optimal_lineup(sims[row], lineups, player_ids)
        assert int(chosen) == single


def test_lineup_incidence_matrix_has_one_per_slot() -> None:
    rules = load_rules()
    players = roster_for_rules(rules)
    lineups = legal_lineups(list(players), players, rules)
    starting_count = len(
        [slot for slot in rules.roster_positions if slot not in {"BN", "IR", "TAXI"}]
    )
    for lineup in lineups:
        assert len(lineup.player_ids) == starting_count
    small = lineups[:2]
    assert small[0].player_ids != small[1].player_ids
    with pytest.raises(ValueError):
        optimal_lineup(np.zeros(3), [])
    with pytest.raises(ValueError):
        optimal_lineup(np.zeros((2, 3)), lineups)
    permutations_count = len(set(permutations([1, 2, 3])))
    assert permutations_count == 6


def test_can_form_legal_lineup_matches_enumeration() -> None:
    rules = load_rules()
    players = {
        "qb": make_player("qb", "QB"),
        "rb1": make_player("rb1", "RB"),
        "rb2": make_player("rb2", "RB"),
        "rb3": make_player("rb3", "RB"),
        "wr1": make_player("wr1", "WR"),
        "k": make_player("k", "K"),
        "def": make_player("def", "DEF"),
    }
    assert can_form_legal_lineup(list(players), players, rules) is False
    players["wr2"] = make_player("wr2", "WR")
    players["wr3"] = make_player("wr3", "WR")
    players["te"] = make_player("te", "TE")
    players["te2"] = make_player("te2", "TE")
    players["te3"] = make_player("te3", "TE")
    players["wr4"] = make_player("wr4", "WR")
    assert can_form_legal_lineup(list(players), players, rules) is True
    assert bool(legal_lineups(list(players), players, rules)) is True
    assert can_form_legal_lineup(list(players)[:-1], players, rules) is False


def test_projected_lineup_value_matches_full_enumeration() -> None:
    rules = load_rules()
    players = roster_for_rules(rules)
    rng = np.random.default_rng(7)
    values = {pid: float(rng.normal(10.0, 5.0)) for pid in players}
    lineups = legal_lineups(list(players), players, rules)
    expected = max(sum(values[pid] for pid in lineup.player_ids) for lineup in lineups)
    assert projected_lineup_value(list(players), players, rules, values) == pytest.approx(expected)
