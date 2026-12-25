# Rearview

A Claude Code plugin that finds the corrections you keep making, drafts one rule for each
recurring mistake, and tests whether the rule works by replaying the original situations.

Status: in development. This version records sessions to a local database and imports past
ones. It does not detect or test anything yet.

## Try it

Needs Claude Code 2.1.335 or later, [uv](https://docs.astral.sh/uv) and git.

```
uv run rearview doctor
uv run rearview init
uv run rearview backfill
uv run rearview status
```

Data stays on your machine. Common secret formats are removed before anything is stored.
See [docs/architecture.md](docs/architecture.md) for how it works.
