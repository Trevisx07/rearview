# Rearview

A Claude Code plugin that finds the corrections you keep making, drafts one rule for each
recurring mistake, and tests whether the rule works by replaying the original situations.

Status: in development. This version records sessions, finds corrections in them and groups
the ones that repeat. It does not draft or test rules yet.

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
uv run rearview status
```

The database stays on your machine. Common secret formats are removed before anything is
stored. `judge` sends short excerpts of possible corrections to Claude through your own Claude
Code login. `--dry-run` shows how many calls that takes. No other command calls a model.
`cluster` downloads a small embedding model once and runs it locally.
See [docs/architecture.md](docs/architecture.md) for how it works.
