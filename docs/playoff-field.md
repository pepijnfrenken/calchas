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

## Ingestion limits

No provider adapter or snapshot currently emits conference labels, playoff seeds, or elimination history for the 14 NFL playoff teams. Ingestion must supply all three explicitly before a field can be built. Club code normalization remains in `domain/identity.py`; this contract accepts the explicit codes it is given and does not guess aliases or conference membership.
