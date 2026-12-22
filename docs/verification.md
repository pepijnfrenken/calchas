# Verification gates

All gate assertions live in the pytest suite under `tests/e2e/`. `tools/verify_all.sh` is a thin wrapper around the toolchain checks and the full pytest run; it exits on the first failure and prints `PASS G1-G6` only when every command exits 0.

## Local loops

Fast local loop:

```bash
uv run pytest -q -m "not slow"
```

Slow gate suite (G2 stability with 10,000 seeds and G6 10,000-simulation runtime gate):

```bash
uv run pytest -q -m slow
```

Full local test run:

```bash
uv run pytest -q
```

Full local/CI gate:

```bash
bash tools/verify_all.sh
```

Tests use `tmp_path` workspaces and never call live providers or require secrets. Live ingestion is proven with `ReplayHttpClient` and recorded fixture payloads in `tests/e2e/test_live_ingest.py`.

## Toolchain

The Astral toolchain is the only supported toolchain:

```bash
uv sync --locked
uv run python tools/check_no_comments.py
uv run ruff check .
uv run ruff format --check .
uv run ty check
```

`ty check` is the working type-checker command with the locked `ty` release.

## G1 freshness and integrity

`tests/e2e/test_gates.py` runs a fresh weekly fixture, asserts the artifact contract, and checks the four blocked fixtures. Blocked fixtures must exit 2, write `BLOCKED.md`, create no `report.md` or `decisions.json`, and explain the blocking reason (`stale_week`, `stale_projections`, `source=`, `insufficient_projection_sources`, `unknown_player_status`, `started_game`). A bye/injury fixture must complete successfully.

## G2 determinism and stability

Same-seed weekly runs must produce byte-identical `decisions.json`. The stability checker runs seeds `[1, 2, 3]` with 10,000 simulations and 5,000 trade simulations and must print `PASS seeds=[1, 2, 3]`:

```bash
uv run python tools/check_verdict_stability.py --root <workspace> --snapshot-id test-w7 --sims 10000 --trade-sims 5000
```

## G3 distribution calibration

```bash
uv run ffkb backtest --dataset tests/fixtures/backtest --out reports/backtest.md
```

The report must show `PASS` for coverage, CRPS, Brier, and interval ECE gates. Player 80% interval coverage must be in `[0.75, 0.85]` with no position below `0.65`; pooled CRPS must beat normal-plus-floor; game Brier must be no worse than leave-week-out logistic margin by more than `0.005`; interval ECE must be `<= 0.05`.

## G4 decision quality

`ffkb backtest` must show `PASS` for policy regret vs the written-rule baseline, policy regret vs the raw Sleeper baseline, and the per-week regret bound. In weekly artifacts every `RECOMMEND` row must have `ci95_low > 0`, every `OFFER` must have non-negative rival mean, and every `ADD` must have non-negative playoff-probability mean.

## G5 single source of truth

For a fixed snapshot and seed, the `lineup`, `waiver`, and `trade-scan` artifacts must share the same snapshot, model artifact hash, and policy hash, and identical projection means for every shared player. The source tree must contain no hardcoded week paths, absolute `/home` or `/tmp` data paths, `pts_ppr` scoring shortcuts, `RHO = 0.25`, or acceptance thresholds. This is enforced directly in pytest and needs no manual commands.

## G6 toolchain and runtime

The toolchain commands above must pass, and a `sims=10000`, `trade-sims=10000` weekly run must complete under 120 seconds and write a valid `manifest.json`, `decisions.json`, and `report.md`:

```bash
uv run ffkb weekly --snapshot-id test-w7 --as-of 2026-10-25T17:00:00Z --seed 1 --sims 10000 --trade-sims 10000 --out runs/verify/g6
```

## CI jobs and required checks

- `quality`: Python 3.12; `check_no_comments.py`, `ruff check`, `ruff format --check`, `ty check`.
- `e2e (3.12)` and `e2e (3.14)`: `uv run pytest -q -m "not slow"`.
- `gates`: Python 3.12; `bash tools/verify_all.sh`; uploads `reports/` and `runs/verify/` on failure.

## Golden decisions

`tests/e2e/test_weekly_workflows.py::test_golden_weekly_decisions` compares week-7 weekly decisions against `tests/fixtures/golden/week7_weekly_decisions.json`. Regenerate only for intentional decision-contract changes:

```bash
tmp=$(mktemp -d)
cp -r config models "$tmp"/
uv run ffkb --root "$tmp" snapshot import --from tests/fixtures/snapshots/week7 --id test-w7
uv run ffkb --root "$tmp" weekly --snapshot-id test-w7 --as-of 2026-10-25T17:00:00Z --seed 1 --sims 500 --trade-sims 500 --out runs/golden
cp "$tmp/runs/golden/2026-w7/test-w7/weekly-test-w7-s1/decisions.json" tests/fixtures/golden/week7_weekly_decisions.json
```
