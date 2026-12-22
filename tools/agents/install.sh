#!/usr/bin/env bash
set -euo pipefail
SRC="$(cd "$(dirname "$0")/templates" && pwd)"
DEST="$HOME/.config/herdr-core/templates"
mkdir -p "$DEST"
for f in "$SRC"/*.md; do
  ln -sfn "$f" "$DEST/$(basename "$f")"
done
