#!/usr/bin/env bash
set -euo pipefail

cwd="$(pwd -P)"
common="$(git -C "$cwd" rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)"
repo=""
if [ -n "$common" ]; then
  repo="$(dirname "$common")"
fi

case "$cwd" in
  "$repo"/.worktrees/*)
    [ -n "$repo" ]
    ;;
  *)
    echo "agent must run inside a worktree under the repository's .worktrees/<slice>; launch it with tools/agents/worktree-run.sh" >&2
    exit 2
    ;;
esac

exec "$@"
