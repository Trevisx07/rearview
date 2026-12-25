"""Judges the synthetic cases with the real CLI. Costs one call per batch, so run it by hand.

uv run python tests/live/measure_judge.py --batch 24 --model haiku [--default-system-prompt]
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from judge_cases import CASES, JudgeCase
from rearview import config
from rearview.judge import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    VERDICT_SCHEMA,
    read_verdicts,
    render_cases,
)
from rearview.llm import ClaudeCli, LlmClient, LlmRequest
from rearview.storage.connection import open_database
from rearview.storage.llm_calls import LlmCallRepository
from rearview.storage.verdicts import Verdict


def problems(case: JudgeCase, verdict: Verdict | None) -> str:
    if verdict is None:
        return "no answer"
    if verdict.is_correction != case.is_correction:
        return f"is_correction is {verdict.is_correction}"
    rule = verdict.canonical_rule.lower()
    if bool(rule) != bool(case.rule_words):
        return f"unexpected rule: {rule!r}" if rule else "missing rule"
    missing = [word for word in case.rule_words if word not in rule]
    return f"rule lacks {missing}: {rule!r}" if missing else ""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", type=int, default=len(CASES))
    parser.add_argument("--model", default="haiku")
    parser.add_argument("--default-system-prompt", action="store_true")
    arguments = parser.parse_args()
    home = config.resolve_home(os.environ)
    with open_database(home / config.DATABASE_NAME, config.CLI_BUSY_TIMEOUT_MS) as conn:
        transport = ClaudeCli(home / config.SCRATCH_DIR_NAME, os.environ)
        client = LlmClient(transport, LlmCallRepository(conn), max_calls=len(CASES))
        failures = 0
        for start in range(0, len(CASES), arguments.batch):
            batch = CASES[start : start + arguments.batch]
            cases = render_cases([case.window for case in batch])
            keep_default = arguments.default_system_prompt
            request = LlmRequest(
                purpose="judge-synthetic",
                model=arguments.model,
                prompt_version=PROMPT_VERSION + ("+default-system" if keep_default else ""),
                items=len(batch),
                system_prompt=None if keep_default else SYSTEM_PROMPT,
                prompt=f"{SYSTEM_PROMPT}\n\n{cases}" if keep_default else cases,
                schema=VERDICT_SCHEMA,
            )
            keys = [str(start + offset) for offset in range(len(batch))]
            verdicts = {v.window_hash: v for v in read_verdicts(client.complete(request), keys)}
            for key, case in zip(keys, batch, strict=True):
                problem = problems(case, verdicts.get(key))
                failures += bool(problem)
                if problem:
                    print(f"case {key} ({case.user[:50]!r}): {problem}")
        print(f"{len(CASES) - failures} of {len(CASES)} synthetic cases pass")
        rows = conn.execute(
            "SELECT model, items, input_tokens + cache_creation_tokens + cache_read_tokens,"
            " output_tokens, cost_usd, duration_ms, error FROM llm_calls"
            " WHERE prompt_version = ? AND items = ? ORDER BY call_id DESC LIMIT ?",
            (request.prompt_version, arguments.batch, -(-len(CASES) // arguments.batch)),
        ).fetchall()
        for row in rows:
            print(tuple(row))
        tokens_in, tokens_out = (sum(row[column] for row in rows) for column in (2, 3))
        print(f"per case: {tokens_in / len(CASES):.0f} in, {tokens_out / len(CASES):.0f} out")


if __name__ == "__main__":
    main()
