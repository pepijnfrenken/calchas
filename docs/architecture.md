# Architecture

`ffkb` turns one immutable snapshot into lineup, waiver, and trade recommendations through one calibrated simulation model.

```mermaid
flowchart LR
  providers["ingest/providers"] --> snapshot["ingest/snapshot"]
  snapshot --> freshness["ingest/freshness"]
  snapshot --> projection["model/projection"]
  projection --> distribution["model/distribution"]
  distribution --> simulate["model/simulate"]
  simulate --> objective["decide/objective"]
  objective --> lineup["decide/lineup"]
  objective --> waiver["decide/waiver"]
  objective --> trade["decide/trade"]
  lineup --> weekly["decide/weekly"]
  waiver --> weekly
  trade --> weekly
  weekly --> report["report"]
  weekly --> ledger["ledger"]
  ledger --> scorecard["eval/scorecard"]
```

Package boundaries:

- `domain/`: frozen Pydantic contracts, scoring, lineup legality, and player identity.
- `ingest/`: HTTP client, provider adapters, snapshot store, and freshness validation.
- `model/`: consensus projections, calibration, empirical distribution sampling, and season simulation.
- `decide/`: the single policy comparison objective and the decision surfaces.
- `eval/`: metrics and walk-forward backtesting.
- `report/`: Pydantic artifact serialization and Markdown rendering.
- `ledger.py`: append-only ledger sync, settlement, and scorecard aggregation.

Single sources of truth:

- Scoring: `ffkb.domain.scoring.score_stat_line` reads only `rules.scoring_settings`.
- Snapshots: `ffkb.ingest.snapshot.SnapshotStore`; decisions take explicit snapshot IDs.
- Model: `models/distribution_v1.json`, promoted only after `ffkb backtest` passes G3/G4 gates.
- Policy comparison: `ffkb.decide.objective.compare_policies` with common random numbers and paired bootstrap intervals.

No module reads legacy `scripts/` or `archive/`; the archive is local and untracked.
