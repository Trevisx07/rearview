"""Cheap signs that the user corrected the agent. The judge removes false alarms later.

Raise the version of a heuristic whenever its behaviour changes, so that past sessions are
searched again.
"""

import re
from collections.abc import Iterator, Sequence
from functools import lru_cache
from pathlib import PurePath
from typing import Protocol

from rearview.detection.timeline import TOOL_KINDS, SessionTimeline, tool_input
from rearview.models import DeniedBy, EventKind
from rearview.storage.moments import Moment

_PASTED = re.compile(
    r"<pasted_content\b.*?(?:</pasted_content[^>]*>|\Z)|```.*?(?:```|\Z)", re.DOTALL
)


class Heuristic(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def version(self) -> int: ...

    def find(self, session: SessionTimeline) -> Iterator[int]:
        """Yield the index of each moment that may carry a correction."""
        ...


class UserInterrupt:
    id = "user_interrupt"
    version = 1

    def find(self, session: SessionTimeline) -> Iterator[int]:
        for index, moment in enumerate(session.moments):
            if moment.kind is EventKind.INTERRUPTED:
                yield session.correction_anchor(index)


class HumanDenial:
    id = "human_denial"
    version = 1

    def find(self, session: SessionTimeline) -> Iterator[int]:
        for index, moment in enumerate(session.moments):
            if moment.denied_by is DeniedBy.USER:
                yield session.correction_anchor(index)


class Pushback:
    """A message that objects, sent right after the agent did something."""

    id = "pushback"
    version = 1

    _SEARCHED_CHARS = 400
    _OPENING = re.compile(
        r"\W*(?:(?:hey|ok|okay|but|and|please|bro|well|hmm)\W+)*"
        r"(?:no|nope|nah|not|stop|wait|hold on|don'?t|do not|never|wrong|undo|revert|actually)\b",
        re.IGNORECASE,
    )
    _ANYWHERE = re.compile(
        r"\b(?:i (?:already )?(?:said|told|asked|meant|wanted)|as i said|like i said"
        r"|why (?:did|are|do|would|have) you|why (?:didn'?t|don'?t|haven'?t) you"
        r"|(?:that|this|it)(?:'s| is|s)? (?:not|wrong|incorrect)|not what i|instead of|rather than"
        r"|you (?:forgot|missed|ignored|skipped|broke|removed|deleted|changed|didn'?t|did not"
        r"|should(?:n'?t| not| have)|were supposed)"
        r"|should (?:not )?have|still (?:not|wrong|broken|the same|doesn'?t|isn'?t|getting|fail)"
        r"|(?:undo|revert|put (?:it|that) back|roll (?:it )?back)|don'?t|do not|stop \w+ing"
        r"|wrong|incorrect|not (?:correct|right|working))\b",
        re.IGNORECASE,
    )

    def find(self, session: SessionTimeline) -> Iterator[int]:
        for index in session.human_prompts():
            agent_acted = any(
                moment.kind in TOOL_KINDS or moment.kind is EventKind.TURN_ENDED
                for moment in session.turn_before(index)
            )
            text = _own_words(session.moments[index])[: self._SEARCHED_CHARS]
            if agent_acted and (self._OPENING.match(text) or self._ANYWHERE.search(text)):
                yield index


class RevertedEdit:
    """An edit that was undone after the user spoke. Undoing without a message is not one."""

    id = "reverted_edit"
    version = 2

    _GIT_UNDO = re.compile(
        r"\bgit\s+(?:-C\s+\S+\s+)?"
        r"(?:revert\b|restore\b(?!.*--staged)|reset\b.*--hard|checkout\b.*\s--(?:\s|$))"
    )
    _CHECKOUT = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?checkout\b([^|;&\n]*)")

    def find(self, session: SessionTimeline) -> Iterator[int]:
        # A written file has no old text, so only git can undo it.
        edits: list[tuple[int, object, object, object]] = []
        for index, moment in enumerate(session.moments):
            if moment.kind is not EventKind.TOOL_SUCCEEDED:
                continue
            values = tool_input(moment)
            message = session.previous_human_prompt(index)
            if "old_string" in values and "new_string" in values:
                file, old, new = values.get("file_path"), values["old_string"], values["new_string"]
                undone = (at for at, *change in edits if change == [file, new, old])
                if message is not None and any(at < message for at in undone):
                    yield message
                edits.append((index, file, old, new))
            elif "content" in values and "file_path" in values:
                edits.append((index, values["file_path"], None, None))
            elif message is not None:
                turn_start = session.previous_human_prompt(message) or 0
                files = [str(file) for at, file, *_ in edits if turn_start <= at < message]
                if files and self._undoes(str(values.get("command", "")), files):
                    yield message

    def _undoes(self, command: str, files: Sequence[str]) -> bool:
        """git checkout also switches branches, so it counts only if it names an edited file."""
        if self._GIT_UNDO.search(command):
            return True
        names = {PurePath(file).name for file in files}
        return any(
            PurePath(word.strip("\"'")).name in names
            for match in self._CHECKOUT.finditer(command)
            for word in match[1].split()
        )


class RepeatedInstruction:
    """An instruction the user already gave in this project, in nearly the same words."""

    id = "repeated_instruction"
    version = 1

    _MIN_OVERLAP = 0.7

    def find(self, session: SessionTimeline) -> Iterator[int]:
        for index in session.human_prompts():
            moment = session.moments[index]
            text = _own_words(moment)
            instructions = _instructions(text)
            if not instructions:
                continue
            for earlier in session.project_prompts:
                if earlier.occurred_at >= moment.occurred_at:
                    break
                known = _instructions(_without_pasted(earlier.text))
                # The same prompt sent again is a retry, not an instruction that was ignored.
                if known and earlier.text.strip() != text and self._overlap(instructions, known):
                    yield index
                    break

    def _overlap(
        self, instructions: Sequence[frozenset[str]], known: Sequence[frozenset[str]]
    ) -> bool:
        return any(
            len(new & old) >= self._MIN_OVERLAP * len(new | old)
            for new in instructions
            for old in known
        )


HEURISTICS: tuple[Heuristic, ...] = (
    UserInterrupt(),
    HumanDenial(),
    Pushback(),
    RevertedEdit(),
    RepeatedInstruction(),
)

_INSTRUCTION = re.compile(
    r"\b(?:use|using|don'?t|do not|always|never|make sure|only|must|should|remember|avoid|keep"
    r"|without|instead|stop|no)\b",
    re.IGNORECASE,
)
# Longer prompts are briefs. They share boilerplate that would match by accident.
_MAX_INSTRUCTION_PROMPT = 1500
_MIN_WORDS, _MAX_WORDS = 3, 40


def _own_words(moment: Moment) -> str:
    return _without_pasted(moment.fields.get("text", ""))


def _without_pasted(text: str) -> str:
    return _PASTED.sub(" ", text).strip()


@lru_cache(maxsize=20_000)
def _instructions(text: str) -> tuple[frozenset[str], ...]:
    """Split a prompt into sentences and keep the word sets of those that instruct."""
    if len(text) > _MAX_INSTRUCTION_PROMPT:
        return ()
    sentences = (part for part in re.split(r"[.!?;\n]+", text) if _INSTRUCTION.search(part))
    words = (frozenset(re.findall(r"[\w'-]+", sentence.lower())) for sentence in sentences)
    return tuple(found for found in words if _MIN_WORDS <= len(found) <= _MAX_WORDS)
