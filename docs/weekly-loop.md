# Weekly loop

All commands are deterministic CLI commands run from the repository root. Agents may propose changes and run decisions, but the human must approve lineup, waiver, and trade actions before anything is acted on in the league. No LLM writes ledger rows; only `ffkb ledger sync` and `ffkb settle` append to `ledger/`.

## Tuesday: ingest and waiver board

```bash
uv run ffkb ingest --season 2026 --week 7
uv run ffkb snapshot validate --id <snapshot-id> --as-of <iso>
uv run ffkb waiver --snapshot-id <snapshot-id> --seed 20261216 --out runs
```

Human approval point: review waiver recommendations, the legal add/drop pairs, and any `POLICY_INPUT_REQUIRED` FAAB bid note before submitting claims.

## Thursday: injury refresh

```bash
uv run ffkb ingest --season 2026 --week 7
uv run ffkb snapshot validate --id <snapshot-id> --as-of <iso>
```

Human approval point: confirm starter availability and `QUESTIONABLE` probabilities on the refreshed snapshot.

## Pre-lock: lineup and weekly run

```bash
uv run ffkb weekly --snapshot-id <snapshot-id> --as-of <iso> --seed 20261216 --out runs
uv run ffkb ledger sync --run-id weekly-<snapshot-id>-s20261216
```

Human approval point: approve or reject the lineup change, waiver moves, and any `OFFER` trade. `HOLD` rows are recorded for review, not acted on.

## Post-week: settle and scorecard

```bash
uv run ffkb ingest --season 2026 --week 8
uv run ffkb settle --season 2026 --week 7 --snapshot-id <week-8-snapshot-id>
uv run ffkb scorecard --season 2026 --ledger ledger/ --out reports/scorecard-2026.md
```

Human approval point: review settled regret, realized deltas, rule exceptions, and projection calibration before changing the model or policy.
