# Playoff replay

`ffkb.model.playoff_replay` orchestrates the reviewed domain components
(`ffkb.domain.chopped` and `ffkb.domain.points`) into deterministic, replayable
playoff contests: a Chopped survival bracket and a Playoff Points cumulative
leaderboard. It owns no scoring, no lineup selection, and no round eligibility
decisions of its own; each of those is delegated to the domain single sources of
truth.

## Chopped replay

`replay_chopped(league, players, rules, rounds)` takes an initial
`ChoppedLeague`, the player registry, `LeagueRules`, and exactly four
`PlayoffRoundInput` objects. It never reads actual points, never infers NFL
advancement or byes, and never transacts. Round eligibility and per-round
projections are supplied explicitly.

Each survivor team is evaluated per round, at the moment a round is played,
through the public single-round evaluator `evaluate_playoff_round`. Only the
teams currently in `league.survivors` are evaluated for that round, so a team
eliminated in an early round is never scored in a later one, even if its roster
could no longer form a legal lineup. The bracket never precomputes all rounds
for all teams up front.

Advancement reuses `ChoppedLeague.advance_round`. For each round it needs one
score per surviving team. The round score for a team is that team's
`PlayoffRoundResult.raw_expected_points` for the matching round index: the
unrounded availability-adjusted expected optimum for that round, which the
domain also reports as `expected_points` rounded to six decimals for reporting
only. Ranking runs on the full raw precision, never the rounded reporting
value, so a sub-micro rounding is the only epsilon that separates otherwise
identical round scores; pick round projections with distinct round scores to
keep advancement unambiguous.

The bracket advances round by round from the league's current state until a
champion is crowned. Each `ChoppedRound` is returned in order, and the result
carries the final `ChoppedLeague` with its champion and accumulated waiver
state. Ambiguous boundaries (a chop-boundary tie without an explicit order)
propagate the domain's `ChoppedAmbiguityError`; the replay invents no tie rule.

Waiver players accumulate across eliminated teams exactly as the domain
specifies: each eliminated team's players appended once, in elimination order
and then roster order, under the invariant that ownership never duplicates. FAAB
is contract data only. The replay never applies waivers, FAAB pickups, or budget
spend; `replay_chopped` returns the bracket state so a caller can decide any
transactions, or decline them.

## Playoff Points replay

`replay_points(rosters, players, rules, rounds)` takes an explicit mapping of
fantasy team ID to fixed roster, the player registry, `LeagueRules`, and exactly
four `PlayoffRoundInput` objects. Roster ownership must partition the player
space: a player owned by more than one team is rejected with `ValueError` before
any scoring. Each fixed roster is evaluated once through
`evaluate_playoff_points`.

The result returns every team's `PlayoffPointsEvaluation` and a
`leaderboard`, a deterministic descending ordering of teams by cumulative points.
Cumulative ties order by team ID ascending so the ordering is total and
repeatable. The `leaders` tuple holds every team tied at the top cumulative
total, so a dead heat at the top is reported as a full tied group, never an
arbitrary single champion.

No actual points, no draft optimization, and no transactions apply. A roster is
frozen across the four rounds; `replay_points` returns the fixed roster mapping
unchanged.

## Determinism

Both replays derive every score from explicit per-round projections and explicit
eligibility sets. Given the same inputs the bracket, the per-round survivor and
elimination sequence, and the leaderboard are fully reproducible. Ties that
can change a Chopped elimination or a champion require an explicit total order
per the domain contract; the replay surfaces the domain's ambiguity error
instead of guessing.

## Boundaries

- No actual points are accepted or read.
- No NFL bracket or bye inference; eligibility and projections are explicit per round.
- No waiver claims, FAAB spend, trades, or roster mutation.
- Four rounds are required; `evaluate_playoff_points` validates round indices,
  strictly increasing weeks, projection key/week consistency, and roster
  deduplication inside each roster. Cross-roster deduplication is validated by
  `replay_points` at its own boundary.
- Reuse only: this module imports and calls the domain functions; it does not
  reimplement scoring, simulation, or lineup legality.
- Single-round evaluation: `replay_chopped` calls `evaluate_playoff_round` per
  surviving team per played round and ranks on `raw_expected_points`, so
  eliminated teams are never evaluated in later rounds.

## Command-line replay

`ffkb playoff-replay --input <json> --out <md>` loads an explicit constructed
JSON contract (never a Sleeper payload), replays it through
`ffkb.model.playoff_replay`, and writes a deterministic Markdown report to
`--out` (resolved relative to `--root`). It prints the report to stdout and
exits 0 on success. It makes no provider calls, needs no credentials, reads no
actual points, and requires no `config/policy.toml`:

```bash
uv run ffkb playoff-replay --input tests/fixtures/playoff_replay/chopped.json --out reports/playoff-chopped.md
uv run ffkb playoff-replay --input tests/fixtures/playoff_replay/points.json --out reports/playoff-points.md
```

### Contract

`src/ffkb/ingest/replay_contract.py` defines `ReplayInput`, a frozen Pydantic
model with `extra="forbid"`:

- `format`: `"chopped"` or `"points"`.
- `players`: mapping of player ID to the `Player` record (player_id, name, team,
  position, status, bye_week).
- `rules`: a `LeagueRules` record (season, league_id, num_teams,
  roster_positions, scoring_settings, playoff_teams, playoff_week_start,
  trade_deadline, waiver_type, playoff_format).
- `rosters`: mapping of team ID to a list of player IDs. For `chopped` this is
  the initial league rosters passed to `init_chopped_league`; for `points` it
  is the fixed frozen rosters passed to `replay_points`.
- `rounds`: exactly four `PlayoffRoundInput` objects, each with `round_index`
  `0..3`, strictly increasing `week`, an explicit `eligible_player_ids` list,
  and a `projections` map of player ID to `PlayerWeekProjection`.

The number of rosters must equal `rules.num_teams`. Every nested model forbids
extra fields, so a stray `actual_points` or any undocumented key is rejected at
parse time.

### Errors

Malformed JSON, a schema violation, an invalid replay (e.g. duplicate player
ownership, missing legal lineup, wrong round count), a Chopped ambiguity, a
missing input file, or an unwritable output file prints one clear error to
stderr and exits 2, without a traceback.

### Determinism

The report contains no wall-clock timestamps. It renders the input SHA-256, the
format, and the replay result: for `chopped`, every round's survivors,
eliminations, and waiver additions plus the champion; for `points`, the
deterministic cumulative leaderboard and every tied leader at the top. Built
from the same input bytes, the output and its SHA-256 line are byte-identical
across runs.