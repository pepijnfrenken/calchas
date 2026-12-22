#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf runs/verify
mkdir -p runs/verify reports
uv sync --locked
uv run python tools/check_no_comments.py
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest -q --basetemp=runs/verify/pytest
echo "PASS G1-G6"
