# Contributing

calchas (package `ffkb`) is a typed weekly decision system for one fantasy football league. It takes one immutable snapshot through consensus projections, a calibrated distribution, policy comparison, and a weekly report covering lineup, waiver, and trade decisions.

## What would be merged

- Provider adapters and snapshot handling that follow the contracts in `docs/data-contracts.md`.
- Model and calibration work that passes the walk-forward gates in `docs/verification.md`.
- Decision surfaces that use the single comparison objective in `decide/objective.py`.
- Tests for every bug fix and every new contract edge case.
- Doc corrections backed by the code or gate output.

What will not be merged.

- Claims of predictive edge that the backtest gates do not measure.
- Live trade execution, automatic waiver submission, or LLM-written ledger rows.
- Hardcoded week paths, league IDs, scoring shortcuts, or acceptance thresholds in source.
- Unrelated refactors, formatting churn, or new dependencies without a reason.

## Reporting a bug

Open an issue with evidence, not a summary of a symptom.

- The exact command and its full output.
- The snapshot ID or fixture path, `--as-of` timestamp, seed, and policy hash when relevant.
- The expected result and the observed result.
- Git commit hash.

Never paste API keys or secrets. Redact `FANTASYPROS_API_KEY`, `ALEXANDRIA_API_KEY`, and `ODDS_API_KEY` values.

## Before a pull request

All required checks must pass locally:

```bash
uv sync --locked
uv run python tools/check_no_comments.py
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest -q
```

No comments and no docstrings in `src/`, `tests/`, or `tools/`. Explanations live in `docs/`.

Regenerate goldens only for intentional decision-contract changes. Name the gate or invariant your change holds.

## Licence

Contributions are accepted under the same MITNC-1.0 licence as the project, inbound = outbound. By opening a pull request you agree your contribution is licensed on those terms. See [LICENSE](./LICENSE).
