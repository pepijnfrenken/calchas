from __future__ import annotations

from pydantic import BaseModel, ConfigDict, model_validator

from ffkb.domain.playoff_field import PLAYOFF_ROUNDS, PlayoffField, PlayoffRound


class PlayoffGame(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    away: str
    home: str
    winner: str


class PlayoffRoundResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    round: PlayoffRound
    games: tuple[PlayoffGame, ...]


class FieldResultReplay(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    field: PlayoffField
    rounds: tuple[PlayoffRoundResult, ...]

    @model_validator(mode="after")
    def validate_rounds(self) -> FieldResultReplay:
        actual = [entry.round for entry in self.rounds]
        if len(actual) != len(PLAYOFF_ROUNDS):
            raise ValueError(f"expected {len(PLAYOFF_ROUNDS)} rounds, got {len(actual)}")
        if actual != list(PLAYOFF_ROUNDS):
            raise ValueError("rounds must be the four canonical playoff rounds in order, once each")
        return self


class RoundOutcome(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    round: PlayoffRound
    eligible: frozenset[str]
    winners: tuple[str, ...]
    losers: tuple[str, ...]


class FieldResultReplayResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    outcomes: tuple[RoundOutcome, ...]
    champion: str


def replay_field_results(replay: FieldResultReplay) -> FieldResultReplayResult:
    conference = {
        entry.team: conference
        for conference, entries in (("AFC", replay.field.afc), ("NFC", replay.field.nfc))
        for entry in entries
    }
    eliminated: set[str] = set()
    outcomes: list[RoundOutcome] = []
    for round, result in zip(PLAYOFF_ROUNDS, replay.rounds, strict=True):
        eligible = replay.field.round_teams(round, eliminated)
        expected = len(eligible) // 2
        if len(result.games) != expected:
            raise ValueError(f"round {round} needs {expected} games, got {len(result.games)}")
        used: set[str] = set()
        winners: list[str] = []
        losers: list[str] = []
        for game in result.games:
            if game.away == game.home:
                raise ValueError(f"round {round} game has identical away and home: {game.away}")
            if game.away not in eligible or game.home not in eligible:
                raise ValueError(f"round {round} game includes ineligible team")
            away_conf = conference[game.away]
            home_conf = conference[game.home]
            if round == "big_game":
                if away_conf == home_conf:
                    raise ValueError(
                        f"round big_game game must pair one AFC team and one NFC team: "
                        f"{game.away} vs {game.home}"
                    )
            elif away_conf != home_conf:
                raise ValueError(
                    f"round {round} game must pair teams from the same conference: "
                    f"{game.away} vs {game.home}"
                )
            if game.winner not in (game.away, game.home):
                raise ValueError(f"round {round} winner {game.winner} is not in the game")
            if game.away in used or game.home in used:
                raise ValueError(f"round {round} team plays more than once")
            used.add(game.away)
            used.add(game.home)
            winners.append(game.winner)
            losers.append(game.home if game.winner == game.away else game.away)
        if used != eligible:
            raise ValueError(f"round {round} games do not cover every eligible team exactly once")
        eliminated.update(losers)
        outcomes.append(
            RoundOutcome(
                round=round,
                eligible=frozenset(eligible),
                winners=tuple(winners),
                losers=tuple(losers),
            )
        )
    return FieldResultReplayResult(
        outcomes=tuple(outcomes),
        champion=outcomes[-1].winners[0],
    )
