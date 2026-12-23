# Model

## Consensus projection

`build_projections` resolves provider rows to Sleeper player IDs via `PlayerResolver`, scores full stat lines with `score_stat_line`, and combines eligible sources with weights:

`w_s = (1 - lambda) * raw_w_s / sum(raw_w) + lambda / K`, where `raw_w_s = 1 / (mae[source, position] + 1e-6)` and `lambda = 20 / (20 + n_obs)`.

Availability is `1.0` for `ACTIVE`, `0.75` for `QUESTIONABLE`, `0.0` for `OUT`, `IR`, `PUP`, `SUSPENDED`, `DOUBTFUL`, `UNKNOWN`, bye players, and players with no projection. Missing sources are renormalized over available sources.

## Matchup adjustment

`build_projections` keeps the consensus mean and multiplies it by a deterministic matchup factor. Only rows from `Snapshot.team_stats` with `season == snapshot.season`, `season_type == "REG"`, and `week < snapshot.week` are used, so prior seasons and the current or future weeks are ignored.

League baselines are `sum(passing_epa) / sum(attempts + sacks_suffered)` and `sum(rushing_epa) / sum(carries)` over the eligible rows, with a zero denominator giving `0.0`. For each defensive team (`opponent_team`), raw pass and rush rates are shrunk toward their league baselines as `excess = plays / (plays + 100) * (raw_rate - league_rate)` and converted to `factor = clamp(1.0 + 0.5 * excess, 0.85, 1.15)`.

`QB`, `WR`, and `TE` use the opponent's pass factor; `RB` uses the rush factor; `K` and `DEF` keep `1.0`. An unknown opponent or missing rating also keeps `1.0`. Opponents come from `Snapshot.schedule` games in the snapshot week.

Each `PlayerWeekProjection` records `consensus_mean`, `matchup_factor`, and `matchup_opponent`, with `mean = consensus_mean * matchup_factor`. When `Snapshot.team_stats` or the scheduling opponent is absent, the matchup layer is an identity and `mean` equals the consensus mean.

## Weather adjustment

`build_projections` also applies a deterministic weather factor built from `Snapshot.weather` forecasts for the snapshot week whose `indoor` flag is false. Forecasts come from Open-Meteo hourly data aligned to each outdoor game's kickoff hour; indoor and retractable-roof home venues are skipped at ingestion and excluded from adjustment. Missing weather data is an identity transform.

For outdoor `QB`, `WR`, and `TE`, the factor is `1.0 - 0.01 * max(wind_mph - 10, 0) - 0.002 * max(precipitation_probability - 30, 0) - 0.001 * max(32 - temperature_f, 0)`, clamped to `[0.75, 1.0]`. For `K`, the same formula uses coefficients `0.02`, `0.003`, and `0.002` and floor `0.65`. `RB` and `DEF` keep `1.0`, and missing individual metrics contribute zero. A forecast whose metrics are all absent yields `1.0`.

Each `PlayerWeekProjection` records `weather_factor` and `weather_note`, with `mean = consensus_mean * matchup_factor * weather_factor`. Notes render as `wind=<mph>mph precip=<pct>% temp=<F>F` with `NA` for absent metrics. Lineup evidence includes `weather_start_sit` rows and the rationales `weather forecasts considered` and, when any factor differs from `1.0`, `weather-adjusted projections applied`.

## Calibration

`calibrate` fits strictly on weeks before the evaluation week:

- Per-position volatility power law `sigma_pos(mu) = a_pos * max(mu, 0.1) ** b_pos` by OLS on `(log(player_season_mean), log(player_season_sd))` for player-seasons with at least five games.
- Empirical residual pools by position and projection-mean tercile preserving observed residual bias; terciles with fewer than 50 observations fall back to a pooled position pool, and a `default` pool is always stored.
- Same-team pair correlations adjusted for player-season means, shrunk toward the pooled correlation with `k=200`, clipped to a positive-semidefinite matrix by eigendecomposition, with K and DEF correlations set to zero.
- Source MAE per position and a scoring hash; the artifact content hash covers all fields except itself.

## Distribution sampling

`DistributionModel.sample` returns `(n_sims, n_players)` draws aligned to `sorted(snapshot.players)`:

- Hard inactive, bye, or unprojected players are exactly zero.
- Questionable players play with probability 0.75 from independent uniforms per simulation.
- Each NFL team draws correlated Gaussian variables from the measured pair-correlation matrix (a Gaussian copula, not one shared rho), converts to uniforms, and inverts each player's empirical residual pool. Scores are not floored at zero, so negative defensive scores remain possible.
- The same seed produces bit-identical draws.

## Season simulation

`simulate_season` starts from the snapshot week and current standings, plays remaining weeks from matchups, chooses each roster's optimal legal lineup from its lineup candidates every simulated week, applies the higher-points-for tie rule using points accumulated through each simulated week, and returns per-team wins, playoff, and title arrays plus per-week player draws. `bracket_mode="constructed_fixed"` is the explicit default; it describes a locally constructed bracket and does not claim to reflect the Sleeper league setting. `fixed` and `reseeded` are accepted bracket mode labels. Supported playoff-team counts are 2, 4, 6, and 8. Unsupported counts raise `UnsupportedLeagueFormat`.

## Playoff format contract

`src/ffkb/domain/playoffs.py` defines the league playoff format as one of `standard`, `chopped`, or
`points`. `LeagueRules.playoff_format` defaults to `standard`, which preserves the existing
regular-season fixtures exactly: the league's own `roster_positions`, scoring, and season simulation
are unchanged.

Chopped survival is encoded as the per-round number of teams eliminated, sourced from Sleeper's
"Introduction to Playoff Leagues" article (support.sleeper.com article 19072912), for league sizes
5 through 12:

| Size | Wild Card | Divisional | Conference | Big Game |
| --- | --- | --- | --- | --- |
| 12 | 4 | 4 | 2 | 1 |
| 11 | 4 | 3 | 2 | 1 |
| 10 | 4 | 2 | 2 | 1 |
| 9 | 3 | 2 | 2 | 1 |
| 8 | 3 | 1 | 2 | 1 |
| 7 | 2 | 1 | 2 | 1 |
| 6 | 1 | 1 | 2 | 1 |
| 5 | 1 | 1 | 1 | 1 |

`chop_counts(num_teams)` returns the four-round chop tuple and raises `ValueError` for any size
outside 5-12.

`default_roster_positions(fmt, num_teams)` returns Sleeper's published default roster shapes.
Chopped defaults are published for league sizes 5-12 and are `SF, RB, WR, 3 FLEX, 1 BN` for every
size; Points defaults are published for league sizes 4-12 and are `SF, RB, WR, 2 FLEX` with a bench
of 4 (sizes 4-8) or 2 (sizes 9-12). Sizes outside the published tables raise `ValueError`. Standard
has no default; callers use the league's own `roster_positions`. Per the same Sleeper article,
changing a league's size after creation does not auto-update the default roster; these shapes are
the creation-time defaults for the listed sizes. `PlayoffContract.default_roster` exposes the same
defaults for `chopped` and `points` when `num_teams` is set.

Chopped's published $1,000 FAAB budget is carried as `CHOPPED_FAAB_BUDGET` (`chopped_faab_budget()`,
and `PlayoffContract.default_faab_budget` for chopped leagues sized 5-12; other sizes return
`None`). It is contract data only; no bidding or FAAB optimization is implemented.

### SF and SUPER_FLEX

The lineup legality rules in `src/ffkb/domain/lineup.py` treat the slot labels `SF` and
`SUPER_FLEX` identically through `SUPER_FLEX_SLOTS`, so playoff default rosters that use `SF` pass
through `can_form_legal_lineup`, `legal_lineups`, `projected_lineup_value`, and `validate_lineup`
exactly as a `SUPER_FLEX` roster would.

### Playoff Points transactions

In `points` format, `transactions_disabled` is true. `decide_waivers`, `evaluate_trade`, and
`scan_trades` return a single `BLOCKED` recommendation (`PLAYOFF_POINTS_NO_WAIVERS` /
`PLAYOFF_POINTS_NO_TRADES`) before any projection or simulation work. The CLI `waiver`, `trade-scan`,
and `trade-evaluate` commands short-circuit to the same `BLOCKED` artifact through the same guard.
Standard and chopped formats leave transactions unchanged.

### Unresolved contract questions

These are intentionally not guessed and remain open:

- Playoff tie rules past the regular-season higher-points-for rule (chopped round tiebreaks, total
  tiebreak order) are not modeled; the bracket champion tie in `_playoff_champion` only prefers the
  higher seed within a single game.
- Between-round lineup resets for chopped (a chopped team's players returning to the waiver wire with
  FAAB) are not modeled, and Points has no waivers at all. The $1,000 chopped FAAB budget is recorded
  as a published default; FAAB bidding and budget spend are out of scope.
- The numeric Sleeper playoff payload keys (`playoff_type`, `playoff_seed_type`,
  `playoff_round_type`) and the concrete JSON shape of a playoff league payload are not inferred.
  The format is set explicitly through the `playoff_format` string key; an unknown key raises.
- The seed-to-player mapping for reseeding in chopped rounds (which surviving seeds face which
  others in a resumption) is not implemented; `fixed` and `reseeded` bracket modes cover the
  standard league only.
