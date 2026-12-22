---
name: model-change
description: Require a walk-forward backtest diff and calibration table before any model or threshold change.
---
Do not change a model, threshold, calibration curve, or correlation unless the slice brief includes a walk-forward backtest diff.
Run the walk-forward backtest on the frozen dataset and produce the calibration table.
Show old and new metrics for every gate in docs/verification.md before proposing promotion.
If any gate regresses or fails, report the diff and do not propose promotion.
