from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from tests.e2e.helpers import ROOT, import_snapshot

SNAPSHOTS = [
    ("week7", "test-w7"),
    ("stale", "test-stale"),
    ("missing-source", "test-missing"),
    ("unknown-status", "test-unknown"),
    ("started-game", "test-started"),
    ("bye-injury", "test-bye-injury"),
    ("synthetic", "test-synthetic"),
]


def _seed_root(root: Path) -> Path:
    shutil.copytree(ROOT / "config", root / "config")
    shutil.copytree(ROOT / "models", root / "models")
    policy = root / "config" / "policy.toml"
    text = policy.read_text()
    text = re.sub(r'^league_id = ".*"$', 'league_id = "1000000000000000001"', text, flags=re.M)
    text = re.sub(r"^user_roster_id = .*$", "user_roster_id = 1", text, flags=re.M)
    policy.write_text(text)
    return root


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    return _seed_root(tmp_path)


@pytest.fixture(scope="session")
def e2e_workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = _seed_root(tmp_path_factory.mktemp("e2e-workspace"))
    for fixture_name, snapshot_id in SNAPSHOTS:
        import_snapshot(root, fixture_name, snapshot_id)
    return root
