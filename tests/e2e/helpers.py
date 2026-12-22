from __future__ import annotations

import contextlib
import io
import json
import shutil
from pathlib import Path
from typing import Any

from ffkb.cli import main

ROOT = Path(__file__).resolve().parents[2]
AS_OF = "2026-10-25T17:00:00Z"


def run_cli(root: Path, *args: str) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            code = main(["--root", str(root), *args])
        except SystemExit as exc:
            code = int(exc.code) if isinstance(exc.code, int) else 1
    return code, stdout.getvalue(), stderr.getvalue()


def import_snapshot(root: Path, fixture_name: str, snapshot_id: str) -> Path:
    fixture = ROOT / "tests" / "fixtures" / "snapshots" / fixture_name
    code, _, stderr = run_cli(
        root,
        "snapshot",
        "import",
        "--from",
        str(fixture),
        "--id",
        snapshot_id,
    )
    assert code == 0, stderr
    return fixture


def artifact_dir(
    out_root: Path,
    season: int,
    week: int,
    snapshot_id: str,
    run_id: str,
) -> Path:
    return out_root / f"{season}-w{week}" / snapshot_id / run_id


def write_actuals_snapshot(source: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(source, dest)
    players = json.loads((source / "players.json").read_text())
    stat_lines: dict[str, dict[str, Any]] = {}
    for player_id, player in players.items():
        position = player.get("position")
        if position == "QB":
            stats = {"pass_yd": 250, "pass_td": 2}
        elif position == "RB":
            stats = {"rush_yd": 60, "rush_td": 1, "rec": 3, "rec_yd": 20}
        elif position == "WR":
            stats = {"rec": 5, "rec_yd": 65, "rec_td": 1}
        elif position == "TE":
            stats = {"rec": 4, "rec_yd": 40, "rec_td": 1}
        elif position == "K":
            stats = {"fgm_30_39": 2, "xpm": 3}
        else:
            stats = {"sack": 3, "int": 1, "pts_allow_14_20": 1}
        stat_lines[player_id] = stats
    (dest / "actuals.json").write_text(json.dumps({"players": stat_lines}, indent=1))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
