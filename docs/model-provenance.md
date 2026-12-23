# Model artifact provenance

The three model artifacts below are distinct and must not be confused for one another. Hashes are the artifact `content_hash` field, a deterministic SHA-256 over the artifact JSON (minus `content_hash` itself), so regenerating the same input reproduces the same hash.

## Shipped artifact

`models/distribution_v1.json`

- content_hash: `057224c4d87c5649f55617bf32e106cbfd90851e37eb68720c8fe79e65d29deb`
- train_seasons: `[2024, 2025, 2026]`, through_week: `8`

The artifact's own metadata declares `train_seasons` and `through_week` (above). It is the production artifact used by the weekly loop and referenced by the golden decision fixtures. The exact training input export that produced it is not available in the public repo, so the shipped hash cannot be reproduced from anything committed here. This document records the metadata the artifact declares and the fact that the input export is unavailable; it does not reconstruct or claim the input.

## Synthetic-generated artifact

Reproducible from the generator-matched synthetic smoke dataset:

```bash
uv run ffkb calibrate --seasons 2024 2025 2026 --through-week 8 \
  --dataset tests/fixtures/backtest --out models/distribution_synthetic.json
```

- content_hash: `0352dcd4e98ae4a3074a6da2b26a932ecf700ade6ae8de933e39ecbff9e1774b`

This is generated from fake players and per-week projection fetch timestamps written by `tools/make_fixtures.py`. It is a reproducibility smoke check for the calibration pipeline, not a model with predictive meaning. Its payload differs from the shipped artifact under identical CLI arguments: a hash mismatch proves only that these synthetic inputs do not reproduce the shipped artifact. It does not prove anything about where the shipped artifact came from, so no origin claim is made here.

## Real-generated artifact

Reproducible from the real league snapshots committed in the repo:

```bash
uv run ffkb calibrate --seasons 2024 2025 2026 --through-week 8 \
  --dataset tests/fixtures/backtest_real --out models/distribution_real.json
```

- content_hash: `fc2e816b52087053e2fc8b607453d3f41d788cf0e6b2f83a1bd9cae818b01c6f`

This is generated from the real league weekly snapshots committed at `tests/fixtures/backtest_real`. Its metadata declares the same `train_seasons` and `through_week` used when generating it; the input export behind it is the committed snapshots plus the dataset history, so this hash is reproducible in the repo. It is an evidence artifact, not a substitute for the shipped model.

## Summary

| Artifact | Input | content_hash (prefix) | Reproducible in repo |
| --- | --- | --- | --- |
| Shipped | training export unavailable in repo | `057224c4...` | No |
| Synthetic-generated | `tests/fixtures/backtest` | `0352dcd4...` | Yes |
| Real-generated | `tests/fixtures/backtest_real` | `fc2e816b...` | Yes |

No training data is invented here. The shipped model's exact input history is unavailable in the public repo and its reproduction is expressly not claimed. The two generated hashes are the measurements this repository can actually reproduce and verify.