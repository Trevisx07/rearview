# Rearview

A Claude Code plugin that finds the corrections you keep making, drafts one rule for each
recurring mistake, and tests whether the rule works by replaying the original situations.

Status: in development. This version finds repeated corrections, drafts a rule for each group and
replays past situations with and without it. It does not add rules to your files yet.

## Try it

Needs Claude Code 2.1.335 or later, [uv](https://docs.astral.sh/uv) and git.

```
uv run rearview doctor
uv run rearview init
uv run rearview backfill
uv run rearview detect
uv run rearview judge --dry-run
uv run rearview judge
uv run rearview cluster
uv run rearview clusters
uv run rearview propose
uv run rearview replay --dry-run
uv run rearview replay
uv run rearview rules
uv run rearview status
```

The database stays on your machine. Common secret formats are removed before anything is
stored. `judge` sends short excerpts of possible corrections to Claude through your own Claude
Code login. `propose` and `cluster --consolidate` send summaries of them, `replay` runs Claude
Code on a disposable copy of your repository. `--dry-run` shows how many calls `judge` and
`replay` would make. Other commands call no model.
`cluster` downloads a small embedding model once and runs it locally.
See [docs/architecture.md](docs/architecture.md) for how it works.
