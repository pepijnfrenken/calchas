from __future__ import annotations

from collections.abc import Mapping

from ffkb.domain.models import LeagueRules


def score_stat_line(stats: Mapping[str, float], rules: LeagueRules) -> float:
    total = 0.0
    for key, weight in rules.scoring_settings.items():
        value = stats.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total += float(value) * float(weight)
    return round(total, 6)
