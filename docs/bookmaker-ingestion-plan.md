# Bookmaker ingestion subtrack

Goal: replace the two-source projection feed (Sleeper + FantasyPros) with a broader market-aware snapshot that includes multi-bookmaker NFL odds, without silently degrading decisions when a bookmaker source is unavailable.

## Scope

Stage 1 (this branch) adds ingestion and evidence only:

- Provider adapters in `src/ffkb/ingest/providers/bookmakers.py`:
  - Action Network scoreboard JSON (multi-book lines with implied team totals; historically complete, now may return 404 and is recorded as a source error).
  - ESPN scoreboard odds (bookmaker name from the odds provider, spreads, totals, moneylines).
  - The Odds API v4 (`ODDS_API_KEY` from environment; spreads, totals, h2h across US books).
  - Bovada public coupon JSON (spreads, totals, moneylines).
  - nflverse schedule consolidated spread/total as the `nflverse_consensus` reference line.
- Snapshot raw evidence: `bookmakers_<source>.json` files with `{status, lines, reason}` wrappers and `meta.json` source entries. Failed bookmaker sources are recorded as `status=error` with a reason and do not block a snapshot, because the model does not consume them yet.
- Derived snapshot contract: `BookmakerLine` records with source, bookmaker, game, week, home/away, spreads, total, implied team totals, moneylines, and freshness timestamp.
- Freshness and decision gates: unchanged in Stage 1; bookmaker sources are optional until Stage 2 proves value in walk-forward backtests.

## Stage 2 (next subtrack, requires model gate)

1. Add a bookmaker consensus feature table keyed by game and week (median spread/total, book dispersion, stale-book exclusion, implied team totals).
2. Add freshness policy limits per bookmaker source and a decision gate for missing consensus lines.
3. Add the consensus to projection means only through a walk-forward backtest diff and calibration table, per `model-change` rules. No model or threshold changes without old/new coverage, CRPS, Brier, ECE, and decision-regret metrics.
4. Promote a new model artifact only after `ffkb backtest` passes every gate.

## Environment

- `ODDS_API_KEY` (The Odds API) is read from the environment; no key is stored in source.
- Action Network, ESPN, and Bovada endpoints require no key.

## Verification

```bash
uv run pytest tests/unit/ingest/test_bookmakers.py tests/integration/test_snapshot_freshness.py -q
uv run ruff check src tests
uv run ty check
uv run python tools/check_no_comments.py
```

For a live snapshot check, run `ffkb ingest --season <season> --week <week>` with credentials in the environment and inspect `bookmaker_lines` and each `bookmakers_*` source status in the derived snapshot.
