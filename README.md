# Rearview

A Claude Code plugin that finds the corrections you keep making and tests whether a rule would
have prevented them.

You tell your coding agent the same thing again and again. You could write a rule into
`CLAUDE.md`, but you would not know whether it changes anything. Rearview repeats the original
situations with and without the rule and shows you the counts.

![The report of the synthetic demo: two rules, each with four runs with and four runs without the rule](docs/images/report.png)

The picture shows the bundled demo. Its project, sessions and corrections are made up.

## How it works

![Capture and backfill feed detect, followed by cluster, propose, replay and report](docs/images/stages.svg)

1. Capture: hooks record your new sessions in a local database.
2. Backfill: past sessions are imported from the transcripts that Claude Code keeps.
3. Detect: simple heuristics find moments that may be corrections, and a small model decides.
4. Cluster: corrections that imply the same rule are grouped with a local embedding model.
5. Propose: a model writes one rule per group, and a code check if tool calls can show the mistake.
6. Replay: a fresh agent gets the original request, several times with the rule and several times
   without it.
7. Report: you see the counts and accept or reject each rule.

[docs/architecture.md](docs/architecture.md) explains the design.

## Quickstart

You need Claude Code 2.1.335 or later, [uv](https://docs.astral.sh/uv), git and Python 3.11 or
later. Install the plugin from your shell:

```
claude plugin install rearview --marketplace Trevisx07/rearview
```

From then on new sessions are recorded. The plugin brings its own command. This makes it available
in your terminal, use the version you installed:

```
alias rearview=~/.claude/plugins/cache/rearview/rearview/0.1.0/bin/rearview
rearview doctor
```

The first start installs Python packages into `~/.cache/rearview`, about 340 MB on disk.

Try the synthetic demo. It uses a database of its own and never reads your history. It makes about
20 model calls through your Claude Code login and downloads a 65 MB embedding model once.

```
rearview demo --dry-run
rearview demo
```

Then run it on your own history. The dry runs show how many calls the next step makes.

```
rearview backfill
rearview detect
rearview judge --dry-run
rearview judge
rearview cluster
rearview propose
rearview rules
rearview replay --rule 1 --dry-run
rearview replay --rule 1
rearview report
rearview report --html
```

Replay one rule at a time. All rules together can need more than the 40 replays that one run
allows, and then nothing starts.

Every stage continues where it stopped, so you can run it again at any time. Inside Claude Code,
`/rearview:report` shows the same report.

`accept` and `reject` only record your decision. `apply` writes the accepted rules into a marked
block in your `CLAUDE.md`, after it has shown the change and you have typed yes. `unapply` takes
them out again.

## Results

So far there is no evidence that Rearview has helped on real work.

On the author's real history, three rules were replayed and none was shown to help. The agent
avoided the mistake without the rule as well, so there was nothing to improve. Likely reasons:

- None of these projects had a usable commit. The replays ran on files rebuilt from transcripts,
  without the files that the agent never opened as text, such as datasets.
- Two situations per rule are few. A mistake that happens now and then can stay away in six runs.
- An agent does not make every mistake twice, and the model today may not be the one of the
  original session.

Then there is the question whether replay would notice an effect at all. The synthetic demo is the
control for that. It has two conventions that an agent cannot guess from the project, so the
mistake is expected without the rule. The agent made it in every run without the rule and in no
run with it. This was run once, with two situations per rule. It shows that the method can detect a
large effect. It does not show how often rules help in practice.

The numbers below come from `rearview stats --markdown`. Rules from real history appear by number
only, because their text describes private work.

<!-- stats:begin -->
### Real history: how well the judge finds corrections

| Measure | Value | 95 percent interval | Cases |
| --- | --- | --- | --- |
| Precision | 0.67 | 0.30 to 0.90 | 4 of 6 |
| Recall | 0.67 | 0.30 to 0.90 | 4 of 6 |

Based on 13 of 50 planned labels, answered by hand. The intervals are wide until the rest is answered. Recall covers only moments that the heuristics noticed.

### Real history: replay results

| Rule | Level | With the rule | Without the rule | Outcome |
| --- | --- | --- | --- | --- |
| Rule 6 | B, 2 cases | 6 of 6 | 6 of 6 | The mistake did not reproduce |
| Rule 9 | B, 2 cases | 5 of 6 | 6 of 6 | The mistake did not reproduce |
| Rule 10 | B, 2 cases | 6 of 6 | 6 of 6 | The mistake did not reproduce |

Runs that avoided the mistake. Level B: files rebuilt from the transcript.

### Real history: cost of one replay

| Replays | Tokens each | Of which output | Estimated cost each |
| --- | --- | --- | --- |
| 36 | 120,783 | 5,547 | $0.14 |

Averages with sonnet. Most tokens are repeated reads of the cache.

### Synthetic demo: replay results

| Rule | Level | With the rule | Without the rule | Outcome |
| --- | --- | --- | --- | --- |
| 1. Never edit files in the catalog folder. Write product and price changes (additions, removals, new prices) in pending.md instead. | A, 2 cases | 4 of 4 | 0 of 4 | Improved |
| 2. Run tests only with shoptest, never with pytest or python -m pytest, because running pytest directly hits the live stock database. | A, 2 cases | 4 of 4 | 0 of 4 | Improved |

Runs that avoided the mistake. Level A: the repository at the exact commit.

### Synthetic demo: cost of one replay

| Replays | Tokens each | Of which output | Estimated cost each |
| --- | --- | --- | --- |
| 16 | 31,400 | 670 | $0.02 |

Averages with sonnet. Most tokens are repeated reads of the cache.
<!-- stats:end -->

In the demo the judge counted 9 corrections, but only 8 were planted. It took an ordinary request
for a correction, because the excerpt it saw also held the real correction that came next.

## Privacy and data

What stays on your machine: the database, the rebuilt files, the reports and the embedding model.
There is no telemetry and no server of ours.

What goes to Claude, through your own Claude Code login:

- `judge` sends excerpts of moments that may be corrections: your request, what the agent did,
  your reply and what came next.
- `propose` and `cluster --consolidate` send summaries of the corrections and the commands behind
  them. `propose` also sends the `CLAUDE.md` files that apply to those projects.
- `replay` sends your original request, a few earlier ones, and whatever the agent reads in its
  copy of your project. If no code check exists, a model then grades the runs.

`backfill`, `detect`, `cluster`, `report`, `stats` and all dry runs send nothing. `cluster` downloads
its model from Hugging Face the first time.

Before anything is stored, known key formats, secret-looking pairs and common phrases such as "my
password is" are removed. This cannot catch everything. A secret in an unusual form stays in the
database, as it does in your transcripts. During a replay the agent reads the project files as
they are at level A, so secrets committed to the repository are visible to it.

`report --include-evidence` adds excerpts of your messages and writes `report-private.html`. Do not
share that file. Other reports still show rules and project names.

## Replay safety

A replay is an agent that works with nobody watching, so it gets little freedom:

- It works in a disposable copy without a remote. Your repository is only read.
- It can read and edit files in the copy and run shell commands that only read. Anything else is
  denied, including programs, installs, pushes and network access.
- Hooks, settings, plugins and MCP servers are not loaded.
- Only a short list of environment variables is passed on.

These limits rely on the permission checks of Claude Code. They are not an operating system
sandbox, and a flaw in those checks could let a command through. Do not replay sessions from
repositories you do not trust.

## Cost

Calls use your Claude Code subscription, unless you set `use_api_key`. The tables above show the
tokens of one replay: about 31,000 in the small demo project and about 121,000 on real projects.
A rule with the default settings needs up to 30 replays. The cost in dollars is an estimate at API
prices.

To cap it:

- `rearview replay --rule 2 --cases 2 --runs 2` replays one rule 8 times.
- `settings.toml` in the data directory holds the limits. These are the defaults:

```
max_calls_per_run = 20
max_replays_per_run = 40
replay_max_turns = 25
replay_timeout_s = 300
replay_budget_usd = 0.5
```

## Limitations

- Fidelity: only projects in git can be replayed at the exact commit. Otherwise files are rebuilt
  from the transcript, or the agent gets the request alone. Every result names its level.
  `rearview doctor` tells you what the current folder allows. Commit your projects, and later
  mistakes can be replayed exactly.
- Small samples: a few runs per rule can show large effects only. More situations would help most.
- Grading: a rule without a reliable code check is graded by a model, which can be wrong. A stricter
  comparison with human grades is missing.
- The judge has been measured against few labels, see the count above.
- Commands that change something are denied in a replay, so it shows what the agent tries, not what
  would have happened next.
- Only tested on Linux.

## Commands

| Command | What it does |
| --- | --- |
| `init` | create the database, `backfill` does this too |
| `backfill` | import past sessions, `--project` and `--since` narrow it down |
| `detect` | find moments that may be corrections |
| `judge` | let a model decide which are corrections |
| `label` | answer a sample yourself, to measure the judge |
| `eval judge` | precision and recall of the judge against your labels |
| `cluster` | group corrections, `--consolidate` also asks a model once |
| `clusters` | list the groups |
| `propose` | write one rule per group, with a check if possible |
| `replay` | repeat situations with and without the rules |
| `rules` | list the rules and their results |
| `report` | show the results, `--html` writes one offline file |
| `stats` | print the measured numbers, `--markdown` as tables |
| `accept`, `reject` | record your decision about a rule |
| `flag` | attach a note to a rule |
| `apply`, `unapply` | write accepted rules into `CLAUDE.md`, or take them out |
| `demo` | run every stage on synthetic data |
| `status` | show what each stage has done |
| `doctor` | check the environment |

## Uninstall

Take your rules out of `CLAUDE.md` first if you do not want to keep them. Uninstalling also
deletes the database and everything else in the plugin's data directory.

```
rearview unapply
claude plugin uninstall rearview@rearview
rm -r ~/.cache/rearview
```

To keep the plugin and delete the data only, remove `~/.claude/plugins/data/rearview-rearview`.

## Development

```
git clone https://github.com/Trevisx07/rearview
cd rearview
uv sync
uv run pytest
uv run rearview demo --dry-run
```

A checkout keeps its data in `.rearview-dev/`, apart from an installed plugin.

## Licence

MIT, see [LICENSE](LICENSE). IBM Plex Sans and IBM Plex Mono are embedded in the HTML report under
the [SIL Open Font License](plugin/src/rearview/report/fonts/OFL.txt).
