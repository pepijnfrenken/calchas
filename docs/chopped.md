# Chopped survival state

`ffkb.domain.chopped.init_chopped_league` creates an immutable survival state from an explicit mapping of team IDs to owned player IDs. League sizes 5 through 12 use the published round chop counts from `ffkb.domain.playoffs.chop_counts`.

Each `ChoppedLeague.advance_round(scores, order=None)` call requires exactly one finite score for every surviving team. It removes the lowest scoring teams according to that league size's next published chop count. Scores tie only when their float values are exactly equal. A tie matters only when it crosses the elimination boundary. Such a tie raises `ChoppedAmbiguityError` unless the caller supplies `order`, a complete highest-to-lowest ordering of all survivors. The supplied ordering must preserve strict score comparisons, including for scores that differ by less than `1e-9`. Equal scores may appear in either order.

The Big Game uses the last published chop count, which leaves one champion. A tied final result follows the same explicit-order rule. Advancing a finished league or including an already eliminated team in scores is rejected.

Each round result reports its number, surviving and eliminated team IDs, waiver additions, champion if determined, and the next immutable league state. Players belonging to eliminated teams are appended to `waiver_players` once, in elimination order and then roster order. The champion's players remain owned.

New leagues carry `faab_budget=1000`, read from `chopped_faab_budget()`. This is contract data only. Round advancement does not spend, transfer, or otherwise mutate FAAB.

This slice leaves resumption serialization unspecified. A caller can persist the returned league fields and reconstruct a `ChoppedLeague`, but no storage format, schema version, or load helper is defined here.

## Transaction state

`ffkb.domain.chopped_faab.init_chopped_faab_state` creates a separate immutable transaction state from a `ChoppedLeague`, an explicit per-team initial budget mapping, a minimum bid, and a bid increment. It does not infer a budget from `ChoppedLeague.faab_budget`. Roster and budget mappings are copied and frozen.

`apply_chopped_faab_add` requires a surviving team, an available unowned player, a player to drop from that team's roster, known player records, an integer bid on the configured grid within the remaining budget, and a legal resulting lineup for the supplied playoff round. A successful add replaces the dropped player in roster order, appends the dropped player to waivers, deducts the winning bid, and appends one sequenced spend entry. It does not record actual points.

`advance_chopped_faab_state` consumes the next numbered `ChoppedRound`. It preserves budgets and spend history, empties newly eliminated teams' current rosters, and appends those current roster players to waivers in `chopped_round.eliminated` elimination order, then in each eliminated team's current roster order. It does not use `ChoppedRound.waiver_additions`, since those may describe rosters from before later transactions.

## Bid what-if

`ffkb.decide.chopped_faab.evaluate_chopped_bid_what_if` evaluates one deterministic if-I-win scenario for a single claim. It applies the specified bid and roster swap, then compares one-round survival before and after the claim using the same player draws in both arms. `survival_probability_before` and `survival_probability_after` describe survival through that round only. They are not championship probabilities, and the bid has no future-budget shadow price or auction win probability.

Draws where an exact score tie crosses the elimination boundary in either arm are excluded from both survival probabilities. `paired_samples` counts the draws used in both probabilities, while `ambiguous_samples` counts excluded draws. If no paired draw resolves, the probabilities and their delta are not shown (`None`). Expected-points delta is the mean change in the subject team's best legal lineup score across all draws, including ambiguous ones. The reported remaining budget is the exact current budget after the assumed winning bid.
