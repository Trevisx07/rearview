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

Redaction rules have a version. When it rises, the next command cleans every stored event and
rebuilds the windows from them. Verdicts and labels move along with their window.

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

Reverted edits are rare. In the history used for tuning there are none: most undos are
rewinds, and those leave the transcript before the agent did any work.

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
- It also groups rules that are merely less far apart than the rest. Members further than
  `cluster_distance` from the medoid are dropped, since one rule must cover the whole cluster.

The limit is chosen by a criterion, not by eye. `cluster --sweep` counts how many unrelated
rules a cluster should expect at each limit, from how close all pairs of rules are. The loosest
limit with at most one is used. It is strict, because the next step can add members but never
remove them.

`cluster --consolidate` asks a model once about the rules left over. It sees them and the typical
rule of each cluster. It may add a rule to a cluster or group loose rules, and must give a
reason, which is stored. Code enforces that it cannot merge clusters or use a rule twice. The
answer is cached and applied on later runs without a call.

The label is the medoid rule. No model writes it. A new cluster keeps the id of an old one if it
holds at least half of the old members. Clusters that disappear become inactive and keep their
members, so they get the same id back. This lets later stages attach rules and results to an id.

## Proposing rules

One call covers all clusters without a rule. The model sees the corrections, a list of the tool
calls behind each one, and the instruction files that already apply. Code decides the rest: a
rule is for one project if all its corrections come from there, otherwise for the user. A claim
that a line already exists counts only if the quoted line is really in the file.

The model also drafts a check, one of `forbidden_command`, `required_command`, `forbidden_edit`
or `required_order`. Plain code evaluates it on a list of tool calls. Patterns are limited in
length and may not nest repetition, so a bad one cannot hang.

A check must prove itself on history for free. Two settings form the gate:

| Setting | Default | Meaning |
| --- | --- | --- |
| `check_min_caught` | 0.7 | share of the original mistakes it must flag, and never fewer than two |
| `check_max_false_flags` | 0.05 | share of ordinary turns in the same sessions it may flag |

It must also describe behaviour. A pattern is refused if it holds a file name, a project folder or
an option of the developer's own scripts, unless the name means the same everywhere, such as
`package.json`. If a check fails, the model gets the numbers, a few missed and wrongly flagged
turns, and one more try. After that a model grades the rule. All attempts are stored, and every
surface shows the numbers of the check, also when it was refused.

A rule keeps its number and text for good. If the prompt or a threshold changes, `propose` tries
the stored check again for free and asks for a new one only if it fails. Rules that were accepted
or rejected are left alone.

`rearview flag` attaches a note to a rule, such as that its cluster mixes several mistakes.

## Replay

A case is a past request. The agent gets it again, after up to three earlier requests of that
session and the names of files changed so far. Earlier messages that might be corrections are
left out, because they could state the rule. Nothing from after the request is included.

Each case gets the most faithful level it allows, and the level is stored with every run:

| Level | The agent finds | Used when |
| --- | --- | --- |
| A | the repository at the exact commit | the commit is known and still there |
| B | files rebuilt from the transcript | no commit, but the transcript holds whole files |
| C | an empty folder | nothing to rebuild, and a model says the request needs no files |

Level B reads the transcript on disk and never changes it. It takes files the agent wrote, and
files it read in full, up to the first action after the request that may have changed something.
Partial reads are skipped. The text is redacted. How many files were rebuilt is stored.

What a copy cannot repeat is kept as a remark on the case: files outside the project, network
use, uncommitted changes, and why level A was not possible. A case is not usable if its request
had an image, if it needs files and none can be rebuilt, or if the check does not flag the
original. A rule needs two usable cases. With fewer, nothing runs. Results from different
levels are listed apart, and the outcome says that they are mixed.

`rearview doctor` warns if mistakes in the current folder could not be replayed at level A.

Each case runs with and without the rule, three times each. The arms alternate and use the same
model and prompt. The rule goes into the CLAUDE.md of the copy. A hook of ours records which
instruction files Claude Code loaded. If the rule is missing or a file from elsewhere was
loaded, the run is invalid and repeated. A run stops early once its grade is certain.

### Threat model

A replay is an agent with nobody watching, working on a prompt from the past. It must not be
able to harm the project, the computer or anything online. It can read and edit files inside a
disposable copy, and run shell commands that only read. It cannot do the following:

- Change the source repository. The commit is fetched into a new repository, which shares no
  files with the source and has no remote. Worktrees are not used, since they write to the
  source. Partial clones are refused, because reading one can make git download into it. Copies
  at level B and C are empty repositories of their own, so git finds no history above them.
- Read or write anywhere else, push, install, run programs or use the network. The run uses `dontAsk` mode,
  where everything that would need permission is denied. There are no MCP servers, subagents or
  web tools. Links that lead out of the copy are removed.
- Get more rights from the copy itself. Settings and MCP files of the repository are deleted
  before the start, so its hooks and permissions do not apply. The user's hooks and plugins are
  not loaded either.
- Find secrets in the environment. Only a short list of variables is passed on.
- See the future. Later commits, branches and tags are not in the copy.

A denied call still shows what the agent wanted, so graders count it like one that ran. The
limits are the permission checks of Claude Code and not an operating system sandbox. A flaw in
them could let a command through. `tests/test_replay_e2e.py` runs the real program against a
fake model to check that the attacks above fail and that the source stays the same, byte by
byte. The copy is deleted after the run unless `--keep` is given.

## Grading

If the rule has a check, code grades the stored tool calls. Otherwise a model sees the request,
the tool calls, the start of what was written and the final answer of up to 6 runs, without being
told which had the rule.
Grades are stored, so nothing is graded twice. A run that hit a limit without breaking the rule
is undecided and does not count as a pass.

Results are counts, such as 5 of 6 with the rule and 1 of 6 without. The first that fits applies:

| Outcome | When |
| --- | --- |
| not enough replayable cases | fewer than two cases with a clear grade in both arms |
| inconclusive | fewer than three clear grades in an arm |
| got worse | the rule arm is worse, one-sided Fisher exact test at 0.10 or below |
| the mistake did not reproduce | without the rule, fewer than a quarter of runs show it |
| improved | the rule arm is better by the same test |
| no change | the arms are at most one run apart |
| inconclusive | anything else |

The test treats runs as independent. Runs of the same case are not quite, so with two cases an
improvement is a sign and not a proof.

## Report

`report/build.py` collects one `Report` from the database, and each renderer turns it into text.
`report/wording.py` holds the sentences they share, so the surfaces cannot disagree. Rules are
sorted by strength of evidence: a clear outcome first, then the larger gap, then the larger
cluster, rejected rules last.

The terminal version uses colour only on a terminal without `NO_COLOR`. The HTML version is one
file without scripts, links or remote fonts, and a content policy in the file forbids requests.
A test opens it in Chrome and reads the network log. Each cell of a bar is one run, filled if it
avoided the mistake and hollow if not, so no meaning rests on colour alone.

By default the evidence shows the derived rule, date, project name and level of each correction.
`--include-evidence` adds excerpts of your messages. That report says so at the top and goes to a
file with another name, `report-private.html`.

IBM Plex Sans and Plex Mono are embedded as Latin subsets. Their licence is in
`report/fonts/OFL.txt`.

## Demo and numbers

`demo` is a positive control for the method. It copies `plugin/examples/paper-shop` into `demo/`
in the data directory, makes a git repository of the project, fills its path into the invented
transcripts and runs every stage on a database of its own. A marker file, `SYNTHETIC.txt`, decides
two things. Commands read sessions and `CLAUDE.md` from the demo instead of the user's folders,
and everything they print says that the data is synthetic. The two conventions were fixed before
the first run and were not adjusted afterwards.

`stats` prints the numbers in the README. Real history and demo come from two databases and are
never added up. Rules from real history appear by number, because their text describes private
work.

## Accepting a rule

`accept` and `reject` store the decision with its time and reason. `accept` prints the line and
the file it belongs in, and saves both in `accepted/` in the data directory. It writes nothing
else.

`apply` is the only command that edits an instruction file. It keeps one marked block per file
in line with the accepted rules: `CLAUDE.md` of the project, or of the user for rules that hold
everywhere. It shows the change and waits for a typed yes, which needs a terminal. The old file
is saved in `backups/`, and the new one replaces it in one step. A file that changed in the
meantime, is not UTF-8 or has damaged markers is left alone. `unapply` takes the block out and
leaves every other byte as it was. A file that `apply` created is removed if nothing else is in
it.

## Where data lives

1. `REARVIEW_HOME`, if set.
2. `./.rearview-dev/`, when the plugin folder sits in a git checkout that is not managed by
   Claude Code. Marketplace clones also contain `.git`, so those are excluded by location.
3. `CLAUDE_PLUGIN_DATA`, when Claude Code sets it, which it does for hooks.
4. The folder that belongs to the installed plugin, worked out from where the plugin lies. This
   lets `bin/rearview` find the data of the hooks from any terminal. Its Python environment is in
   `~/.cache/rearview`, since Claude Code replaces the plugin folder on updates.

Backfill skips transcripts of sessions that ran inside the data directory. Judge and replay runs
work there, so they are never mistaken for user sessions. One exception: Claude Code refuses to
edit files below a `.claude` folder, which is where plugin data lives. An installed plugin
therefore makes its copies in the user's cache folder.

## Dependencies

- Runtime: none. The hook must start fast, and argparse and sqlite3 cover the rest.
- `fastembed`, optional extra `cluster`: local embeddings on the CPU without PyTorch.
- `scikit-learn`, optional extra `cluster`: a maintained HDBSCAN with prebuilt wheels.
- `uv_build`: builds the package, comes with uv.
- `pytest`, `mypy`, `ruff`: development only, declared in the root `pyproject.toml`.

All licences are permissive: MIT, BSD, Apache 2.0, PSF and, for `certifi`, `tqdm` and the
development tool `pathspec`, MPL 2.0. None of these packages is part of the plugin, uv installs them.
The embedded fonts are under the SIL Open Font License, which allows this and comes along.

The root project exists so that the development venv and tools stay out of `plugin/`.

## Known limits

- Redaction covers known key formats, secret-looking pairs and common phrases such as "my
  password is". A secret mentioned in another way stays.
- A replay lacks uncommitted changes. Cases where some existed are marked, not excluded.
- Level B has only files the agent saw or wrote as text. Datasets and other large files are
  missing, so mistakes that depend on them, such as starting a long job, may not show up.
- Commands that change something are denied, so a replay cannot go past the point where the
  original needed one. It shows what the agent tries first.
- A model grades from tool calls, the answer and the start of what was written. Long files are
  cut, and it never sees a rendered result.
- Cluster ids belong to the current judge prompt and model. A new prompt can move many members.
- The window of a moment ends with what came next. If that is a correction, the judge can take the
  message before it for one as well. The demo shows a case.
- Rows already imported are not re-parsed when the parser improves. Until a migration needs it,
  delete the database and backfill again. That loses live rows whose transcript is gone.
- Renaming the product changes config and the manifest. The Python package keeps its import name.
