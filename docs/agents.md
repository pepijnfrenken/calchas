# Agent worktrees

Every feature or fix agent run gets a dedicated git worktree and branch so parallel agents never edit the same checkout.

Launch a worker:

```bash
tools/agents/worktree-run.sh feat matchup-quality ffkb-builder-deepseek "Implement the matchup quality slice per the brief."
tools/agents/worktree-run.sh fix live-ingest-self-copy ffkb-builder-mistral "Fix the live ingest self-copy bug per the brief."
```

- Worktree: `.worktrees/<slice>` (ignored by git).
- Branch: `<feat|fix>/<slice>`, created from `HEAD`.
- Terminal: `hc run --bg --name <slice>` with cwd set to the worktree.
- The template command passes through `tools/agents/worktree-guard.sh`, which refuses to start an agent outside `.worktrees/`.

Do not reuse a slice name, branch, or worktree. The orchestrator merges the slice branch and then removes the worktree:

```bash
tools/agents/worktree-remove.sh matchup-quality
```

`worktree-remove.sh` refuses dirty worktrees and only deletes the branch with `git branch -d`, so unmerged work is never discarded.
