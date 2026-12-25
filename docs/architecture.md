# Architecture

## Data flow

```
hook event   -> capture/normalize -+
                                   +-> Event -> EventRepository -> SQLite -> moments view
transcript   -> backfill/parser  --+
```

Both sources produce the same `Event` (`models.py`). Content passes through `build_payload`,
which drops embedded binaries, redacts, then caps at 8 KB per event. Redaction runs before the
cap so that a cut can never leave half a secret behind. Later stages read the `moments` view.

## Every moment is stored once

Natural keys alone are not enough. `tool_use_id` is unique, but `prompt_id` is not: background
sessions reuse one for many prompts, and resumed sessions copy records, sometimes without it.
So each event has two keys:

- `record_id` is the exact source record: the transcript uuid, or `tool:<tool_use_id>`. It is
  unique, so importing a file twice, or a resumed copy of it, adds nothing.
- `moment_key` is the real-world moment, built from `prompt_id` or `tool_use_id`. Both sources
  compute the same value.

Live rows are provisional. When a transcript row arrives, live rows with the same `moment_key`
are deleted. A live row that arrives after its transcript row is ignored. The transcript wins
because it knows more: who wrote a prompt and who denied a tool call.

If a background session reuses a `prompt_id`, a live prompt can be dropped before its transcript
row exists. The next backfill restores it. The design prefers a short gap to a duplicate.

A permission request has no `tool_use_id`, so it cannot share a key with its outcome. The
`moments` view hides it once a result with the same session, tool and input hash exists.

## The hook

`hooks.json` starts `hooks/capture.py` through uv in exec form, which works the same on every
platform. The flags ignore the user's project, uv config and network. Python runs with `-I -S`
so nothing in the user's environment is imported. All events are async except Interrupt, which
ignores async, and SessionEnd, where a background process could be killed at exit.

Failures never reach the session. The error type and code location go to `capture-errors.log`,
without content, and `doctor` reports them. Anything missed is recovered by backfill.

## Where data lives

1. `REARVIEW_HOME`, if set.
2. `./.rearview-dev/`, when the plugin folder sits in a git checkout that is not managed by
   Claude Code. Marketplace clones also contain `.git`, so those are excluded by location.
3. `CLAUDE_PLUGIN_DATA`, when installed.

Backfill skips transcripts of sessions that ran inside the data directory. Judge and replay runs
will work there, so they are never mistaken for user sessions.

## Dependencies

- Runtime: none. The hook must start fast, and argparse and sqlite3 cover the rest.
- `uv_build`: builds the package, comes with uv.
- `pytest`, `mypy`, `ruff`: development only, declared in the root `pyproject.toml`.

The root project exists so that the development venv and tools stay out of `plugin/`.

## Known limits

- Redaction covers known key formats and secret-looking pairs. It cannot spot a password in
  plain prose, such as "my password is".
- Rows already imported are not re-parsed when the parser improves. Until a migration needs it,
  delete the database and backfill again. That loses live rows whose transcript is gone.
- Renaming the product changes config and the manifest. The Python package keeps its import name.
