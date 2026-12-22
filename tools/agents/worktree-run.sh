#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 4 ]; then
  echo "usage: $0 <feat|fix> <slice> <template> <task>" >&2
  exit 2
fi

kind="$1"
slice="$2"
template="$3"
shift 3
task="$*"

case "$kind" in
  feat|fix) ;;
  *)
    echo "kind must be feat or fix" >&2
    exit 2
    ;;
esac

if ! [[ "$slice" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
  echo "slice must match ^[a-z0-9][a-z0-9-]*$" >&2
  exit 2
fi

repo="$(git rev-parse --show-toplevel)"
wt="$repo/.worktrees/$slice"
branch="$kind/$slice"

if [ -e "$wt" ]; then
  echo "worktree already exists: $wt" >&2
  exit 1
fi

if git -C "$repo" show-ref --verify --quiet "refs/heads/$branch"; then
  echo "branch already exists: $branch" >&2
  exit 1
fi

mkdir -p "$repo/.worktrees"
git -C "$repo" worktree add -b "$branch" "$wt" HEAD

name="$slice"
if [ "${#name}" -gt 32 ]; then
  hash="$(printf '%s' "$slice" | cksum | cut -d' ' -f1)"
  name="${slice:0:24}-${hash:0:7}"
fi

if ! hc run --bg --name "$name" --cwd "$wt" "$template" "$task"; then
  git -C "$repo" worktree remove --force "$wt" || true
  git -C "$repo" branch -D "$branch" || true
  exit 1
fi

printf 'worktree=%s\nbranch=%s\nterminal=%s\n' "$wt" "$branch" "$name"
