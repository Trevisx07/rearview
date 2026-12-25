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

## Git state

Session starts and user prompts also store the commit, branch and whether tracked files had
changes. Replay needs this to rebuild the situation. The git call has a short timeout and is
marked unknown when it runs out. Backfill infers the commit from the branch and the time, and
marks it as inferred, because rebases and amended commits can make it wrong.

## Detection

Five cheap heuristics look for moments that may be corrections: an interrupt, a human denial,
pushback wording, an edit that gets reverted, and an instruction repeated across sessions. They
aim to miss little, since the judge removes false alarms. Each has an id and a version, and all
are registered in `detection/heuristics.py`. A changed version searches every session again.

A moment is stored once, with every heuristic that fired. Its window holds the request, what
the agent did, what the user said and what came next, in at most 6,000 characters. Sessions
active in the last 30 minutes wait for the next run. Subagent activity is not searched.

## Model runner

`LlmClient` owns the rules: a call budget per run, one retry for transient errors, and a row in
`llm_calls` for each attempt. `ClaudeCli` is the transport, one `claude -p` process per call. It
has no tools, hooks, settings files, MCP servers or saved session, and works in an empty folder
in the data directory. API keys are removed from its environment unless `use_api_key` is set, so
calls use the subscription. Settings live in `settings.toml` in the data directory.

## Judge

Up to 24 windows go in one call, newest first. The answer is JSON checked against a schema.
Cases with a missing or malformed answer stay open for the next run. Verdicts are stored by
window hash, prompt version and model, so nothing is judged twice and a new prompt starts fresh.
A reached limit ends the run and keeps finished batches.

A correction gets a canonical rule only if a standing rule would have prevented it. Windows are
data to the judge, and the prompt says to ignore instructions inside them.

## Evaluation

`label` draws a sample of 50, spread evenly over heuristics and both verdicts, and hides what
the judge said. `eval judge` compares the answers with 95 percent Wilson intervals. Even
sampling overstates rare cases, so weighted estimates for all judged candidates are shown too.
Recall only covers candidates. Corrections no heuristic noticed are invisible to it.

## Clustering

Canonical rules are embedded with bge-small and grouped with HDBSCAN. Two additions matter:

- HDBSCAN cannot report one lone topic. If it finds nothing, a second pass allows one cluster.
- It also groups rules that are merely less far apart than the rest. Members further than 0.7
  from the medoid are dropped, since one rule must cover the whole cluster.

The label is the medoid rule. No model writes it. A new cluster keeps the id of an old one if it
holds at least half of the old members. Clusters that disappear become inactive and keep their
members, so they get the same id back. This lets later stages attach rules and results to an id.

## Where data lives

1. `REARVIEW_HOME`, if set.
2. `./.rearview-dev/`, when the plugin folder sits in a git checkout that is not managed by
   Claude Code. Marketplace clones also contain `.git`, so those are excluded by location.
3. `CLAUDE_PLUGIN_DATA`, when installed.

Backfill skips transcripts of sessions that ran inside the data directory. Judge and replay runs
work there, so they are never mistaken for user sessions.

## Dependencies

- Runtime: none. The hook must start fast, and argparse and sqlite3 cover the rest.
- `fastembed`, optional extra `cluster`: local embeddings on the CPU without PyTorch.
- `scikit-learn`, optional extra `cluster`: a maintained HDBSCAN with prebuilt wheels.
- `uv_build`: builds the package, comes with uv.
- `pytest`, `mypy`, `ruff`: development only, declared in the root `pyproject.toml`.

The root project exists so that the development venv and tools stay out of `plugin/`.

## Known limits

- Redaction covers known key formats and secret-looking pairs. It cannot spot a password in
  plain prose, such as "my password is".
- Cluster ids belong to the current judge prompt and model. A new prompt can move many members.
- Rows already imported are not re-parsed when the parser improves. Until a migration needs it,
  delete the database and backfill again. That loses live rows whose transcript is gone.
- Renaming the product changes config and the manifest. The Python package keeps its import name.
