from __future__ import annotations

from ffkb.model.playoff_replay import ChoppedReplayResult, PointsReplayResult


def _list(items: tuple[str, ...]) -> str:
    return ", ".join(items)


def _chopped_markdown(result: ChoppedReplayResult, sha256: str) -> str:
    lines: list[str] = ["# Chopped playoff replay", ""]
    lines.append("- format: chopped")
    lines.append(f"- input_sha256: {sha256}")
    lines.append(f"- champion: {result.league.champion}")
    lines.append("")
    lines.append("## Rounds")
    lines.append("")
    for round_ in result.rounds:
        lines.append(f"### Round {round_.number}")
        lines.append(f"- survivors: {_list(round_.survivors)}")
        lines.append(f"- eliminated: {_list(round_.eliminated)}")
        lines.append(f"- waiver_additions: {_list(round_.waiver_additions)}")
        lines.append("")
    return "\n".join(lines)


def _points_markdown(result: PointsReplayResult, sha256: str) -> str:
    lines: list[str] = ["# Playoff Points replay", ""]
    lines.append("- format: points")
    lines.append(f"- input_sha256: {sha256}")
    lines.append("")
    lines.append("## Leaderboard")
    lines.append("")
    lines.append("| Rank | Team | Cumulative points |")
    lines.append("| --- | --- | --- |")
    for rank, row in enumerate(result.leaderboard, start=1):
        lines.append(f"| {rank} | {row.team} | {row.cumulative_points:g} |")
    lines.append("")
    lines.append("## Leaders")
    lines.append("")
    for leader in result.leaders:
        lines.append(f"- {leader}")
    lines.append("")
    return "\n".join(lines)


def render_replay(
    result: ChoppedReplayResult | PointsReplayResult,
    sha256: str,
) -> str:
    if isinstance(result, ChoppedReplayResult):
        return _chopped_markdown(result, sha256)
    return _points_markdown(result, sha256)
