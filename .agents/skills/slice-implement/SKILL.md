---
name: slice-implement
description: Implement one ffkb slice from a brief, editing only named paths and running only scoped checks.
---
Read the slice brief, AGENTS.md, and every file the brief names.
Confirm the working directory is the assigned `.worktrees/<slice>` worktree; stop if it is the main worktree.
Edit only the paths named in the brief.
Add or update tests for the changed behavior.
Run only the scoped commands listed in the brief.
Report changed files, commands run with results, and unresolved risks.
Do not start subagents, run the full suite, or touch ledger/, runs/, or models/ unless the brief names them.
