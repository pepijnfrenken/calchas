# NFL results tools, production operations

Operational guide for the deterministic NFL field-results tooling: the offline
`ffkb nfl-field-replay` command and its explicit cached live `--fetch` form. It covers how the tools behave and how to run, refresh,
verify, and roll back in operations.

The deterministic NFL field replay is verified separately from the experimental
predictive model. Do not read predictive readiness into these tools, and do not
claim overall predictive production readiness from them. See "Model boundary".

## Scope and dependencies

- `src/ffkb/ingest/nfl_results.py` builds the 14-team field and replays official
  schedule results into rounds.
- `src/ffkb/ingest/providers/results.py` owns the verified network cache
 consumed by the live `--fetch` form. Fetched data is schema, join, and replay
 validated before cache installation. A later report or output failure can
 leave the newly fetched valid cache installed. A fetch or validation failure
 never returns stale cached data.
- `src/ffkb/report/nfl_results.py` renders the deterministic Markdown report.
- `src/ffkb/cli.py` wires the command, resolves paths, and maps errors to exit
  codes.
- Contract and rules: `docs/playoff-field.md`. Cache contract:
  `docs/nfl-results-cache.md`. Fixture provenance:
  `tests/fixtures/nfl_results/provenance.md`.

## Install and run

```bash
uv sync --locked
uv run ffkb nfl-field-replay \
  --schedule <schedule.csv> \
  --teams <teams.csv> \
  --standings <standings.csv> \
  --season <year> \
  --out <report.md>
```

- Runs with no network, no provider calls, and no timestamps. It is
  deterministic: identical inputs produce identical reports and identical input
  hashes.
- `--out`, and any relative input path, resolve against the command root. The
  `--out` parent directory is created when missing. The report is printed to
  stdout and written to `--out`.
- Install from anywhere in the repo with `uv run`. No env keys are required.

## Offline mode (current command)

The offline command reads three local CSVs and their schema, builds the field
from explicit seeds and conference labels, and replays official schedule scores
round by round. It emits:

- an input SHA-256 for each of `schedule`, `teams`, and `standings`;
- the seeded AFC and NFC field, `seed: team`;
- a complete-round prefix with eligible, winners, and losers per decided round;
- either `champion: <team>` after all four rounds, or a `status: pending` block
  with pending game IDs and per-game reasons.

Exit codes:

- `0` for a valid complete report and for a valid pending report. Pending data
  is a successful outcome, not an error.
- `2` for every input, schema, join, schedule, or output error, always with a
  clear message on stderr and never a traceback. Examples: missing or unreadable
  input files, non-UTF-8 input, missing or duplicated columns, an
  `actual_points` column, unknown postseason `game_type`, duplicate `game_id`, a
  non-positive season, a malformed join, an ineligible or unknown team, an
  invalid conference pairing, or an unwritable output path.

Behavior details:

- **Blank scores** stay unresolved. A blank `away_score`/`home_score` yields a
  pending game with reason `<id>: score is pending`.
- **Tied scores** yield no winner and become pending with reason `<id>: tied
  score has no winner`.
- **Complete-round prefix.** Rounds are processed in order
  `wild_card -> divisional -> conference -> big_game`. The first round that is
  missing scheduled rows or has an unresolved game stops processing; the report
  shows only the rounds already decided and lists the pending IDs and reasons.
- **No winner inference.** The tool never invents a winner for an unresolved
  game, never simulates a game, and never updates a bracket.
- **Explicit conference and seed joins.** Field membership comes from the exact
  codes you supply: `team_abbr` in the teams CSV joins to `team_conf`, and
  standings rows with integer seeds 1 through 7 select the field. Conference
  labels are never inferred, and club-code aliases are not normalized.
- **No reseeding, no home advantage, no fantasy-point inference.** Advancement,
  pairing, and the champion come only from the official scores you feed in. The
  inputs must not contain an `actual_points` column; the tool reads no points.
- **Current-code limits.** The tool enforces postseason round weeks 19 through 22
  for seasons 2021 and later. For seasons before 2021 it does not enforce those
  week values.
- **Historical alias limitation.** Team codes are consumed as written. A team
  that used a different abbreviation in a past season must be supplied with the
  code the standings and schedule use for that season; the tool does not map
  historical aliases.

## Live mode (`--fetch`)

The live form is `ffkb nfl-field-replay --fetch --cache-dir <dir>
--max-age-seconds 3600 --season <year> --out <report.md>`. It uses the verified cache in
`src/ffkb/ingest/providers/results.py` and then runs the same replay as the offline command.
Operations notes below describe that cache (`docs/nfl-results-cache.md`).

- On a cache miss or an expired or invalid entry it fetches the NFLverse
  timestamp and all three CSV sources, writes a validated cache entry, and then
  runs the same replay as the offline command.
- On a fresh, valid, in-age cache hit it returns the cached bundle and makes no
  network calls.

## Cache path and layout

Entries live at `cache_dir/nfl_results/<season>/`. A season directory contains:

- `manifest.json` with season, source URLs, retrieval time (aware UTC),
  `source_last_updated`, `schema_version`, and `content_sha256`;
- `schedule.csv`, `teams.csv`, `standings.csv` holding the exact UTF-8 bytes of
  each retrieved CSV.

### Fresh hit, expiry, zero forced refresh

An entry is usable only when all of these hold:

- the manifest season matches the requested season;
- retrieval time is timezone-aware and `0 <= age <= max_age_seconds`;
- `schema_version == 1`;
- every stored CSV still matches its recorded SHA-256.

A `max_age_seconds` of `0` always refreshes. A negative age (timestamp in the
future) is treated as not fresh.

### Schema and hash validation

The manifest is a Pydantic model. A differing `schema_version`, a mismatched
season, or any stored file that no longer matches its hash invalidates the entry
and triggers a refetch. A tampered or malformed manifest is a cache miss, never
a crash.

### CRLF-safe reads

CSV bytes are stored and hashed exactly as retrieved. The cache writes and
returns the exact UTF-8 bytes, so CRLF content round-trips byte-for-byte and is
not treated as stale merely because its line endings differ.

### Single-writer assumption

A refresh stages new files in the same parent directory under a temporary name,
then installs them by directory replacement using a fixed backup path. That
fixed path assumes one writer per season cache. Concurrent writers of the same
season are unsupported.

### No stale fallback after a fetch or validation error

Sourcing and writing order is: fetch the NFLverse timestamp and all three CSVs,
validate the bundle through the adapter and replay, then write the cache. A fetch
failure leaves the previous cache entry untouched. A validation failure also
preserves the previous entry and removes staging leftovers. Neither path returns
stale cached data to the caller.

### Safe manual cache removal

To force a clean refetch, delete the whole season directory:

```bash
rm -rf <cache_dir>/nfl_results/<season>
```

The next run refetches. Removal is safe only when no run is mid-refresh for that
season (single writer). Do not remove files out from under an active run.

## Provenance

The cache distinguishes two hash layers:

- **Mutable raw source hashes** (`content_sha256`): SHA-256 of the exact UTF-8
  bytes retrieved from each source URL at a specific time. These identify the
  bytes you consumed, not future revisions.
- **Reduced fixture/input hashes**: SHA-256 of the reduced, normalized inputs a
  report actually consumed. Fixture files are normalized to LF; the offline
  report prints SHA-256 of the exact input bytes read. The fixture provenance
  table in `tests/fixtures/nfl_results/provenance.md` lists both hashes per
  source.

Provenance also records, per fetch: `retrieved_at` (aware UTC), the NFLverse
`source_last_updated` timestamp, the `source_urls`, and `schema_version`. The
`source_last_updated` value comes from the NFLverse timestamp and is not the
same time as local retrieval.

License distinction, preserved precisely:

- The `nflverse-data` release assets (the schedule `games.csv`, its timestamp,
  and the teams asset) are licensed CC BY 4.0.
- The standings source is the separate `nflverse/nfldata` upstream raw file. No
  independently declared license was identified for that raw file, and the
  release-asset license statement does not apply to it.
- Do not claim all sources share one license.

## Operational guidance

- **Refresh cadence.** Postseason results arrive over the playoff window. Fetch
  per season; in the live form pick an age bound (the default, 3600 s)
  tight enough that a newly decided round is picked up but loose enough to avoid
  refetching on every invocation. The offline form refreshes by regenerating or
  reapplying the three CSV inputs yourself, then rerunning.
- **Revision handling.** Raw release URLs are mutable. A hash identifies the
  bytes at a specific retrieval, not the URL forever. Record retrieval time and
  source timestamp alongside any hash you rely on, and re-verify at each
  retrieval.
- **Don't treat mutable URLs as immutable archives.** The schedule and teams
  release URLs change over time. Treat each fetch as a snapshot: cache it,
  hash it, record when you got it. Do not assume a URL that worked once stays
  byte-identical.
- **Verification with the 2025 SEA fixture.** The shipped fixture is the
  reference closed case. Run

  ```bash
  uv run ffkb nfl-field-replay \
    --schedule tests/fixtures/nfl_results/schedule.csv \
    --teams tests/fixtures/nfl_results/teams.csv \
    --standings tests/fixtures/nfl_results/standings.csv \
    --season 2025 --out /tmp/nfl-field-2025.md
  ```

  Expect exit `0`, `champion: SEA`, and NFC seed 1 `SEA` with a blank `playoff`
  value. The report hashes must match the reduced-fixture hashes in the
  provenance table.
- **Current 2026 pending smoke.** Run the live `2026` fetch during the
  postseason. Games not yet decided must yield a valid pending report
  (exit `0`) with the pending IDs and reasons, not an error. That is the expected
  steady state while results are incomplete. Only a genuinely malformed or
  invalid input exits `2`.
- **Rollback.**
  - Data: `rm -rf <cache_dir>/nfl_results/<season>` forces a clean refetch.
  - Code/data regression: return to a prior local integration commit that
    introduced or fixed the results tooling (for example the verified adapter
    and cache commit `2964d8b`).
- **Log and report handling.** The report goes to `--out` and is mirrored to
  stdout; errors go to stderr. The offline report carries no wall-clock
  timestamps, so it is reproducible. There is no background log; what you need is
  the report file and the stderr on failure. Keep the `--out` file as the
  record, because it embeds the input hashes you verified.

## Model boundary

The NFL results tools are deterministic: same input, same report, and their
correctness is verified by the fixture and unit/e2e tests. That is a separate
claim from the experimental predictive model. The real-data G4 per-week regret
remains 17.500 against a 2.0 bound, and the real dataset is not a mandatory CI
gate (`docs/verification.md`). Deterministic replay correctness does not
establish, and must not be reported as, overall predictive production readiness.