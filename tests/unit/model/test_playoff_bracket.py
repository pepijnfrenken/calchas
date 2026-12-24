import numpy as np
import pytest

import ffkb.model.simulate as simulate_module
from ffkb.model.simulate import _playoff_champion, _playoff_matchups


@pytest.mark.parametrize("count", [2, 4, 6, 8])
def test_first_round_has_unique_complete_seed_participation(count: int) -> None:
    matchups, byes = _playoff_matchups(list(range(1, count + 1)), "fixed", True)
    participants = [seed for pair in matchups for seed in pair] + byes
    assert sorted(participants) == list(range(1, count + 1))


def test_six_team_opening_round_has_top_two_byes() -> None:
    matchups, byes = _playoff_matchups(list(range(1, 7)), "fixed", True)
    assert matchups == [(3, 6), (4, 5)]
    assert byes == [1, 2]


def test_fixed_and_reseeded_matchups_for_supported_counts() -> None:
    assert _playoff_matchups([1, 2, 3, 4], "fixed", False)[0] == [(1, 4), (2, 3)]
    assert _playoff_matchups([1, 2, 3, 4], "reseeded", False)[0] == [(1, 4), (2, 3)]
    assert _playoff_matchups([1, 2, 3, 4, 5, 6], "reseeded", False)[0] == [(1, 6), (2, 5), (3, 4)]


@pytest.mark.parametrize("count", [2, 4, 6, 8])
def test_supported_counts_produce_matchups(count: int) -> None:
    matchups, _ = _playoff_matchups(list(range(1, count + 1)), "fixed", False)
    assert matchups


def test_playoff_matchups_reject_unsupported_count_and_mode() -> None:
    with pytest.raises(ValueError, match="unsupported playoff team count"):
        _playoff_matchups(list(range(1, 6)), "fixed", False)
    with pytest.raises(ValueError, match="unsupported bracket mode"):
        _playoff_matchups(list(range(1, 7)), "unknown", False)


def test_six_team_fixed_and_reseeded_advancement_with_top_two_byes() -> None:
    scores = np.array([0.0, 0.0, 10.0, 0.0, 50.0, 60.0])
    seeded = [(team - 1, team) for team in range(1, 7)]
    scores[0] = 80.0
    scores[1] = 70.0
    assert _playoff_champion(seeded, scores, "fixed") == 0
    assert _playoff_champion(seeded, scores, "reseeded") == 0


@pytest.mark.parametrize("count", [2, 4, 6, 8])
def test_playoff_champion_supports_each_bracket_size(count: int) -> None:
    seeded = [(team - 1, team) for team in range(1, count + 1)]
    scores = np.arange(count, dtype=np.float64)
    assert _playoff_champion(seeded, scores, "fixed") == count - 1
    assert _playoff_champion(seeded, scores, "reseeded") == count - 1


def test_fixed_and_reseeded_later_rounds_use_different_pairings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded = [(team - 1, team) for team in range(1, 7)]
    scores = np.array([80.0, 70.0, 10.0, 0.0, 50.0, 60.0])
    original_winner = simulate_module._playoff_winner
    calls: list[tuple[int, int]] = []

    def record_pairing(
        team_a: tuple[int, int],
        team_b: tuple[int, int],
        matchup_scores: np.ndarray,
    ) -> tuple[int, int]:
        calls.append((team_a[1], team_b[1]))
        return original_winner(team_a, team_b, matchup_scores)

    monkeypatch.setattr(simulate_module, "_playoff_winner", record_pairing)
    _playoff_champion(seeded, scores, "fixed")
    fixed_semifinals = calls[2:4]
    calls.clear()
    _playoff_champion(seeded, scores, "reseeded")
    reseeded_semifinals = calls[2:4]
    assert fixed_semifinals == [(1, 5), (2, 6)]
    assert reseeded_semifinals == [(1, 6), (2, 5)]


def test_exact_playoff_tie_advances_higher_seed() -> None:
    seeded = [(0, 1), (1, 2)]
    scores = np.array([42.0, 42.0])
    assert _playoff_champion(seeded, scores, "fixed") == 0
    assert _playoff_champion(seeded, scores, "reseeded") == 0
