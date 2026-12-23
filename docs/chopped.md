# Chopped survival state

`ffkb.domain.chopped.init_chopped_league` creates an immutable survival state from an explicit mapping of team IDs to owned player IDs. League sizes 5 through 12 use the published round chop counts from `ffkb.domain.playoffs.chop_counts`.

Each `ChoppedLeague.advance_round(scores, order=None)` call requires exactly one finite score for every surviving team. It removes the lowest scoring teams according to that league size's next published chop count. Scores tie only when their float values are exactly equal. A tie matters only when it crosses the elimination boundary. Such a tie raises `ChoppedAmbiguityError` unless the caller supplies `order`, a complete highest-to-lowest ordering of all survivors. The supplied ordering must preserve strict score comparisons, including for scores that differ by less than `1e-9`. Equal scores may appear in either order.

The Big Game uses the last published chop count, which leaves one champion. A tied final result follows the same explicit-order rule. Advancing a finished league or including an already eliminated team in scores is rejected.

Each round result reports its number, surviving and eliminated team IDs, waiver additions, champion if determined, and the next immutable league state. Players belonging to eliminated teams are appended to `waiver_players` once, in elimination order and then roster order. The champion's players remain owned.

New leagues carry `faab_budget=1000`, read from `chopped_faab_budget()`. This is contract data only. Round advancement does not spend, transfer, or otherwise mutate FAAB.

This slice leaves resumption serialization unspecified. A caller can persist the returned league fields and reconstruct a `ChoppedLeague`, but no storage format, schema version, or load helper is defined here.
