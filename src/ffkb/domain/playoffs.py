from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

PlayoffFormat = Literal["standard", "chopped", "points"]

PLAYOFF_FORMATS = frozenset(PlayoffFormat.__args__)

CHOP_COUNTS: dict[int, tuple[int, int, int, int]] = {
    12: (4, 4, 2, 1),
    11: (4, 3, 2, 1),
    10: (4, 2, 2, 1),
    9: (3, 2, 2, 1),
    8: (3, 1, 2, 1),
    7: (2, 1, 2, 1),
    6: (1, 1, 2, 1),
    5: (1, 1, 1, 1),
}

CHOPPED_ROSTER = ("SF", "RB", "WR", "FLEX", "FLEX", "FLEX", "BN")
POINTS_ROSTER_CORE = ("SF", "RB", "WR", "FLEX", "FLEX")
CHOPPED_FAAB_BUDGET = 1000


def chopped_faab_budget() -> int:
    return CHOPPED_FAAB_BUDGET


def chop_counts(num_teams: int) -> tuple[int, int, int, int]:
    counts = CHOP_COUNTS.get(num_teams)
    if counts is None:
        raise ValueError(f"unsupported chopped league size: {num_teams}")
    return counts


CHOPPED_SIZES = range(5, 13)
POINTS_SIZES = range(4, 13)


def default_roster_positions(fmt: PlayoffFormat, num_teams: int) -> list[str]:
    if fmt == "chopped":
        if num_teams not in CHOPPED_SIZES:
            raise ValueError(f"unsupported chopped league size: {num_teams}")
        return list(CHOPPED_ROSTER)
    if fmt == "points":
        if num_teams not in POINTS_SIZES:
            raise ValueError(f"unsupported points league size: {num_teams}")
        bench = 4 if num_teams <= 8 else 2
        return [*POINTS_ROSTER_CORE, *(["BN"] * bench)]
    raise ValueError(f"standard format uses the league roster_positions: {fmt}")


def transactions_disabled(fmt: PlayoffFormat) -> bool:
    return fmt == "points"


class PlayoffContract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    format: PlayoffFormat = "standard"
    num_teams: int | None = None

    def chop(self) -> tuple[int, int, int, int] | None:
        if self.format != "chopped" or self.num_teams is None:
            return None
        return chop_counts(self.num_teams)

    def default_roster(self) -> list[str] | None:
        if self.format == "standard" or self.num_teams is None:
            return None
        return default_roster_positions(self.format, self.num_teams)

    @property
    def default_faab_budget(self) -> int | None:
        if self.format != "chopped" or self.num_teams not in CHOPPED_SIZES:
            return None
        return CHOPPED_FAAB_BUDGET
