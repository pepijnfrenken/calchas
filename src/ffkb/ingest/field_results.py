from __future__ import annotations

import json

from ffkb.domain.field_results import FieldResultReplay


def parse_field_replay(payload: str) -> FieldResultReplay:
    data = json.loads(payload)
    return FieldResultReplay.model_validate(data)
