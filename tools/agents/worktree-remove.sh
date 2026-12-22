#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "usage: $0 <slice>" >&2
  exit 2
fi

slice="$1"
if ! [[ "$slice" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
  echo "slice must match ^[a-z0-9][a-z0-9-]*$" >&2
  exit 2
fi

repo="$(git rev-parse --show-toplevel)"
wt="$repo/.worktrees/$slice"

if [ ! -d "$wt" ]; then
  echo "worktree not found: $wt" >&2
  exit 1
fi

branch="$(git -C "$wt" branch --show-current)"
git -C "$repo" worktree remove "$wt"

if [ -n "$branch" ]; then
  git -C "$repo" branch -d "$branch"
fi

printf 'removed=%s\n' "$wt"
