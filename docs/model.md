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
