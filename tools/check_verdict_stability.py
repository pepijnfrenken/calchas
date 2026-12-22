from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from typing import Any

from ffkb.config import load_policy
from ffkb.decide.weekly import run_weekly
from ffkb.ingest.snapshot import SnapshotStore, parse_datetime


def _decision_map(decisions: list[Any]) -> dict[str, Any]:
    return {decision.decision_id: decision for decision in decisions}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--snapshot-id", default="test-w7")
    parser.add_argument("--sims", type=int, default=10000)
    parser.add_argument("--trade-sims", type=int, default=5000)
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    parser.add_argument("--as-of", default="2026-10-25T17:00:00Z")
    parser.add_argument(
        "--fixture-dir",
        default=str(
            Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "snapshots" / "week7"
        ),
    )
    args = parser.parse_args()
    root = Path(args.root).resolve()
    policy = load_policy(root / "config" / "policy.toml")
    store = SnapshotStore(root, policy)
    try:
        store.load(args.snapshot_id)
    except FileNotFoundError:
        store.import_dir(Path(args.fixture_dir), args.snapshot_id)
    as_of = parse_datetime(args.as_of)
    maps: dict[int, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for seed in args.seeds:
            result = run_weekly(
                args.snapshot_id,
                as_of,
                seed,
                args.sims,
                tmp,
                root=root,
                policy=policy,
                trade_sims=args.trade_sims,
            )
            if result.exit_code != 0:
                print(f"FAIL seed={seed} blocked")
                return 1
            maps[seed] = _decision_map(result.decisions)
    seeds = list(args.seeds)
    common_ids = set.intersection(*(set(maps[seed]) for seed in seeds))
    flips: list[str] = []
    for decision_id in sorted(common_ids):
        signs = set()
        for seed in seeds:
            value = maps[seed][decision_id].expected_delta
            if value > 0:
                signs.add("positive")
            elif value < 0:
                signs.add("negative")
            else:
                signs.add("zero")
        if "positive" in signs and "negative" in signs:
            flips.append(decision_id)
    if flips:
        print(f"FAIL sign_flips={len(flips)} {flips[:5]}")
        return 1
    kinds = sorted({decision.kind for mapping in maps.values() for decision in mapping.values()})
    for kind in kinds:
        top_sets = []
        for seed in seeds:
            actionable = [
                decision
                for decision in maps[seed].values()
                if decision.kind == kind and decision.status == "RECOMMEND"
            ]
            actionable.sort(key=lambda decision: (-decision.expected_delta, decision.decision_id))
            top_sets.append({decision.decision_id for decision in actionable[:5]})
        if any(top_set != top_sets[0] for top_set in top_sets[1:]):
            print(f"FAIL top5_set kind={kind} sets={[sorted(s) for s in top_sets]}")
            return 1
    print(f"PASS seeds={seeds} common_decisions={len(common_ids)} flips=0 top5_sets=identical")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
