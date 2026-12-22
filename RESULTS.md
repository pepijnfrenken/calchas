# Results: the 2026 season

calchas (package `ffkb`) is a typed weekly decision system for one fantasy football league. Every week it freezes one immutable snapshot of players, rosters, projections, injuries, weather, and team stats, samples a calibrated distribution around a consensus projection, and compares lineup, waiver, and trade choices against one shared objective. Each recommendation carries a snapshot ID, a rationale, and an uncertainty interval, and a human approves every action before anything happens in the league.

This file is the record of what the system actually did in the 2026 season. Paths cited below (runs/, data/, scratch/, models/) refer to the local, untracked working copy of the original repository. Those artifacts are not part of this export. Numbers that appear in the shipped repository itself (docs/, models/) are marked accordingly.

## What the artifacts show

The typed pipeline demonstrably ran in one week: week 15, the first playoff round. All other weeks are covered only by exploratory pulls and ad hoc analyses.

- Weeks 1 to 4: early stat pulls only (`data/cache/stats_w1.json` through `stats_w4.json`).
- Week 2 (2026-09-19): one player dump (`week2-2026/gameday-20260919/players_nfl.json`).
- Week 3: player dump and a two-for-one trade script (`week3-2026/`).
- Week 7 (2026-10-23): two full manual pulls, 29 and 79 files, covering matchups weeks 1 to 8, projections weeks 7 to 17, and transactions weeks 1 to 7 (`data/snapshot-2026-10-23-live/`, `data/snapshot-2026-10-23-live2/`).
- Weeks 9 to 11: scratch analyses for waiver, trade, and lineup questions (`scratch/jacobs_coleman/`, `scratch/tradeboard/`, `scratch/wk11full/`, `scratch/waiver_sweep/`). No system runs.
- Week 15 only: three system runs under `runs/2026-w15/`, on four snapshots (`data/raw/`, `data/derived/`).
- Nothing anywhere in the repository is dated after 2026-12-20T13:09Z, the timestamp of the last run. Weeks 16 and 17, the later playoff rounds, and the final standings are not recorded.

League setup: 8 teams, 6 playoff teams, playoffs starting week 15 (`data/cache/league.json`, settings).

The shipped model artifact is the one the week 15 runs used: `models/distribution_v1.json` in this export has content hash `057224c4...`, matching the model_artifact_hash in the week 15 run manifest (`runs/2026-w15/2026-w15-20261217T220712Z/lineup-.../manifest.json`). It was calibrated on seasons 2024, 2025, and 2026 through week 8 and never recalibrated afterwards.

## Week 15 decisions

**2026-12-17, lineup run** (`runs/2026-w15/2026-w15-20261217T220712Z/lineup-.../report.md`, manifest, decisions). Seed 20261216, 10000 simulations. Status READY, one RECOMMEND: set the best lineup, which swaps Quentin Johnston in for Samaje Perine. Expected win-probability delta 0.0372 with 95% CI [0.0311, 0.0432], expected points delta 1.90. Perine carried the 0.75 Questionable availability weight. Waivers: none. Trades: none. Which lineup was actually set in the league is not recorded in these artifacts.

**2026-12-19, round 1 live win probabilities** (`runs/2026-w15/round1-live-20261219T071034Z/report.md`, `win-stats.json`, `manifest.json`). 10000 correlated draws across 52 current starters, winners bracket only. My team: 21.70 banked, 158.26 expected final, 86.42% win probability against an opponent at 4.30 banked, 135.72 expected final, 13.58%. Ten to ninety percentile bands were 140.54 to 175.98 for my team and 116.26 to 155.14 for the opponent. Constructed sensitivities: my win probability 83.50% if an opposing questionable back plays, 95.48% if he sits. The audit recorded 103 provider comparisons with zero mismatches, four legal lineups, banked totals matching the league server, no missing projections, and an independent rerun reproducing every baseline figure. One validation issue was noted without blocking: two rostered players had already started games. The result of this game is not recorded anywhere in the repository.

**2026-12-20, start, sit, and waiver run** (`runs/2026-w15/start-sit-waiver-20261220T130908Z/report.md`, `decisions.json`). Banked points 57.84, baseline expected final 162.40 (`decisions.json`: 162.3958). One recommended move: add Tyler Allgeier, drop Samaje Perine, start Allgeier over Cam Skattebo. Expected final 163.48, gain +1.08 (`decisions.json`: delta 1.0796). Repo projections Allgeier 12.73 against Skattebo 11.65; the second source agreed in direction (11.87 against 10.88). The report itself flagged the weakness: two played games per player with different absent weeks, and a missing stat row for Skattebo in week 13 that could cut either way. No waiver claim was recommended; the move was framed as an immediate free-agent add, with the instruction to skip and rerun for week 16 if the platform routed it to claims. Holds: keep the kicker and the streaming defense, where the season gate rejected the swap despite the weekly board favoring it by +1.92; the best tight-end add was worth only +0.52. Availability checks cost 10 credits (`decisions.json`: availability_cost_total 10). What happened after is not recorded: the last transactions pull in that run ends at the run timestamp and shows no add, so whether the Allgeier move was made cannot be determined from the artifacts.

## Backtest and gate evidence

`docs/verification.md` (shipped) defines gates G1 through G6: freshness blocking, determinism, distribution calibration, decision quality, single source of truth, and runtime. They are enforced as test assertions in `tests/`, not as recorded season evidence.

The only backtest numbers on disk predate the typed pipeline and live in scratch: `data/cache/backtest/run_final.txt`, 311 games (2024: 131, 2025: 160, 2026: 20). The simulation scored Brier 0.2081 and accuracy 67.8%, against 0.2078 and 69.5% for a leave-week-out logistic baseline, 0.2500 for a coin flip, and 0.3183 for a pick-the-higher-mean baseline. Read honestly: the simulation clearly beat naive baselines and was roughly at parity with a well-specified regression.

What does not exist anywhere on disk: a `reports/` backtest output, a `ledger/decisions.jsonl`, a settlement file, or a scorecard. The ledger, settle, and scorecard half of the documented weekly loop (`docs/weekly-loop.md`, shipped) never produced a recorded artifact, so no settled regret, realized delta, or calibration scorecard exists for any week of the season.

## Trades and roster moves

Four completed trades involving my roster are recorded, all between weeks 2 and 7, before the typed weekly runs existed (`data/snapshot-2026-10-23-live2/transactions_w*.json`):

- 2026-09-16: received Chris Olave and Sam LaPorta, gave Malik Nabers and Tucker Kraft.
- 2026-09-23: received J.K. Dobbins and Matthew Golden, gave Blake Corum and Marvin Harrison Jr.
- 2026-10-12: received Makai Lemon and Juwan Johnson, gave David Montgomery.
- 2026-10-20: received George Pickens, Zach Charbonnet, and Ollie Gordon II, gave Justin Jefferson.

Scratch analyses then explored further trades, including a Charbonnet-for-Denzel Boston swap valued at +7.6 rest-of-season points for my lineup (`scratch/trade_boston/analysis3.txt`) and a three-team variant (`scratch/threeway/`). No trade involving my roster is recorded after 2026-10-20. Whether offers were sent or withdrawn is not recorded.

In the recorded transaction window of the week 15 run (2026-11-25 to 2026-12-20, `runs/2026-w15/start-sit-waiver-20261220T130908Z/transactions.json`), my roster's activity was churn: kicker swaps on 2026-11-25, 11-26, and 12-16, Allgeier added 2026-12-02 and dropped 2026-12-09, Perine added 2026-12-04, Johnston added 2026-12-16. The system's week 15 recommendation was to re-acquire Allgeier, a player dropped eleven days earlier.

## What failed

Recorded at the week 15 ingests (`runs/2026-w15/2026-w15-20261217T220712Z/lineup-.../report.md` freshness section; `runs/2026-w15/start-sit-waiver-20261220T130908Z/ingest.log`):

- Action Network returned 404 and ESPN returned 403, and the Odds API key was never configured, so one bookmaker source remained out of four.
- ESPN injuries returned 403 at the 2026-12-20 ingest.
- Three projection sources were ineligible for this league's scoring signature, so only two eligible projection sources fed week 15.

Nothing else on disk records a failed or withdrawn system action, because no other week produced system artifacts.

## Limitations

- One season, one 8-team league, one recorded week of system runs. Nothing here is a sample.
- The headline week 15 numbers are projections of moves, not realized outcomes. No artifact records whether any week 15 recommendation was executed, and no artifact records what any recommended move was actually worth.
- The model was calibrated through week 8 and used unchanged through week 15.
- The week 15 start/sit case rested on two played games per player with a known missing data row, as the report itself stated.
- Backtest evidence is a scratch run from before the pipeline existed, at rough parity with a logistic baseline, and the shipped backtest gates have no recorded output.
- Provider coverage collapsed in week 15 to two projection sources and one bookmaker.
- Human approvals happened outside the repository, and the ledger that was designed to record approvals, settlements, and regret was never populated.
