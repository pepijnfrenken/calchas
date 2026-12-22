# Data contracts

## Snapshot inputs

A snapshot directory holds raw files and a `meta.json` with per-source `fetched_at`, `source_week`, and optional `url`:

- `state.json`, `league.json`, `players.json`, `rosters.json`, `matchups.json`
- `schedule.json` (`games` and `bye_teams`), `injuries.json`, optional `news.json`
- `projections_<provider>.json` for each projection source
- optional `bookmakers_<source>.json` files for Action Network, ESPN, The Odds API, and Bovada odds; each file carries `{status, lines, reason}` and lines normalize to `BookmakerLine` records
- optional `team_stats.json` with nflverse weekly team stats; successful payloads carry `{season, week, stamp, rows}` and rows normalize to `TeamStatsRow`, while error payloads carry `{status: "error", reason, rows: []}` and are recorded on the source without blocking the snapshot
- optional `weather.json` with Open-Meteo hourly forecasts per outdoor game; successful payloads carry `{season, week, source, forecasts, failed}` and forecasts normalize to `WeatherForecast`, while error payloads carry `{status: "error", reason, forecasts: []}` and are recorded on the source without blocking the snapshot
- optional nflverse schedule spread/total reference line recorded as `nflverse_consensus`
- optional `actuals.json` with stat lines or points

`SnapshotStore.import_dir` copies raw files to `data/raw/<snapshot_id>/` and writes normalized data to `data/derived/<snapshot_id>.json`.

## Derived snapshot

`Snapshot` contains a `SnapshotManifest`, normalized `Player`, `Roster`, `Matchup`, `ScheduleGame`, `ProviderProjection`, `TeamStatsRow`, `WeatherForecast`, and injury records, kickoff times, bye teams, projection rows, actual points/stat lines, team-defense context, weather forecasts, and the configured `user_roster_id`. Manifests are frozen and record each source's URL hash, fetch time, status, SHA-256, and source week.

## Projection eligibility

Projection records carry either a full stat line (scored with `score_stat_line`) or points with a `scoring_note`. A points-only record is eligible only when its `scoring_note` matches the exact league scoring signature; otherwise the source record is marked `ineligible_scoring` and excluded. A player with no eligible projection has `projection_status = "none"` and is unavailable to decisions.

## Decisions

Every `Recommendation` contains `decision_id`, `kind`, `status`, `action`, `player_ids`, `partner_player_ids`, `expected_delta`, `ci95`, `rationale`, `snapshot_id`, `run_id`, and `evidence`. Evidence carries projection means, availability probabilities, rival deltas, and any required policy input such as FAAB `bid_amount = POLICY_INPUT_REQUIRED`.

## Ledger artifacts

`ledger/decisions.jsonl` is append-only and idempotent by `decision_id`. `ledger/outcomes.jsonl` receives one `outcome` event per settled decision and never rewrites prior rows. Every row includes `rule_id = <kind>:<model_hash>:<policy_hash>`.
