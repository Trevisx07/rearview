import pytest

from rearview.detection.heuristics import (
    HEURISTICS,
    HumanDenial,
    Pushback,
    RepeatedInstruction,
    RevertedEdit,
    UserInterrupt,
)
from rearview.detection.timeline import SessionTimeline
from rearview.models import DeniedBy, PromptOrigin
from rearview.storage.moments import ProjectPrompt
from timelines import TimelineBuilder


def session(builder: TimelineBuilder, *earlier: str) -> SessionTimeline:
    before = [ProjectPrompt("2026-11-01T00:00:00.000Z", text) for text in earlier]
    return SessionTimeline(builder.moments, [*before, *builder.prompts])


def test_registry_ids_are_unique_and_versioned() -> None:
    ids = [heuristic.id for heuristic in HEURISTICS]
    assert len(set(ids)) == len(ids) == 5
    assert all(heuristic.version >= 1 for heuristic in HEURISTICS)


def test_interrupt_points_at_the_message_that_follows() -> None:
    builder = TimelineBuilder().user("go").tool("Bash", command="npm i").interrupt().user("pnpm")
    assert list(UserInterrupt().find(session(builder))) == [3]


def test_interrupt_without_a_message_points_at_itself() -> None:
    builder = TimelineBuilder().user("go").interrupt()
    assert list(UserInterrupt().find(session(builder))) == [1]


def test_denial_and_interrupt_of_one_moment_share_an_anchor() -> None:
    silent = session(TimelineBuilder().user("go").denied().interrupt())
    assert list(HumanDenial().find(silent)) == list(UserInterrupt().find(silent)) == [1]
    spoken = session(TimelineBuilder().user("go").denied().interrupt().user("use pnpm"))
    assert list(HumanDenial().find(spoken)) == list(UserInterrupt().find(spoken)) == [3]


def test_denial_with_feedback_is_its_own_correction() -> None:
    builder = TimelineBuilder().user("go").denied(feedback="use pnpm").tool("Bash").answer()
    assert list(HumanDenial().find(session(builder.user("thanks")))) == [1]


@pytest.mark.parametrize("by", [DeniedBy.UNATTENDED, DeniedBy.AUTO_MODE, DeniedBy.RULE])
def test_denials_nobody_made_are_ignored(by: DeniedBy) -> None:
    assert list(HumanDenial().find(session(TimelineBuilder().user("go").denied(by)))) == []


@pytest.mark.parametrize(
    "text",
    [
        "no, use pnpm",
        "No use pnpm",
        "don't touch the config",
        "dont do that",
        "stop",
        "I said run the tests first",
        "i already told you to use bun",
        "why did you edit the lockfile?",
        "that's not what I asked for",
        "you forgot the tests",
        "please use bun instead of npm",
        "undo that",
        "this is wrong",
        "still not working",
        "you should have asked first",
        "please revert the last change",
    ],
)
def test_pushback_after_agent_action(text: str) -> None:
    builder = TimelineBuilder().user("go").tool("Bash", command="npm i").answer().user(text)
    assert list(Pushback().find(session(builder))) == [3]


@pytest.mark.parametrize(
    "text",
    ["looks good, now add a readme", "thanks", "Now write the notes page", "add a stop button"],
)
def test_ordinary_follow_up_is_not_pushback(text: str) -> None:
    builder = TimelineBuilder().user("go").tool("Bash", command="npm i").answer().user(text)
    assert list(Pushback().find(session(builder))) == []


def test_pushback_needs_something_to_push_against() -> None:
    assert list(Pushback().find(session(TimelineBuilder().user("don't use npm here")))) == []


def test_pasted_text_does_not_count_as_pushback() -> None:
    pasted = 'look at this <pasted_content id="1">\nno, stop, wrong\n</pasted_content id="1">'
    builder = TimelineBuilder().user("go").answer().user(pasted)
    assert list(Pushback().find(session(builder))) == []


def test_automated_prompts_are_never_pushback() -> None:
    builder = TimelineBuilder().user("go").answer().user("no, wrong", PromptOrigin.AUTOMATED)
    assert list(Pushback().find(session(builder))) == []


def edit(builder: TimelineBuilder, old: str, new: str) -> TimelineBuilder:
    return builder.tool("Edit", file_path="/a.py", old_string=old, new_string=new)


def test_edit_undone_after_a_message_points_at_that_message() -> None:
    builder = edit(TimelineBuilder().user("go"), "a", "b").answer().user("put it back")
    assert list(RevertedEdit().find(session(edit(builder, "b", "a")))) == [3]


def test_agent_undoing_its_own_edit_is_not_a_correction() -> None:
    builder = edit(edit(TimelineBuilder().user("go"), "a", "b"), "b", "a")
    assert list(RevertedEdit().find(session(builder))) == []


@pytest.mark.parametrize(
    "command",
    [
        "git checkout -- a.py",
        "git checkout a.py",
        "git checkout HEAD~1 a.py",
        "git restore a.py",
        "git revert HEAD",
        "git reset --hard",
    ],
)
def test_git_undo_after_edits_counts_as_a_revert(command: str) -> None:
    builder = edit(TimelineBuilder().user("go"), "a", "b").answer().user("hmm")
    assert list(RevertedEdit().find(session(builder.tool("Bash", command=command)))) == [3]


def test_git_undo_of_a_written_file_counts() -> None:
    builder = TimelineBuilder().user("go").tool("Write", file_path="/a.py", content="x").answer()
    builder.user("no").tool("Bash", command="git checkout a.py")
    assert list(RevertedEdit().find(session(builder))) == [3]


def test_switching_branch_after_edits_is_not_an_undo() -> None:
    builder = edit(TimelineBuilder().user("go"), "a", "b").answer().user("now the other branch")
    builder.tool("Bash", command="git checkout feature/a")
    assert list(RevertedEdit().find(session(builder))) == []


def test_git_undo_without_earlier_edits_is_ignored() -> None:
    builder = TimelineBuilder().user("go").answer().user("clean up")
    builder.tool("Bash", command="git restore a.py")
    assert list(RevertedEdit().find(session(builder))) == []


def test_instruction_given_before_is_repeated() -> None:
    builder = TimelineBuilder().user("fix the bug. Always use pnpm for installs please")
    assert list(RepeatedInstruction().find(session(builder, "always use pnpm for installs"))) == [0]


def test_repetition_needs_an_earlier_instruction() -> None:
    builder = TimelineBuilder().user("Always use pnpm for installs")
    assert list(RepeatedInstruction().find(session(builder))) == []
    assert list(RepeatedInstruction().find(session(builder, "never delete my fixtures"))) == []


def test_resending_the_same_prompt_is_not_a_repeated_instruction() -> None:
    text = "Always use pnpm for installs and run the tests"
    builder = TimelineBuilder().user(text)
    assert list(RepeatedInstruction().find(session(builder, text))) == []
