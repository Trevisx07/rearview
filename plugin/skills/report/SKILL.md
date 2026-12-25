---
name: report
description: Show which corrections keep coming back and whether a rule fixes them
disable-model-invocation: true
allowed-tools:
  - Bash(uv run --quiet --no-project --no-config --python ">=3.11" "${CLAUDE_PLUGIN_ROOT}/scripts/cli.py" "${CLAUDE_PLUGIN_DATA}" status)
  - Bash(uv run --quiet --no-project --no-config --python ">=3.11" "${CLAUDE_PLUGIN_ROOT}/scripts/cli.py" "${CLAUDE_PLUGIN_DATA}" report)
  - Bash(uv run --quiet --no-project --no-config --python ">=3.11" "${CLAUDE_PLUGIN_ROOT}/scripts/cli.py" "${CLAUDE_PLUGIN_DATA}" report --html)
---

Run these three commands, one after the other:

1. `uv run --quiet --no-project --no-config --python ">=3.11" "${CLAUDE_PLUGIN_ROOT}/scripts/cli.py" "${CLAUDE_PLUGIN_DATA}" status`
2. `uv run --quiet --no-project --no-config --python ">=3.11" "${CLAUDE_PLUGIN_ROOT}/scripts/cli.py" "${CLAUDE_PLUGIN_DATA}" report`
3. `uv run --quiet --no-project --no-config --python ">=3.11" "${CLAUDE_PLUGIN_ROOT}/scripts/cli.py" "${CLAUDE_PLUGIN_DATA}" report --html`

Then tell the user, in short plain sentences:

- which stage is waiting, if status shows unfinished work, and the command that continues it
- for each rule without a decision: accept if it improved, reject if it got worse or its note says
  the cluster is mixed, otherwise say that the evidence does not settle it. Give the counts and
  the level with every result, exactly as printed
- where the HTML file is

Do not accept, reject, apply or replay anything yourself. Replays cost usage and accepting is the
user's decision. If a command fails, show its message and stop.
