# NFL results cache

`ffkb.ingest.providers.results.load_nfl_results` returns the official schedule, team metadata, and standings CSV text with frozen provenance. It does not calculate fantasy points or actual points.

The cache lives at `cache_dir/nfl_results/<season>/`. Its manifest records the season, source URLs, retrieval time in UTC, source timestamp, schema version, and SHA-256 hashes of the exact UTF-8 CSV bytes. A cache entry is usable only when its season matches, its retrieval time is aware and within the requested nonnegative age, and all stored files match their hashes. A zero age always refreshes.

Refreshes fetch the NFLverse timestamp and all three CSV sources before writing. New files are staged in the same parent directory and installed as a directory replacement. The fixed backup path assumes a single writer per season cache; concurrent writers are unsupported. Fetch failures leave the previous cache untouched and propagate to the caller. The caller supplies `now` so cache age and provenance remain deterministic in tests and offline workflows.
