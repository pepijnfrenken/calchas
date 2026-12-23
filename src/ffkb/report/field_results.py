from __future__ import annotations

from ffkb.domain.field_results import FieldResultReplayResult


def render_field_results(result: FieldResultReplayResult, sha256: str) -> str:
    lines: list[str] = ["# Playoff field results", ""]
    lines.append(f"- input_sha256: {sha256}")
    lines.append(f"- champion: {result.champion}")
    lines.append("")
    lines.append("## Rounds")
    lines.append("")
    for outcome in result.outcomes:
        lines.append(f"### Round {outcome.round}")
        lines.append(f"- eligible: {', '.join(sorted(outcome.eligible))}")
        lines.append(f"- winners: {', '.join(outcome.winners)}")
        lines.append(f"- losers: {', '.join(outcome.losers)}")
        lines.append("")
    return "\n".join(lines)
