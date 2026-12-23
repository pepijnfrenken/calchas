from __future__ import annotations

from collections.abc import Iterable, Mapping
from itertools import combinations

import numpy as np
from pydantic import BaseModel, ConfigDict

from ffkb.domain.models import LeagueRules, Player

FLEX_POSITIONS = frozenset({"RB", "WR", "TE"})
SUPER_FLEX_POSITIONS = frozenset({"QB", "RB", "WR", "TE"})
SUPER_FLEX_SLOTS = frozenset({"SUPER_FLEX", "SF"})
BENCH_SLOTS = frozenset({"BN", "IR", "TAXI"})
STANDARD_SLOTS = frozenset({"QB", "RB", "WR", "TE", "K", "DEF"})


class Lineup(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    slot_players: tuple[tuple[str, str], ...]

    @property
    def player_ids(self) -> tuple[str, ...]:
        return tuple(player_id for _, player_id in self.slot_players)


def slot_accepts(slot: str, position: str) -> bool:
    if slot in BENCH_SLOTS:
        return False
    if slot == "FLEX":
        return position in FLEX_POSITIONS
    if slot in SUPER_FLEX_SLOTS:
        return position in SUPER_FLEX_POSITIONS
    if slot in STANDARD_SLOTS:
        return position == slot
    return False


def legal_slots(position: str, rules: LeagueRules) -> frozenset[str]:
    return frozenset(slot for slot in rules.roster_positions if slot_accepts(slot, position))


def starting_slots(rules: LeagueRules) -> list[str]:
    return [slot for slot in rules.roster_positions if slot not in BENCH_SLOTS]


def _build_candidate(
    slots: list[str],
    assignment: list[str],
    players: Mapping[str, Player],
) -> Lineup | None:
    pairs = tuple((slot, player_id) for slot, player_id in zip(slots, assignment, strict=True))
    seen = set(assignment)
    if len(seen) != len(assignment):
        return None
    for slot, player_id in pairs:
        player = players.get(player_id)
        if player is None or not slot_accepts(slot, player.position):
            return None
    return Lineup(slot_players=pairs)


def can_form_legal_lineup(
    player_ids: Iterable[str],
    players: Mapping[str, Player],
    rules: LeagueRules,
) -> bool:
    slots = starting_slots(rules)
    standard_required: dict[str, int] = {}
    flex_count = 0
    super_flex_count = 0
    for slot in slots:
        if slot in STANDARD_SLOTS:
            standard_required[slot] = standard_required.get(slot, 0) + 1
        elif slot == "FLEX":
            flex_count += 1
        elif slot in SUPER_FLEX_SLOTS:
            super_flex_count += 1
        else:
            return bool(legal_lineups(player_ids, players, rules))
    eligible = [pid for pid in dict.fromkeys(player_ids) if pid in players]
    counts: dict[str, int] = {}
    for pid in eligible:
        position = players[pid].position
        counts[position] = counts.get(position, 0) + 1
    for position, required in standard_required.items():
        if counts.get(position, 0) < required:
            return False
    extras = {
        position: counts.get(position, 0) - standard_required.get(position, 0)
        for position in ("QB", "RB", "WR", "TE", "K", "DEF")
    }
    basic_pool = extras.get("RB", 0) + extras.get("WR", 0) + extras.get("TE", 0)
    super_pool = basic_pool + extras.get("QB", 0)
    if flex_count > basic_pool:
        return False
    return flex_count + super_flex_count <= super_pool


def projected_lineup_value(
    player_ids: Iterable[str],
    players: Mapping[str, Player],
    rules: LeagueRules,
    values: Mapping[str, float],
) -> float:
    slots = starting_slots(rules)
    standard_required: dict[str, int] = {}
    flex_count = 0
    super_flex_count = 0
    for slot in slots:
        if slot in STANDARD_SLOTS:
            standard_required[slot] = standard_required.get(slot, 0) + 1
        elif slot == "FLEX":
            flex_count += 1
        elif slot in SUPER_FLEX_SLOTS:
            super_flex_count += 1
        else:
            lineups = legal_lineups(player_ids, players, rules)
            if not lineups:
                return float("-inf")
            return max(
                sum(float(values.get(pid, 0.0)) for pid in lineup.player_ids) for lineup in lineups
            )
    eligible = [pid for pid in dict.fromkeys(player_ids) if pid in players]
    by_position: dict[str, list[float]] = {position: [] for position in STANDARD_SLOTS}
    for pid in eligible:
        position = players[pid].position
        if position in by_position:
            by_position[position].append(float(values.get(pid, 0.0)))
    total = 0.0
    leftovers: dict[str, list[float]] = {}
    for position, required in standard_required.items():
        pool = sorted(by_position[position], reverse=True)
        if len(pool) < required:
            return float("-inf")
        total += sum(pool[:required])
        leftovers[position] = pool[required:]
    basic = sorted(
        leftovers.get("RB", []) + leftovers.get("WR", []) + leftovers.get("TE", []),
        reverse=True,
    )
    if flex_count > len(basic):
        return float("-inf")
    total += sum(basic[:flex_count])
    remaining_basic = basic[flex_count:]
    super_pool = sorted(
        remaining_basic + leftovers.get("QB", []),
        reverse=True,
    )
    if super_flex_count > len(super_pool):
        return float("-inf")
    total += sum(super_pool[:super_flex_count])
    return float(total)


def legal_lineups(
    player_ids: Iterable[str],
    players: Mapping[str, Player],
    rules: LeagueRules,
) -> list[Lineup]:
    slots = starting_slots(rules)
    eligible_ids = [pid for pid in dict.fromkeys(player_ids) if pid in players]
    slot_labels = list(dict.fromkeys(slots))
    counts: dict[str, int] = {}
    for slot in slots:
        counts[slot] = counts.get(slot, 0) + 1
    eligible_by_slot: dict[str, list[str]] = {
        slot: [pid for pid in eligible_ids if slot_accepts(slot, players[pid].position)]
        for slot in slot_labels
    }
    for slot in slot_labels:
        if len(eligible_by_slot[slot]) < counts[slot]:
            return []
    found: dict[frozenset[str], tuple[str, ...]] = {}

    def assign(
        label_index: int,
        remaining: set[str],
        assigned: dict[str, tuple[str, ...]],
        starter_set: set[str],
    ) -> None:
        if label_index == len(slot_labels):
            key = frozenset(starter_set)
            if key not in found:
                ordered: list[str] = []
                seen: dict[str, int] = {}
                for slot in slots:
                    position = seen.get(slot, 0)
                    ordered.append(assigned[slot][position])
                    seen[slot] = position + 1
                found[key] = tuple(ordered)
            return
        slot = slot_labels[label_index]
        available = [pid for pid in eligible_by_slot[slot] if pid in remaining]
        for combo in combinations(available, counts[slot]):
            new_remaining = remaining.difference(combo)
            assigned[slot] = combo
            assign(label_index + 1, new_remaining, assigned, starter_set.union(combo))

    assign(0, set(eligible_ids), {}, set())
    lineups: list[Lineup] = []
    for key in sorted(found, key=lambda s: sorted(s)):
        ordered = found[key]
        candidate = _build_candidate(slots, list(ordered), players)
        if candidate is not None:
            lineups.append(candidate)
    return lineups


def validate_lineup(
    lineup: Lineup,
    players: Mapping[str, Player],
    rules: LeagueRules,
    week: int | None = None,
    as_set_audit: bool = False,
) -> bool:
    slots = starting_slots(rules)
    if len(lineup.slot_players) != len(slots):
        return False
    player_ids = [pid for _, pid in lineup.slot_players]
    if len(set(player_ids)) != len(player_ids):
        return False
    for (slot, player_id), expected_slot in zip(lineup.slot_players, slots, strict=True):
        if slot != expected_slot:
            return False
        player = players.get(player_id)
        if player is None:
            return False
        if not slot_accepts(slot, player.position):
            return False
        if as_set_audit:
            continue
        if player.status in {"OUT", "IR", "PUP", "SUSPENDED", "DOUBTFUL", "UNKNOWN"}:
            return False
        if week is not None and player.bye_week == week:
            return False
    return True


def incidence_matrix(player_ids: list[str], candidates: list[Lineup]) -> np.ndarray:
    index = {pid: i for i, pid in enumerate(player_ids)}
    matrix = np.zeros((len(candidates), len(player_ids)), dtype=np.float64)
    for row, candidate in enumerate(candidates):
        for pid in candidate.player_ids:
            matrix[row, index[pid]] = 1.0
    return matrix


def optimal_lineup(
    scores: np.ndarray,
    candidates: list[Lineup],
    player_ids: list[str] | None = None,
) -> int:
    if len(candidates) == 0:
        raise ValueError("no legal lineups")
    if scores.ndim != 1:
        raise ValueError("optimal_lineup expects a one-dimensional score vector")
    ordered = player_ids or sorted({pid for c in candidates for pid in c.player_ids})
    index = {pid: i for i, pid in enumerate(ordered)}
    totals = np.array(
        [
            sum(float(scores[index[pid]]) for pid in candidate.player_ids)
            for candidate in candidates
        ],
        dtype=np.float64,
    )
    return int(np.argmax(totals))


def optimal_indices_for_simulations(
    simulation_scores: np.ndarray,
    candidates: list[Lineup],
    player_ids: list[str],
) -> np.ndarray:
    if len(candidates) == 0:
        raise ValueError("no legal lineups")
    matrix = incidence_matrix(player_ids, candidates)
    totals = simulation_scores @ matrix.T
    return np.argmax(totals, axis=1)
