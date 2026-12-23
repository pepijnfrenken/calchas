from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ffkb.domain.lineup import legal_lineups
from ffkb.domain.models import PlayerWeekProjection
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.distribution import DistributionModel, sorted_player_ids
from ffkb.model.projection import build_projections

KNOWLEDGE_SCORING_KEYS = frozenset(
    {
        "rec",
        "rec_yd",
        "rec_td",
        "rec_40p",
        "rec_2pt",
        "rec_td_40p",
        "rec_td_50p",
        "rush_yd",
        "rush_td",
        "rush_40p",
        "rush_td_40p",
        "rush_td_50p",
        "rush_2pt",
        "pass_yd",
        "pass_td",
        "pass_td_40p",
        "pass_td_50p",
        "pass_int",
        "pass_2pt",
        "pass_cmp_40p",
        "fum",
        "fum_lost",
        "fum_rec",
        "fum_rec_td",
        "st_td",
        "st_fum_rec",
        "st_ff",
        "sack",
        "int",
        "ff",
        "def_td",
        "def_st_td",
        "def_st_fum_rec",
        "def_st_ff",
        "safe",
        "blk_kick",
        "xpm",
        "xpmiss",
        "fgm_0_19",
        "fgm_20_29",
        "fgm_30_39",
        "fgm_40_49",
        "fgm_50_59",
        "fgm_60p",
        "fgmiss",
        "pts_allow_0",
        "pts_allow_1_6",
        "pts_allow_7_13",
        "pts_allow_14_20",
        "pts_allow_21_27",
        "pts_allow_28_34",
        "pts_allow_35p",
        "bonus_fd_qb",
        "bonus_fd_rb",
        "bonus_fd_wr",
        "bonus_fd_te",
        "bonus_rec_te",
        "bonus_rec_rb",
    }
)


class UnsupportedLeagueFormat(RuntimeError):
    pass


@dataclass(frozen=True)
class WeekSimulation:
    player_ids: list[str]
    player_draws: np.ndarray
    team_scores: dict[str, np.ndarray]


@dataclass(frozen=True)
class SeasonSimulation:
    player_ids: list[str]
    wins: dict[int, np.ndarray]
    playoffs: dict[int, np.ndarray]
    title: dict[int, np.ndarray]
    week_draws: dict[int, np.ndarray]
    weeks: list[int]


def validate_league_format(snapshot: Snapshot) -> None:
    rules = snapshot.league
    if not rules.roster_positions:
        raise UnsupportedLeagueFormat("roster_positions is empty")
    if rules.playoff_teams < 2 or rules.playoff_teams > max(rules.num_teams, 2):
        raise UnsupportedLeagueFormat(
            f"unknown playoff format: playoff_teams={rules.playoff_teams}"
        )
    unknown = sorted(key for key in rules.scoring_settings if key not in KNOWLEDGE_SCORING_KEYS)
    if unknown:
        raise UnsupportedLeagueFormat(f"nonstandard scoring keys: {','.join(unknown)}")
    if rules.playoff_week_start <= 0:
        raise UnsupportedLeagueFormat("playoff_week_start must be positive")


def _derived_seed(seed: int, week: int) -> int:
    sequence = np.random.SeedSequence([int(seed), int(week)])
    return int(sequence.generate_state(1, dtype=np.uint32)[0])


def _projected_value(
    projection: PlayerWeekProjection | None,
    player_id: str,
) -> float:
    if projection is None or projection.projection_status == "none":
        return 0.0
    return projection.mean * max(projection.availability_probability, 0.0)


def _build_team_lineups(
    snapshot: Snapshot,
    roster_player_ids: dict[int, list[str]],
    player_index: dict[str, int],
    projections: dict[str, PlayerWeekProjection],
) -> dict[int, list[str]]:
    chosen: dict[int, list[str]] = {}
    for roster_id, player_ids in sorted(roster_player_ids.items()):
        eligible_columns = [pid for pid in player_ids if pid in player_index]
        lineups = legal_lineups(eligible_columns, snapshot.players, snapshot.league)
        if not lineups:
            raise ValueError(f"no legal lineup for roster {roster_id}")
        best = max(
            lineups,
            key=lambda lineup: (
                round(
                    sum(_projected_value(projections.get(pid), pid) for pid in lineup.player_ids),
                    12,
                ),
                tuple(sorted(lineup.player_ids)),
            ),
        )
        chosen[roster_id] = [pid for pid in best.player_ids if pid in player_index]
    return chosen


def _matchups_for_week(
    snapshot: Snapshot,
    week: int,
) -> list[tuple[int, int]]:
    matchups = [matchup for matchup in snapshot.matchups if matchup.week == week]
    if not matchups:
        matchups = [matchup for matchup in snapshot.matchups if matchup.week == snapshot.week]
    by_matchup: dict[int, list[int]] = {}
    for matchup in matchups:
        key = matchup.matchup_id if matchup.matchup_id is not None else -matchup.roster_id
        by_matchup.setdefault(key, []).append(matchup.roster_id)
    pairs: list[tuple[int, int]] = []
    for key in sorted(by_matchup):
        roster_ids = sorted(set(by_matchup[key]))
        if len(roster_ids) >= 2:
            pairs.append((roster_ids[0], roster_ids[1]))
    return pairs


def _remaining_weeks(snapshot: Snapshot) -> list[int]:
    weeks = sorted({matchup.week for matchup in snapshot.matchups if matchup.week >= snapshot.week})
    if not weeks:
        return [snapshot.week]
    if weeks[0] != snapshot.week:
        weeks.insert(0, snapshot.week)
    return weeks


def simulate_week(
    snapshot: Snapshot,
    model: DistributionModel,
    lineups_by_team: dict[str, object],
    n: int,
    seed: int,
) -> WeekSimulation:
    projections = build_projections(snapshot, model.artifact)
    player_ids = sorted_player_ids(snapshot)
    draws = model.sample(snapshot, projections, n, seed)
    index = {pid: i for i, pid in enumerate(player_ids)}
    team_scores: dict[str, np.ndarray] = {}
    for team_key, lineup in sorted(lineups_by_team.items()):
        player_ids_in_lineup = getattr(lineup, "player_ids", ())
        columns = [index[pid] for pid in player_ids_in_lineup if pid in index]
        if not columns:
            team_scores[team_key] = np.zeros(n, dtype=np.float64)
        else:
            team_scores[team_key] = draws[:, columns].sum(axis=1)
    return WeekSimulation(
        player_ids=player_ids,
        player_draws=draws,
        team_scores=team_scores,
    )


EXTRA_DRAW_KEY = -1


def _playoff_matchups(
    seeds: list[int],
    mode: str,
    opening_round: bool,
) -> tuple[list[tuple[int, int]], list[int]]:
    count = len(seeds)
    if count not in {2, 4, 6, 8}:
        raise ValueError(f"unsupported playoff team count: {count}")
    if mode not in {"fixed", "reseeded"}:
        raise ValueError(f"unsupported bracket mode: {mode}")
    ordered = sorted(seeds)
    byes: list[int] = []
    if opening_round and count == 6:
        byes = ordered[:2]
        ordered = ordered[2:]
    if mode == "reseeded":
        pairs = [(ordered[index], ordered[-index - 1]) for index in range(len(ordered) // 2)]
    elif opening_round and count == 8:
        pairs = [
            (ordered[0], ordered[7]),
            (ordered[3], ordered[4]),
            (ordered[1], ordered[6]),
            (ordered[2], ordered[5]),
        ]
    elif opening_round and count == 6:
        pairs = [(ordered[0], ordered[3]), (ordered[1], ordered[2])]
    elif len(ordered) == 2:
        pairs = [(ordered[0], ordered[1])]
    else:
        pairs = [(ordered[index], ordered[-index - 1]) for index in range(len(ordered) // 2)]
    return pairs, byes


def _playoff_winner(
    team_a: tuple[int, int],
    team_b: tuple[int, int],
    scores: np.ndarray,
) -> tuple[int, int]:
    if scores[team_a[0]] > scores[team_b[0]]:
        return team_a
    if scores[team_b[0]] > scores[team_a[0]]:
        return team_b
    return team_a if team_a[1] < team_b[1] else team_b


def _playoff_champion(
    seeded: list[tuple[int, int]],
    scores: np.ndarray,
    mode: str,
) -> int:
    count = len(seeded)
    seed_map = {seed: team for team, seed in seeded}
    opening_pairs, _ = _playoff_matchups(list(seed_map), mode, True)
    opening_winners = [
        _playoff_winner((seed_map[left], left), (seed_map[right], right), scores)
        for left, right in opening_pairs
    ]
    if count == 2:
        return opening_winners[0][0]
    if count == 4:
        return _playoff_winner(opening_winners[0], opening_winners[1], scores)[0]
    if count == 6:
        first, second = opening_winners
        if mode == "reseeded":
            semifinalists = sorted([seeded[0], seeded[1], first, second], key=lambda item: item[1])
            semifinal_pairs = [
                (semifinalists[0], semifinalists[3]),
                (semifinalists[1], semifinalists[2]),
            ]
        else:
            semifinal_pairs = [(seeded[0], second), (seeded[1], first)]
        finalists = [_playoff_winner(a, b, scores) for a, b in semifinal_pairs]
        return _playoff_winner(finalists[0], finalists[1], scores)[0]
    first, second, third, fourth = opening_winners
    if mode == "reseeded":
        semifinalists = sorted([first, second, third, fourth], key=lambda item: item[1])
        semifinal_pairs = [
            (semifinalists[0], semifinalists[3]),
            (semifinalists[1], semifinalists[2]),
        ]
    else:
        semifinal_pairs = [(first, second), (third, fourth)]
    finalists = [_playoff_winner(a, b, scores) for a, b in semifinal_pairs]
    return _playoff_winner(finalists[0], finalists[1], scores)[0]


def prepare_season_draws(
    snapshot: Snapshot,
    model: DistributionModel,
    n: int,
    seed: int,
) -> dict[int, np.ndarray]:
    projections = build_projections(snapshot, model.artifact)
    weeks = _remaining_weeks(snapshot)
    draws: dict[int, np.ndarray] = {}
    for week in weeks:
        draws[week] = model.sample(snapshot, projections, n, _derived_seed(seed, week))
    draws[EXTRA_DRAW_KEY] = model.sample(
        snapshot, projections, n, _derived_seed(seed, 900 + snapshot.week)
    )
    return draws


def simulate_season(
    snapshot: Snapshot,
    model: DistributionModel,
    roster_overrides: dict[int, list[str]] | None = None,
    strategy: str = "optimal",
    n: int = 10000,
    seed: int = 0,
    draws_by_week: dict[int, np.ndarray] | None = None,
    bracket_mode: str = "constructed_fixed",
) -> SeasonSimulation:
    validate_league_format(snapshot)
    if strategy != "optimal":
        raise UnsupportedLeagueFormat(f"unsupported strategy: {strategy}")
    if bracket_mode not in {"constructed_fixed", "fixed", "reseeded"}:
        raise UnsupportedLeagueFormat(f"unsupported bracket mode: {bracket_mode}")
    projections = build_projections(snapshot, model.artifact)
    player_ids = sorted_player_ids(snapshot)
    player_index = {pid: i for i, pid in enumerate(player_ids)}
    roster_player_ids = {roster.roster_id: list(roster.player_ids) for roster in snapshot.rosters}
    for roster_id, override in (roster_overrides or {}).items():
        roster_player_ids[roster_id] = list(override)
    chosen_lineups = _build_team_lineups(snapshot, roster_player_ids, player_index, projections)
    teams = sorted(roster_player_ids)
    team_index = {team: i for i, team in enumerate(teams)}
    team_count = len(teams)
    wins = np.zeros((n, team_count), dtype=np.float64)
    points_for = np.zeros((n, team_count), dtype=np.float64)
    for roster in snapshot.rosters:
        if roster.roster_id in team_index:
            col = team_index[roster.roster_id]
            wins[:, col] = float(roster.wins)
            points_for[:, col] = float(roster.points_for)
    weeks = _remaining_weeks(snapshot)
    week_draws: dict[int, np.ndarray] = {}
    for week in weeks:
        if draws_by_week is not None and week in draws_by_week:
            draws = draws_by_week[week]
        else:
            draws = model.sample(snapshot, projections, n, _derived_seed(seed, week))
        week_draws[week] = draws
        team_scores: dict[int, np.ndarray] = {}
        for roster_id, columns in chosen_lineups.items():
            if not columns:
                team_scores[roster_id] = np.zeros(n, dtype=np.float64)
            else:
                column_indices = [player_index[pid] for pid in columns]
                team_scores[roster_id] = draws[:, column_indices].sum(axis=1)
        for roster_a, roster_b in _matchups_for_week(snapshot, week):
            if roster_a not in team_scores or roster_b not in team_scores:
                continue
            score_a = team_scores[roster_a]
            score_b = team_scores[roster_b]
            ties = score_a == score_b
            tie_goes_a = points_for[:, team_index[roster_a]] >= points_for[:, team_index[roster_b]]
            a_wins = (score_a > score_b) | (ties & tie_goes_a)
            col_a = team_index[roster_a]
            col_b = team_index[roster_b]
            wins[:, col_a] += a_wins.astype(np.float64)
            wins[:, col_b] += (~a_wins).astype(np.float64)
            points_for[:, col_a] += score_a
            points_for[:, col_b] += score_b
    playoff_count = min(snapshot.league.playoff_teams, team_count)
    standings_score = wins * 1_000_000.0 + points_for
    order = np.argsort(-standings_score, axis=1)
    top = order[:, :playoff_count]
    playoff_masks = np.zeros((n, team_count), dtype=bool)
    for slot in range(playoff_count):
        playoff_masks[np.arange(n), top[:, slot]] = True
    if draws_by_week is not None and EXTRA_DRAW_KEY in draws_by_week:
        extra_draws = draws_by_week[EXTRA_DRAW_KEY]
    else:
        extra_draws = model.sample(
            snapshot, projections, n, _derived_seed(seed, 900 + snapshot.week)
        )
    extra_matrix = np.zeros((n, team_count), dtype=np.float64)
    for roster_id, columns in chosen_lineups.items():
        if columns:
            column_indices = [player_index[pid] for pid in columns]
            extra_matrix[:, team_index[roster_id]] = extra_draws[:, column_indices].sum(axis=1)
    title_masks = np.zeros((n, team_count), dtype=bool)
    if playoff_count > 0 and n > 0:
        if playoff_count not in {2, 4, 6, 8}:
            raise UnsupportedLeagueFormat(f"unsupported playoff team count: {playoff_count}")
        effective_mode = "fixed" if bracket_mode == "constructed_fixed" else bracket_mode
        champions = np.empty(n, dtype=np.int64)
        for sim_index in range(n):
            seeded = [(int(top[sim_index, rank]), rank + 1) for rank in range(playoff_count)]
            winner = _playoff_champion(seeded, extra_matrix[sim_index], effective_mode)
            champions[sim_index] = winner
        for col in team_index.values():
            title_masks[:, col] = champions == col
    wins_out = {team: wins[:, team_index[team]].copy() for team in teams}
    playoffs_out = {team: playoff_masks[:, team_index[team]].copy() for team in teams}
    title_out = {team: title_masks[:, team_index[team]].copy() for team in teams}
    return SeasonSimulation(
        player_ids=player_ids,
        wins=wins_out,
        playoffs=playoffs_out,
        title=title_out,
        week_draws=week_draws,
        weeks=weeks,
    )
