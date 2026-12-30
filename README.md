<p align="center"><img src="assets/banner.svg" alt="calchas banner" width="100%"></p>

# calchas

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](./LICENSE) [![Python](https://img.shields.io/badge/python-%3E%3D3.12-blue.svg)](./pyproject.toml) [![CI](https://img.shields.io/github/actions/workflow/status/pepijnfrenken/calchas/ci.yml?branch=main)](https://github.com/pepijnfrenken/calchas/actions/workflows/ci.yml)

calchas is a typed weekly decision system for one fantasy football league. The package and CLI are called `ffkb`.

Every week it takes one immutable snapshot of players, rosters, projections, injuries, weather, and team stats. It builds consensus projections, samples a calibrated distribution, compares policy choices against a shared objective, and writes one report covering lineup, waiver, and trade decisions. Every decision carries an explicit snapshot ID, rationale, and uncertainty interval.

## What this does not do

- It does not claim predictive edge. Backtest gates check calibration, coverage, and regret against written baselines, not future accuracy.
- It does not place waiver claims, trades, or lineup changes. A human approves every action; the ledger only records what was approved and settled.
- It supports one league, configured through `config/policy.toml`. It is not a multi-league platform.
- It reads no legacy `scripts/` or `archive/` data at runtime.

See `docs/model.md` and `docs/verification.md` for the exact model and gate contracts.

## How it was used

The weekly loop runs ingest and waiver review on Tuesday, an injury refresh on Thursday, lineup and weekly decisions before lock, then settlement and a scorecard after the week. Human approval points sit between each step. See `docs/weekly-loop.md` for the commands.

Results from the real league are recorded in [RESULTS.md](RESULTS.md).

## Quick start

```bash
uv sync --locked
cp .env.example .env.local
```

Fill only the keys you use in `.env.local`: `FANTASYPROS_API_KEY`, `ALEXANDRIA_API_KEY`, `ODDS_API_KEY`.

Copy `config/policy.example.toml` to `config/policy.toml` and set `league_id` and `user_roster_id` for your league. See `docs/config.md`.

## Architecture

```mermaid
flowchart LR
  providers --> ingest --> snapshot
  snapshot --> projection --> distribution --> simulate
  simulate --> decide
  decide --> report
  decide --> ledger --> settle --> scorecard
```

- `domain/` owns scoring, lineup legality, and identity.
- `ingest/` owns HTTP, provider adapters, snapshots, and freshness.
- `model/` owns consensus projections, calibration, distributions, and simulations.
- `decide/` owns one comparison objective and the lineup, waiver, trade, and weekly decisions.
- `eval/` owns walk-forward backtesting and gates.
- `report/` owns artifact serialization and Markdown reports.

## CLI

```bash
uv run ffkb ingest --season 2026 --week 8
uv run ffkb snapshot import --from tests/fixtures/snapshots/week7 --id test-w7
uv run ffkb snapshot validate --id test-w7 --as-of 2026-10-25T17:00:00Z
uv run ffkb weekly --snapshot-id test-w7 --as-of 2026-10-25T17:00:00Z --seed 1 --sims 5000 --out runs/test-w7
uv run ffkb lineup --snapshot-id test-w7 --as-of 2026-10-25T17:00:00Z
uv run ffkb waiver --snapshot-id test-w7 --as-of 2026-10-25T17:00:00Z
uv run ffkb trade scan --snapshot-id test-w7 --as-of 2026-10-25T17:00:00Z
uv run ffkb trade evaluate --snapshot-id test-w7 --as-of 2026-10-25T17:00:00Z --give ID --get ID
uv run ffkb calibrate --seasons 2024 2025 2026 --through-week 8 --out models/distribution_v1.json
uv run ffkb backtest --dataset tests/fixtures/backtest --out reports/backtest.md
uv run ffkb backtest --dataset tests/fixtures/backtest_real --out reports/backtest-real.md
uv run ffkb ledger sync --run-id <run-id>
uv run ffkb settle --season 2026 --week 7 --snapshot-id <next>
uv run ffkb scorecard --season 2026 --ledger ledger/ --out reports/scorecard-2026.md
uv run ffkb playoff-replay --input tests/fixtures/playoff_replay/chopped.json --out reports/playoff-chopped.md
uv run ffkb playoff-replay --input tests/fixtures/playoff_replay/points.json --out reports/playoff-points.md
uv run ffkb field-replay --input tests/fixtures/field_results/constructed.json --out reports/field-results.md
uv run ffkb nfl-field-replay --schedule tests/fixtures/nfl_results/schedule.csv --teams tests/fixtures/nfl_results/teams.csv --standings tests/fixtures/nfl_results/standings.csv --season 2025 --out reports/nfl-field-results.md
uv run ffkb nfl-field-replay --fetch --cache-dir .cache/nfl --max-age-seconds 3600 --season 2026 --out reports/nfl-field-live.md
```

`ffkb playoff-replay` replays a reviewed Chopped or Points contest from an explicit constructed JSON contract
(`src/ffkb/ingest/replay_contract.py`), writes a deterministic Markdown report to `--out`, and exits 2 with a
clear error (no traceback) on malformed JSON, a schema violation, an invalid replay, a Chopped ambiguity, or a
missing input file. It makes no provider calls and reads no actual points. The two fixture inputs under
`tests/fixtures/playoff_replay/` are the smoke examples; see `docs/playoff-replay.md` for the contract.

`ffkb field-replay` replays an explicit 14-team playoff field from a frozen JSON contract
(`src/ffkb/domain/field_results.py`, parsed in `src/ffkb/ingest/field_results.py`), writes a deterministic
Markdown report with the input SHA-256, the champion, and every round's eligible teams, winners, and losers
to `--out`, and exits 2 with a clear error (no traceback) on malformed JSON, a schema violation, an invalid
schedule or conference pairing, a missing input file, or an unwritable output. It dispatches before policy or
provider wiring, makes no provider calls, and reads no actual points. The fixture under
`tests/fixtures/field_results/` is the smoke example; see `docs/playoff-field.md` for the contract.

`ffkb nfl-field-replay` builds a 14-team field from explicit team and standings CSVs, then replays official
schedule results through each completed round. It writes deterministic Markdown with a SHA-256 for each input,
the field, all complete round outcomes, and either the champion or pending game IDs and reasons. Pending games
exit 0; malformed files, schemas, joins, schedules, or output paths exit 2 without a traceback. The command
runs before policy or provider wiring and never reads actual points. See `docs/playoff-field.md` and the
fixture provenance in `tests/fixtures/nfl_results/provenance.md`.

`--fetch` makes network use explicit. It reuses a fresh season cache, refreshes on expiry or hash mismatch,
reports source and retrieval provenance, and exits 2 instead of silently returning stale data after a fetch
error. Offline mode never constructs an HTTP client. See `docs/production.md` for cache layout, exit codes,
mutable-source handling, verification, and rollback. The deterministic NFL tools are separate from the
experimental predictive model; the real-data G4 per-week regret gate remains red.

`tests/fixtures/backtest` is generator-matched synthetic smoke evidence (fake players, per-week fetch timestamps written two days before each kickoff); `tests/fixtures/backtest_real` holds real league snapshots. The backtest evaluation path in `src/ffkb/eval/backtest.py` censors post-kickoff projection records before building consensus projections; the `.json` model artifacts themselves are not censoring code. See `docs/verification.md` for the smoke-evidence contract and `docs/model-provenance.md` for artifact hashes. The synthetic fixture is a required CI gate; the real dataset is not yet one.

## Tests

Fast local loop:

```bash
uv sync --locked
uv run pytest -q -m "not slow"
```

Slow gate suite (G2 stability and G6 10,000-simulation runtime gate):

```bash
uv run pytest -q -m slow
```

Full local suite and CI gate:

```bash
uv run pytest -q
bash tools/verify_all.sh
```

`tools/verify_all.sh` runs the toolchain checks and the full pytest suite and prints `PASS G1-G6` only on success. CI jobs are `quality`, `e2e (3.12)`, `e2e (3.14)`, and `gates`.

Golden decisions (`tests/fixtures/golden/week7_weekly_decisions.json`) are regenerated only for intentional decision-contract changes:

```bash
tmp=$(mktemp -d)
cp -r config models "$tmp"/
uv run ffkb --root "$tmp" snapshot import --from tests/fixtures/snapshots/week7 --id test-w7
uv run ffkb --root "$tmp" weekly --snapshot-id test-w7 --as-of 2026-10-25T17:00:00Z --seed 1 --sims 500 --trade-sims 500 --out runs/golden
cp "$tmp/runs/golden/2026-w7/test-w7/weekly-test-w7-s1/decisions.json" tests/fixtures/golden/week7_weekly_decisions.json
```

See `docs/verification.md` for gate details and CI job commands.

## Archive

The legacy scripts, exploratory reports, and historical week outputs live under the local, untracked `archive/` directory. No runtime code reads from it.

## License

MIT plus the No Capture License (MITNC-1.1), SPDX identifier `LicenseRef-MITNC-1.1`. Source-available, not OSI-approved. See [LICENSE](./LICENSE) and the licence text at https://github.com/the-shop/mitnc.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR.
