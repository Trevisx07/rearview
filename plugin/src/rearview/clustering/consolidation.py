"""One model call that recognises rules which say the same thing in different words.

It only sees rules that distance left alone. It can add them to a cluster or group them, but it
cannot merge clusters or take members away. That is enforced here, not just asked for.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

from rearview.jsontypes import JsonObject, get_str
from rearview.llm import Completer, LlmRequest
from rearview.storage.consolidations import ConsolidationRepository, RuleGroup

PROMPT_VERSION = "consolidate-2"

_SYSTEM_PROMPT = """\
You receive short rules, each drawn from one moment where a developer corrected a coding agent.
Find rules that state the same instruction in different words.

Test each possible group like this. Write the one line for a rules file that covers the group.
Then check every rule in it: would an agent that follows your line have avoided that mistake?
Would the developer recognise it as the same complaint made again? Keep the rule only if both
are true. The objects may differ. "Do not add tests I did not ask for" and "Leave out extra log
output nobody requested" are the same complaint: no unrequested extras. But a shared topic is
not enough. "Run the tests before finishing" and "Do not delete tests" are both about tests and
are different instructions. Your line must stay specific enough to act on. "Do what the user
wants" covers everything and says nothing.

Look for such groups actively, including groups of three or more loose rules. Many rules will
still be one of a kind. Leave those out.

CLUSTERS are groups that exist already, each shown by its most typical rule. You may add loose
rules to a cluster. You must not combine clusters. LOOSE RULES are not in any group. You may
also put loose rules together in a new group. Use each loose rule at most once.

For each group return:
- cluster: the number of the existing cluster the rules join, or 0 for a new group
- rules: the numbers of the loose rules
- reason: the one instruction they share, at most 25 words

Return an empty list if there are no such groups."""

_SCHEMA: JsonObject = {
    "type": "object",
    "properties": {
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "cluster": {"type": "integer"},
                    "rules": {"type": "array", "items": {"type": "integer"}},
                    "reason": {"type": "string"},
                },
                "required": ["cluster", "rules", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["groups"],
    "additionalProperties": False,
}


@dataclass(frozen=True, slots=True)
class Placement:
    label: int
    reason: str


class Consolidator:
    """Without a model it only applies what an earlier call decided."""

    def __init__(self, store: ConsolidationRepository, llm: Completer | None) -> None:
        self._store = store
        self._llm = llm

    def groups(self, medoids: Sequence[str], loose: Sequence[str]) -> Sequence[RuleGroup]:
        if self._llm is None:
            return self._store.latest()
        if not loose:
            return []
        prompt = _render(medoids, loose)
        input_hash = hashlib.sha256(prompt.encode("utf-8", "replace")).hexdigest()
        known = self._store.find(input_hash)
        if known is not None:
            return known
        answer = self._llm.complete(
            LlmRequest(
                purpose="consolidate",
                model=self._store.model,
                prompt_version=self._store.prompt_version,
                items=len(loose),
                system_prompt=_SYSTEM_PROMPT,
                prompt=prompt,
                schema=_SCHEMA,
            )
        )
        found = read_groups(answer, medoids, loose)
        self._store.save(input_hash, found)
        return found


def _render(medoids: Sequence[str], loose: Sequence[str]) -> str:
    def numbered(rules: Sequence[str]) -> str:
        return "\n".join(f"{number}. {rule}" for number, rule in enumerate(rules, 1)) or "(none)"

    return f"CLUSTERS\n{numbered(medoids)}\n\nLOOSE RULES\n{numbered(loose)}"


def read_groups(
    answer: JsonObject, medoids: Sequence[str], loose: Sequence[str]
) -> list[RuleGroup]:
    """Keep what is well formed. A rule that was used before is ignored."""
    items = answer.get("groups")
    used: set[int] = set()
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        cluster, numbers = item.get("cluster"), item.get("rules")
        if not isinstance(cluster, int) or not 0 <= cluster <= len(medoids):
            continue
        fresh = [
            number
            for number in (numbers if isinstance(numbers, list) else [])
            if isinstance(number, int) and 1 <= number <= len(loose) and number not in used
        ]
        used.update(fresh)
        if fresh:
            found.append(
                RuleGroup(
                    joins=medoids[cluster - 1] if cluster else None,
                    rules=tuple(loose[number - 1] for number in dict.fromkeys(fresh)),
                    reason=get_str(item, "reason") or "",
                )
            )
    return found


def place_rules(
    rules: Sequence[str], labels: Sequence[int], groups: Sequence[RuleGroup], min_size: int
) -> dict[int, Placement]:
    """Decide where unlabelled rules go, by position. Labelled rules are never touched."""
    label_of = {rule: label for rule, label in zip(rules, labels, strict=True) if label >= 0}
    next_label = max(labels, default=-1) + 1
    placed: dict[int, Placement] = {}
    for group in groups:
        positions = [
            position
            for position, rule in enumerate(rules)
            if rule in group.rules and labels[position] < 0 and position not in placed
        ]
        if group.joins is not None:
            label = label_of.get(group.joins)
            if label is None:
                continue
        elif len(positions) >= min_size:
            label = next_label
            next_label += 1
        else:
            continue
        placed |= {position: Placement(label, group.reason) for position in positions}
    return placed
