from __future__ import annotations

from ffkb.ingest.nfl_results import NflFieldReplayBuild
from ffkb.ingest.providers.results import NflResultsProvenance


def render_nfl_field_replay(
    build: NflFieldReplayBuild,
    hashes: dict[str, str],
    provenance: NflResultsProvenance | None = None,
) -> str:
    lines = ["# NFL field results", ""]
    for name in ("schedule", "teams", "standings"):
        lines.append(f"- {name}_sha256: {hashes[name]}")
    if provenance is not None:
        lines.append("")
        lines.append("## Provenance")
        lines.append("")
        lines.append(f"- retrieved_at: {provenance.retrieved_at.isoformat()}")
        lines.append(f"- source_last_updated: {provenance.source_last_updated}")
        lines.append(f"- schema_version: {provenance.schema_version}")
        for name, url in sorted(provenance.source_urls.items()):
            lines.append(f"- {name}_source_url: {url}")
        for name, digest in sorted(provenance.content_sha256.items()):
            lines.append(f"- {name}_raw_sha256: {digest}")
    lines.append("")
    lines.append("## Field")
    lines.append("")
    for conference, entries in (("AFC", build.field.afc), ("NFC", build.field.nfc)):
        lines.append(f"### {conference}")
        for entry in sorted(entries, key=lambda item: item.seed):
            lines.append(f"- {entry.seed}: {entry.team}")
        lines.append("")
    lines.append("## Complete rounds")
    lines.append("")
    eliminated: set[str] = set()
    for round_result in build.rounds:
        eligible = build.field.round_teams(round_result.round, eliminated)
        winners = tuple(game.winner for game in round_result.games)
        losers = tuple(
            game.home if game.winner == game.away else game.away for game in round_result.games
        )
        lines.append(f"### {round_result.round}")
        lines.append(f"- eligible: {', '.join(sorted(eligible))}")
        lines.append(f"- winners: {', '.join(winners)}")
        lines.append(f"- losers: {', '.join(losers)}")
        lines.append("")
        eliminated.update(losers)
    if build.replay is not None:
        lines.append(f"- champion: {build.replay.champion}")
    else:
        lines.append("- status: pending")
        pending_ids = ", ".join(build.pending_game_ids) or "(none; missing scheduled rows)"
        lines.append(f"- pending_game_ids: {pending_ids}")
        lines.append("- pending_reasons:")
        lines.extend(f"  - {reason}" for reason in build.pending_reasons)
    return "\n".join(lines) + "\n"
