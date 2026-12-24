# Playoff field

## Contract

`domain/playoff_field.py` defines a frozen `PlayoffField` for a constructed 14-team NFL playoff field. Sleeper's playoff leagues allow drafting only players from the 14 NFL playoff teams, and the number one seed in each conference receives a Wild Card bye (https://support.sleeper.com/en/articles/19072912-introduction-to-playoff-leagues, fetched 2026-12-23).

`PlayoffField` stores explicit `afc` and `nfc` tuples of `PlayoffTeam(team, seed)`. Validation enforces:

- exactly seven teams in each conference and 14 unique team codes overall;
- seeds 1 through 7 exactly once per conference;
- non-empty team codes.

The contract does not infer the real 2026 field or live API conference labels. Consumers construct the field from supplied data. `constructed_playoff_field()` returns a generic fixture with placeholder codes `AFC1` through `AFC7` and `NFC1` through `NFC7`; it is not a claim about any real playoff field.

## Draft pool and byes

- `draft_pool` is the 14-team frozenset of field members.
- `in_draft_pool(team)` returns true only for a team in the field. A player with no team (`team is None`) is ineligible.
- `bye_teams` returns the AFC and NFC seed-one teams in that order.

## Round eligibility

`round_teams(round, eliminated=())` returns the teams eligible for a constructed round. `eliminated` is the set of teams the caller supplies as already eliminated; the contract validates that every supplied team belongs to the field.

| Round | Excluded teams |
| --- | --- |
| `wild_card` | Both seed-one bye teams and all supplied eliminated teams |
| `divisional` | Supplied eliminated teams only |
| `conference` | Supplied eliminated teams only |
| `big_game` | Supplied eliminated teams only |

A bye team remains eligible in later rounds unless the caller supplies it as eliminated. `team_eligible(team, round, eliminated=())` applies the same rules and returns false for `None` or any code outside the field.

NFL advancement results are supplied by the caller, not predicted by this contract. The module does not simulate games, choose winners, or update brackets. Any workflow using it must pass forward the actual playoff results and eliminated teams from an external source.

## Field-result replay

`domain/field_results.py` replays explicit offline playoff results over a
`PlayoffField` and returns every round's eligible teams, winners, and losers,
plus the big-game winner as champion. It does not infer reseeding, home
advantage, Sleeper keys, or advance brackets: results are supplied per round.

### Models

- `PlayoffGame` holds `away`, `home`, and `winner`, all club codes.
- `PlayoffRoundResult` keys a round by `PlayoffRound` and holds its games.
- `FieldResultReplay` holds a `PlayoffField` and exactly four `PlayoffRoundResult`
  entries in canonical `wild_card`, `divisional`, `conference`, `big_game`
  order. Duplicate, missing, or reordered rounds are rejected at construction.
- `FieldResultReplayResult` carries the ordered `RoundOutcome` list and the
  `champion`. Each `RoundOutcome` exposes `eligible` (a frozenset), `winners`,
  and `losers` (tuples in game order).

All models are frozen and forbid extra fields, so a stray `actual_points` or any
undocumented key fails at parse time.

### Rules

`replay_field_results(replay)` validates each round against the field and the
cumulative eliminated set:

- eligible teams come from `field.round_teams(round, eliminated)`, so wild-card
  byes and every prior-round loser are excluded;
- each game must have two distinct eligible teams and a winner equal to the away
  or home code;
- a team may not play twice in a round;
- each round must contain exactly `len(eligible) // 2` games;
- every eligible team must appear in exactly one game, so `used == eligible`;
- in `wild_card`, `divisional`, and `conference`, each game must pair two teams
  from the same conference;
- in `big_game`, the single game must pair one AFC team and one NFC team;
- losers are added to the eliminated state before the next round.

Any violation — a duplicate team, a winner outside the game, a wrong game count,
an unknown or otherwise ineligible team, a bye playing wild card, an early-round
game crossing conferences, or a same-conference big game — raises `ValueError`.
The replay never reads actual points and never fetches data.

## CLI

`ffkb field-replay --input <json> --out <md>` parses a frozen `FieldResultReplay`
JSON contract, runs `replay_field_results`, and writes deterministic Markdown
listing the input SHA-256, the champion, and every round's eligible teams,
winners, and losers. The command dispatches before policy or provider wiring,
creates missing `--out` parent directories, prints the report to stdout, and
contains no wall-clock timestamps. Malformed JSON, schema violations, invalid
schedules or conference pairings, a missing input file, and an unwritable
output path print a clear error to stderr and exit 2 without a traceback.
`tests/fixtures/field_results/constructed.json` is a hand-constructed legal
14-team field with same-conference early rounds and a cross-conference final.

## Official NFL results adapter

`ingest/nfl_results.py` accepts CSV text and a season. `parse_nfl_schedule` requires the documented schedule
columns, ignores extra columns, keeps target-season postseason games, and maps `WC`, `DIV`, `CON`, and `SB`
to the four replay rounds. For 2021 and later it enforces NFL weeks 19 through 22. Blank scores and tied
scores remain unresolved. It never invents a winner.

`build_nfl_field` joins the exact `team_abbr` values to `team_conf`, then selects target-season standings rows
with integer seeds 1 through 7. The `playoff` value is optional metadata because it records elimination
rounds and can be blank for the champion. It does not normalize aliases or infer a conference. `PlayoffField`
enforces 14 unique teams and complete seeds in each conference.

`build_nfl_field_replay` validates each scheduled pairing against current round eligibility. It returns a
frozen `NflFieldReplayBuild` containing the field, complete round prefix, pending game IDs and reasons, and a
full replay result only after all four rounds complete. Missing rows and unresolved games stop processing
before later rounds. Unknown or ineligible teams and invalid conference pairings fail the input.

The offline command is `ffkb nfl-field-replay --schedule <csv> --teams <csv> --standings <csv> --season
<int> --out <md>`. Its report includes all three input hashes, the seeded field, complete rounds, and either
the champion or pending reasons. It uses no timestamps or provider calls and exits 0 for valid pending data.
The real 2025 fixture and retrieval provenance are in `tests/fixtures/nfl_results/`.

## Ingestion limits

No provider adapter or snapshot currently emits conference labels, playoff seeds, or elimination history for the 14 NFL playoff teams. Ingestion must supply all three explicitly before a field can be built. Club code normalization remains in `domain/identity.py`; this contract accepts the explicit codes it is given and does not guess aliases or conference membership.
