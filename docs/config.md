# Configuration

## Policy file

`config/policy.toml` is the only per-user input the package needs: your Sleeper
`league_id` and `user_roster_id`, simulation defaults, freshness windows, and
model priors.

Loading lives in `src/ffkb/config.py:load_policy`. The path is `$FFKB_POLICY`
if set, otherwise `config/policy.toml` relative to the working directory.
Pydantic enforces the schema: unknown keys are rejected (`extra="forbid"`),
values are type-checked. Callers that need a policy without an explicit path use
the same default (`src/ffkb/cli.py`, `src/ffkb/ingest/snapshot.py`,
`src/ffkb/decide/weekly.py`, `src/ffkb/ledger.py`, `src/ffkb/eval/backtest.py`).

The tracked `config/policy.toml` ships with one synthetic league profile
(`league_id = "1000000000000000001"`, `user_roster_id = 1`). It loads and
passes pydantic validation but fails at the Sleeper fetch with a
league-not-found provider error, which is the intended rejection point.
`config/policy.example.toml` is the annotated template; copy it over
`config/policy.toml` and fill in your values.

## Playoff format

The league payload parser (`src/ffkb/ingest/snapshot.py:normalize_league`) reads one explicit top
level `playoff_format` string key, one of `standard`, `chopped`, or `points`, and rejects an unknown
value. When the key is absent, the format defaults to `standard`, which keeps every current fixture
behaviour unchanged. The concrete Sleeper playoff payload keys and their numeric values are not
inferred; set this key explicitly if you run a Chopped or Points playoff league. `docs/model.md`
documents the format contract and the unresolved playoff rules.

Where to find yours:

- `league_id`: the 19-digit number in your league page URL,
  `https://sleeper.com/leagues/<league_id>/...`.
- `user_roster_id`: your roster number in that league, from
  `https://sleeper.com/leagues/<league_id>/team/<user_roster_id>` or the
  league's roster page.

## API keys

`FANTASYPROS_API_KEY`, `ALEXANDRIA_API_KEY`, and `ODDS_API_KEY` are read from
the environment by the provider adapters (`src/ffkb/ingest/providers/`).
`.env.example` lists the names only; copy it to `.env.local` for local runs.
`data/`, `runs/`, `reports/`, `scratch/`, and `.env*` are git-ignored
(except `.env.example`).