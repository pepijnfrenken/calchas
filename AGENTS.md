# ffkb agent contract

## Boundaries

- `src/ffkb/domain/`: Pydantic contracts, scoring, lineup legality, player identity.
- `src/ffkb/ingest/`: HTTP client, provider adapters, snapshot store, freshness policy.
- `src/ffkb/model/`: consensus projections, calibration, distributions, simulation.
- `src/ffkb/decide/`: objective comparison, lineup, waiver, trade, weekly orchestration.
- `src/ffkb/eval/`: walk-forward backtest, metrics, scorecard gates.
- `src/ffkb/report/`: Pydantic artifact writing and Markdown rendering.
- `src/ffkb/cli.py`: command-line entry point only; no decision logic.

## Single source of truth

- Scoring: `domain/scoring.py:score_stat_line` using `LeagueRules.scoring_settings`.
- Snapshot: `ingest/snapshot.py:SnapshotStore`; commands take explicit `--snapshot-id`.
- Projection mean: `model/projection.py:build_projections`.
- Simulation draws: `model/distribution.py:DistributionModel.sample`.
- Policy comparison: `decide/objective.py:compare_policies`.
- Lineup legality: `domain/lineup.py:legal_lineups`.

No other module may reimplement scoring, simulate independently, or read legacy week directories.

## Required checks

```bash
uv sync --locked
uv run python tools/check_no_comments.py
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest -q
```

No comments and no docstrings are allowed in `src/`, `tests/`, or `tools/`. Explanations live in `docs/`.

## Agent work rules

- Every feature or fix agent run gets its own worktree at `.worktrees/<slice>` on branch `<feat|fix>/<slice>`. Launch workers only through `tools/agents/worktree-run.sh <feat|fix> <slice> <template> <task>`; never reuse a worktree or branch for another run. Workers launched outside a slice worktree are rejected by `tools/agents/worktree-guard.sh`.
- DeepSeek handles model, decision, and core code. Mistral handles provider fixtures, docs, and mechanical tests.
- Reviewers are the other model family from the builder. Model-critical changes also get a DeepSeek review after Mistral review.
- Workers never edit the main worktree, spawn subagents, run the full suite, or write `ledger/`, `runs/`, or `models/`.
- The orchestrator alone merges, commits, runs each phase gate in the main worktree, and removes the merged slice worktree with `tools/agents/worktree-remove.sh <slice>`.
- Mistral templates use `magpie/mistral/codestral-2508` because `magpie models` does not expose `magpie/mistral/mistral-large-4`.
- No scheduled agents exist. Weekly runs are deterministic CLI commands.

## Invariants and regression guardrails

- **Model and copula invariants**: Any calibration or sampling change must verify shipped `models/*.json` artifacts have valid `content_hash`, symmetric PSD `pair_correlations` with unit diagonal (`1.0`) and bounded off-diagonals (`abs(r) < 0.85`), and unit row L2 norms (`Var(gaussian) == 1.0`) in `_deterministic_factor`.
- **Directional and sign semantics**: Tests for spreads, trades, freshness, and ledger settlement must assert directional sign semantics (`spread_home < 0` and `home_implied > away_implied` when the home team is favored; trade `realized_delta == get_points - give_points`; `fetched_at > as_of` is blocked; `HOLD`/`DECLINE` rows are excluded from `RECOMMEND` scorecard totals and `rule_exceptions`).
- **Exhaustive normalization and prefilter diversity**: Team and position normalizers must be tested across all 32 NFL teams and provider aliases (`WSH`/`JAC`/`LA`/`LVR`/`ARZ`/`BLT`) without substring collisions; multi-shape prefilters (`decide/trade.py`) must preserve quota across every trade shape.
- **External boundaries and secrets**: Provider adapters must convert external timezones (such as nflverse Eastern Time) to UTC at the provider boundary and handle `"NA"`/malformed dates safely; `HttpError` must redact query-parameter secrets (`apiKey`, `api_key`, `token`, `key`) before persistence.
- **Repo hygiene**: Never track `*.pyc`, `__pycache__/`, or `.env` files in git; every bug fix adds a regression test asserting the violated invariant.
