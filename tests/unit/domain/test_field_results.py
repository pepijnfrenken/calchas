from __future__ import annotations

from typing import cast

import pytest
from pydantic import ValidationError

from ffkb.domain.field_results import (
    FieldResultReplay,
    FieldResultReplayResult,
    PlayoffGame,
    PlayoffRoundResult,
    replay_field_results,
)
from ffkb.domain.playoff_field import PlayoffField, PlayoffRound, PlayoffTeam


def make_field() -> PlayoffField:
    afc = tuple(PlayoffTeam(team=f"AFC{seed}", seed=seed) for seed in range(1, 8))
    nfc = tuple(PlayoffTeam(team=f"NFC{seed}", seed=seed) for seed in range(1, 8))
    return PlayoffField(afc=afc, nfc=nfc)


def win(away: str, home: str) -> PlayoffGame:
    return PlayoffGame(away=away, home=home, winner=away)


def build_full_replay() -> FieldResultReplay:
    field = make_field()
    wild_card = PlayoffRoundResult(
        round="wild_card",
        games=(
            win("AFC2", "AFC3"),
            win("AFC4", "AFC5"),
            win("AFC6", "AFC7"),
            win("NFC2", "NFC3"),
            win("NFC4", "NFC5"),
            win("NFC6", "NFC7"),
        ),
    )
    divisional = PlayoffRoundResult(
        round="divisional",
        games=(
            win("AFC1", "AFC2"),
            win("AFC4", "AFC6"),
            win("NFC1", "NFC2"),
            win("NFC4", "NFC6"),
        ),
    )
    conference = PlayoffRoundResult(
        round="conference",
        games=(win("AFC1", "AFC4"), win("NFC1", "NFC4")),
    )
    big_game = PlayoffRoundResult(round="big_game", games=(win("NFC1", "AFC1"),))
    return FieldResultReplay(
        field=field,
        rounds=(wild_card, divisional, conference, big_game),
    )


def with_game(replay: FieldResultReplay, index: int, game: PlayoffGame) -> FieldResultReplay:
    rounds = list(replay.rounds)
    target = rounds[index]
    games = list(target.games)
    games[0] = game
    rounds[index] = PlayoffRoundResult(round=target.round, games=tuple(games))
    return FieldResultReplay(field=replay.field, rounds=tuple(rounds))


def test_cross_conference_wild_card_rejected() -> None:
    bad = with_game(build_full_replay(), 0, win("AFC6", "NFC7"))
    with pytest.raises(ValueError, match="same conference"):
        replay_field_results(bad)


def test_cross_conference_divisional_rejected() -> None:
    bad = with_game(build_full_replay(), 1, win("AFC4", "NFC4"))
    with pytest.raises(ValueError, match="same conference"):
        replay_field_results(bad)


def test_cross_conference_conference_rejected() -> None:
    bad = with_game(build_full_replay(), 2, win("AFC1", "NFC1"))
    with pytest.raises(ValueError, match="same conference"):
        replay_field_results(bad)


def test_same_conference_big_game_rejected() -> None:
    replay = build_full_replay()
    replay = FieldResultReplay(
        field=replay.field,
        rounds=(
            replay.rounds[0],
            replay.rounds[1],
            PlayoffRoundResult(
                round="conference",
                games=(win("NFC1", "AFC1"), win("NFC4", "AFC4")),
            ),
            PlayoffRoundResult(round="big_game", games=(win("NFC1", "NFC4"),)),
        ),
    )
    with pytest.raises(ValueError):
        replay_field_results(replay)


def test_full_14_team_replay_crowns_bye_team_champion() -> None:
    result = replay_field_results(build_full_replay())
    assert result.champion == "NFC1"
    rounds = tuple(outcome.round for outcome in result.outcomes)
    assert rounds == ("wild_card", "divisional", "conference", "big_game")
    assert result.outcomes[0].eligible == {
        "AFC2",
        "AFC3",
        "AFC4",
        "AFC5",
        "AFC6",
        "AFC7",
        "NFC2",
        "NFC3",
        "NFC4",
        "NFC5",
        "NFC6",
        "NFC7",
    }
    assert result.outcomes[0].winners == (
        "AFC2",
        "AFC4",
        "AFC6",
        "NFC2",
        "NFC4",
        "NFC6",
    )
    assert result.outcomes[0].losers == (
        "AFC3",
        "AFC5",
        "AFC7",
        "NFC3",
        "NFC5",
        "NFC7",
    )
    assert result.outcomes[1].eligible == {
        "AFC1",
        "AFC2",
        "AFC4",
        "AFC6",
        "NFC1",
        "NFC2",
        "NFC4",
        "NFC6",
    }
    assert result.outcomes[1].winners == ("AFC1", "AFC4", "NFC1", "NFC4")
    assert result.outcomes[1].losers == ("AFC2", "AFC6", "NFC2", "NFC6")
    assert result.outcomes[2].winners == ("AFC1", "NFC1")
    assert result.outcomes[2].losers == ("AFC4", "NFC4")
    assert result.outcomes[3].winners == ("NFC1",)
    assert result.outcomes[3].losers == ("AFC1",)


def test_early_loser_cannot_return_later() -> None:
    result = replay_field_results(build_full_replay())
    assert "AFC3" not in result.outcomes[1].eligible
    assert "AFC3" not in result.outcomes[2].eligible
    assert "AFC3" not in result.outcomes[3].eligible


def test_bye_cannot_play_wild_card() -> None:
    replay = build_full_replay()
    wc = replay.rounds[0]
    bad = FieldResultReplay(
        field=replay.field,
        rounds=(
            PlayoffRoundResult(
                round="wild_card",
                games=(*wc.games, win("AFC1", "NFC1")),
            ),
            replay.rounds[1],
            replay.rounds[2],
            replay.rounds[3],
        ),
    )
    with pytest.raises(ValueError):
        replay_field_results(bad)


def test_duplicate_team_in_round_rejected() -> None:
    replay = build_full_replay()
    wc = replay.rounds[0]
    games = list(wc.games)
    games[0] = win("AFC5", "AFC2")
    bad = FieldResultReplay(
        field=replay.field,
        rounds=(
            PlayoffRoundResult(round="wild_card", games=tuple(games)),
            replay.rounds[1],
            replay.rounds[2],
            replay.rounds[3],
        ),
    )
    with pytest.raises(ValueError):
        replay_field_results(bad)


def test_winner_not_in_game_rejected() -> None:
    replay = build_full_replay()
    wc = replay.rounds[0]
    bad = FieldResultReplay(
        field=replay.field,
        rounds=(
            PlayoffRoundResult(
                round="wild_card",
                games=(
                    PlayoffGame(away="AFC2", home="AFC3", winner="NFC4"),
                    *wc.games[1:],
                ),
            ),
            replay.rounds[1],
            replay.rounds[2],
            replay.rounds[3],
        ),
    )
    with pytest.raises(ValueError):
        replay_field_results(bad)


def test_wrong_game_count_rejected() -> None:
    replay = build_full_replay()
    wc = replay.rounds[0]
    bad = FieldResultReplay(
        field=replay.field,
        rounds=(
            PlayoffRoundResult(round="wild_card", games=wc.games[:5]),
            replay.rounds[1],
            replay.rounds[2],
            replay.rounds[3],
        ),
    )
    with pytest.raises(ValueError):
        replay_field_results(bad)


def test_ineligible_winner_rejected() -> None:
    replay = build_full_replay()
    wc = replay.rounds[0]
    games = list(wc.games)
    games[0] = PlayoffGame(away="AFC2", home="AFC3", winner="UNKNOWN")
    with pytest.raises(ValueError):
        replay_field_results(
            FieldResultReplay(
                field=replay.field,
                rounds=(
                    PlayoffRoundResult(round="wild_card", games=tuple(games)),
                    replay.rounds[1],
                    replay.rounds[2],
                    replay.rounds[3],
                ),
            )
        )


def test_unknown_team_in_game_rejected() -> None:
    replay = build_full_replay()
    wc = replay.rounds[0]
    bad = FieldResultReplay(
        field=replay.field,
        rounds=(
            PlayoffRoundResult(
                round="wild_card",
                games=(PlayoffGame(away="XX", home="AFC3", winner="AFC3"), *wc.games[1:]),
            ),
            replay.rounds[1],
            replay.rounds[2],
            replay.rounds[3],
        ),
    )
    with pytest.raises(ValueError):
        replay_field_results(bad)


def test_extra_field_on_game_rejected() -> None:
    with pytest.raises(ValidationError):
        PlayoffGame.model_validate(
            {"away": "AFC2", "home": "AFC3", "winner": "AFC2", "actual_points": 18}
        )


def test_duplicate_rounds_rejected() -> None:
    replay = build_full_replay()
    with pytest.raises(ValueError):
        FieldResultReplay(
            field=replay.field,
            rounds=(replay.rounds[0], replay.rounds[0], replay.rounds[2], replay.rounds[3]),
        )


def test_missing_round_rejected() -> None:
    replay = build_full_replay()
    with pytest.raises(ValueError):
        FieldResultReplay(
            field=replay.field,
            rounds=(replay.rounds[0], replay.rounds[1], replay.rounds[2]),
        )


def test_reordered_rounds_rejected() -> None:
    replay = build_full_replay()
    with pytest.raises(ValueError):
        FieldResultReplay(
            field=replay.field,
            rounds=(replay.rounds[1], replay.rounds[0], replay.rounds[2], replay.rounds[3]),
        )


def test_unknown_round_rejected() -> None:
    replay = build_full_replay()
    with pytest.raises(ValidationError):
        PlayoffRoundResult(
            round=cast(PlayoffRound, "pro_bowl"),
            games=replay.rounds[0].games,
        )


def test_duplicate_game_in_round_rejected() -> None:
    replay = build_full_replay()
    wc = replay.rounds[0]
    bad = FieldResultReplay(
        field=replay.field,
        rounds=(
            PlayoffRoundResult(round="wild_card", games=(wc.games[0], wc.games[0], *wc.games[2:])),
            replay.rounds[1],
            replay.rounds[2],
            replay.rounds[3],
        ),
    )
    with pytest.raises(ValueError):
        replay_field_results(bad)


def test_result_is_typed_and_frozen() -> None:
    result = replay_field_results(build_full_replay())
    assert isinstance(result, FieldResultReplayResult)
    with pytest.raises(ValidationError):
        result.__setattr__("champion", "X")
