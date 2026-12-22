from __future__ import annotations

from datetime import datetime
from typing import Any

from ffkb.domain.models import Recommendation
from ffkb.ingest.freshness import BlockedReason
from ffkb.ingest.snapshot import Snapshot
from ffkb.model.weather import weather_note


def _decision_line(decision: Recommendation) -> str:
    evidence_parts = []
    for key in sorted(decision.evidence):
        value = decision.evidence[key]
        rendered = ",".join(str(item) for item in value) if isinstance(value, list) else str(value)
        evidence_parts.append(f"{key}={rendered}")
    rationale = " | ".join(decision.rationale)
    return (
        f"- {decision.decision_id} [{decision.status}] {decision.action} "
        f"kind={decision.kind} expected_delta={decision.expected_delta:.6f} "
        f"ci95=[{decision.ci95[0]:.6f},{decision.ci95[1]:.6f}] "
        f"players={','.join(decision.player_ids) or '-'} "
        f"partners={','.join(decision.partner_player_ids) or '-'} "
        f"rationale=({rationale}) evidence=({'; '.join(evidence_parts)})"
    )


def render_weekly_report(
    *,
    snapshot: Snapshot,
    as_of: datetime,
    decisions: list[Recommendation],
    manifest: dict[str, Any],
    blocked_reasons: list[BlockedReason],
) -> str:
    lines: list[str] = []
    lines.append(f"# Weekly report {snapshot.season}-w{snapshot.week}")
    lines.append("")
    lines.append("## Snapshot")
    lines.append("")
    lines.append(f"- snapshot_id: {snapshot.manifest.snapshot_id}")
    lines.append(f"- season: {snapshot.season}")
    lines.append(f"- week: {snapshot.week}")
    lines.append(f"- complete: {snapshot.manifest.complete}")
    lines.append(f"- as_of: {as_of.isoformat()}")
    lines.append(f"- run_id: {manifest.get('run_id')}")
    lines.append(f"- model_artifact_hash: {manifest.get('model_artifact_hash')}")
    lines.append(f"- policy_hash: {manifest.get('policy_hash')}")
    lines.append(f"- model_path: {manifest.get('model_path')}")
    lines.append(f"- seed: {manifest.get('seed')} sims: {manifest.get('sims')}")
    lines.append("")
    lines.append("Freshness sources:")
    lines.append("")
    for key in sorted(snapshot.manifest.source_files):
        record = snapshot.manifest.source_files[key]
        reason = f" reason={record.reason}" if record.reason else ""
        lines.append(
            f"- {key}: status={record.status} fetched_at={record.fetched_at.isoformat()} "
            f"source_week={record.source_week}{reason}"
        )
    lines.append("")
    lines.append("## Status")
    lines.append("")
    if blocked_reasons:
        lines.append("BLOCKED")
        for reason in blocked_reasons:
            lines.append(f"- {reason.code}: {reason.message}")
    else:
        lines.append("READY")
        lines.append(f"- decision_count: {len(decisions)}")
        for status in ("RECOMMEND", "HOLD", "BLOCKED"):
            count = sum(1 for decision in decisions if decision.status == status)
            lines.append(f"- status_{status}: {count}")
    lines.append("")
    for section, kind in (
        ("Lineup", "lineup"),
        ("Waivers", "waiver"),
        ("Trades", "trade"),
    ):
        lines.append(f"## {section}")
        lines.append("")
        subset = [decision for decision in decisions if decision.kind == kind]
        if not subset:
            lines.append("- none")
        else:
            for decision in subset:
                lines.append(_decision_line(decision))
        lines.append("")
        if kind == "lineup":
            lines.append("## Start/Sit")
            lines.append("")
            lineup_decision = next(
                (decision for decision in decisions if decision.kind == "lineup"),
                None,
            )
            entries = (
                lineup_decision.evidence.get("matchup_start_sit")
                if lineup_decision is not None
                else None
            )
            if isinstance(entries, list) and entries:
                for entry in entries:
                    _, name, position, team, opponent, mean, factor, grade, verdict = str(
                        entry
                    ).split("|")
                    lines.append(
                        f"- {verdict} {name} ({position} {team} vs {opponent}): "
                        f"proj={mean} factor={factor} matchup={grade}"
                    )
            else:
                lines.append("- matchup data unavailable")
            lines.append("")
            lines.append("## Weather")
            lines.append("")
            if not snapshot.weather:
                lines.append("- weather data unavailable")
            else:
                for forecast in sorted(
                    snapshot.weather,
                    key=lambda item: (item.home, item.away, item.game_id or ""),
                ):
                    kickoff = forecast.kickoff_at.isoformat() if forecast.kickoff_at else "-"
                    lines.append(
                        f"- {forecast.home} vs {forecast.away}: {weather_note(forecast)} "
                        f"kickoff={kickoff} indoor={forecast.indoor}"
                    )
            weather_entries = (
                lineup_decision.evidence.get("weather_start_sit")
                if lineup_decision is not None
                else None
            )
            if isinstance(weather_entries, list) and weather_entries:
                for entry in weather_entries:
                    (
                        _pid,
                        name,
                        position,
                        team,
                        opponent,
                        mean,
                        factor,
                        note,
                        verdict,
                    ) = str(entry).split("|")
                    lines.append(
                        f"- {verdict} {name} ({position} {team} vs {opponent}): "
                        f"proj={mean} weather_factor={factor} weather={note}"
                    )
            lines.append("")
    lines.append("## Evidence")
    lines.append("")
    for decision in decisions:
        lines.append(
            f"- {decision.decision_id}: expected_delta={decision.expected_delta:.6f} "
            f"ci95=[{decision.ci95[0]:.6f},{decision.ci95[1]:.6f}]"
        )
    lines.append("")
    return "\n".join(lines)
