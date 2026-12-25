# Changelog

## 0.1.0, 2026-12-25

First version.

- Records new Claude Code sessions through hooks and imports past ones from transcripts.
- Finds corrections with heuristics and a model, and groups those that imply the same rule.
- Proposes one rule per group, with a code check where tool calls can show the mistake.
- Replays the original situations with and without the rule, at a stated fidelity level.
- Reports in the terminal and as one offline HTML file.
- Records your decision about a rule. Edits `CLAUDE.md` only after showing the change and asking.
- Includes a synthetic demo as a control for the method.
