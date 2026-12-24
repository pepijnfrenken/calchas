# NFL results fixture provenance

The schedule source was retrieved at `2026-12-24T07:52:29Z`. The teams and standings sources were retrieved at `2026-12-24T07:53:22Z`.

The schedule release URL is mutable. Its raw source hash identifies the bytes used at retrieval, not future revisions at that URL.

| Fixture | Source URL | Raw source SHA-256 | Reduced fixture SHA-256 |
| --- | --- | --- | --- |
| `schedule.csv` | https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv | `bb5306090a99389a50de3ac288216879260365d3a278f39ecf20cf44b4ef4612` | `aa636df7ea0093bc4092137ae89d4ef2573035e46b344f72b524414ba4ff9235` |
| `teams.csv` | https://github.com/nflverse/nflverse-data/releases/download/teams/teams_colors_logos.csv | `4eab559fcf89cb4eaf61cb63a88abc47b01b6c9049187c59f3efe95888c3d048` | `05e247d53f556062f0a08e196895f5ff46fecb076723e69499c073925801ab40` |
| `standings.csv` | https://raw.githubusercontent.com/nflverse/nfldata/master/data/standings.csv | `c7bee8a0306d71ccfd626cd6057f19e4c872f2a99fd1495e52d70bacbb75722e` | `71e0e57d3bad985c9da61b2d546c372fb808b4708ae7565af4b15070d391a37e` |

Reduced fixture files are normalized to LF line endings; raw source hashes identify the original retrieved bytes.

The schedule and team rows are reduced from the `nflverse-data` release assets. Those release assets are licensed CC BY 4.0. The standings file is reduced from the separate `nflverse/nfldata` upstream. I found no independently declared license for that raw standings file; the release asset license statement does not apply to it.

The fixture contains only 2025 postseason games and rows with seeds 1 through 7 in each conference. Team conference values come from the official teams asset. Seattle's standings row preserves its blank `playoff` value; its valid seed 1 selects it for the field.
