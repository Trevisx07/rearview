from rearview.detection.timeline import SessionTimeline
from rearview.detection.window import MAX_WINDOW_CHARS, build_window
from rearview.models import EventKind
from timelines import TimelineBuilder


def window(builder: TimelineBuilder, anchor: int) -> str:
    return build_window(SessionTimeline(builder.moments, []), anchor)


def test_window_tells_the_story_in_order() -> None:
    builder = (
        TimelineBuilder()
        .user("add the date library")
        .tool("Bash", command="npm install dayjs")
        .tool("Edit", file_path="/src/a.ts", old_string="x", new_string="import dayjs")
        .answer("Installed with npm.")
        .user("no, we use pnpm here")
        .tool("Bash", EventKind.TOOL_FAILED, command="pnpm add dayjs")
        .answer("Switched to pnpm.")
        .user("great")
    )
    assert window(builder, 4) == (
        "REQUEST\nadd the date library\n\n"
        "AGENT DID\n- Bash: npm install dayjs\n- Edit: /src/a.ts, new text: import dayjs\n"
        "Agent said: Installed with npm.\n\n"
        "USER THEN\nno, we use pnpm here\n\n"
        "WHAT HAPPENED NEXT\n- Bash (failed): pnpm add dayjs\nAgent said: Switched to pnpm.\n"
        "User said: great"
    )


def test_stop_without_words_is_described() -> None:
    builder = TimelineBuilder().user("go").denied(command="npm i").interrupt()
    text = window(builder, 1)
    assert "USER THEN\nBash (denied by the user): npm i\n[no message]" in text
    interrupted = window(TimelineBuilder().user("go").interrupt(), 1)
    assert "USER THEN\n[interrupted the agent without a message]" in interrupted


def test_denial_and_interrupt_before_the_message_are_visible() -> None:
    builder = TimelineBuilder().user("go").denied(command="npm i").interrupt().user("use pnpm")
    text = window(builder, 3)
    assert "- Bash (denied by the user): npm i\n- [user interrupted]" in text


def test_denial_feedback_is_the_correction() -> None:
    builder = TimelineBuilder().user("go").denied(feedback="use pnpm", command="npm i")
    assert "USER THEN\nBash (denied by the user): npm i\nuse pnpm" in window(builder, 1)


def test_first_prompt_has_no_history() -> None:
    assert window(TimelineBuilder().user("always use pnpm"), 0).startswith("REQUEST\n[none]")


def test_huge_sessions_stay_within_the_cap() -> None:
    builder = TimelineBuilder().user("r" * 9000)
    for _ in range(50):
        builder.tool("Bash", command="c" * 900)
    builder.answer("a" * 9000).user("no " * 5000)
    for _ in range(50):
        builder.tool("Bash", command="c" * 900)
    text = window(builder.answer("b" * 9000), 52)
    assert len(text) <= MAX_WINDOW_CHARS
    assert "earlier actions" in text
    assert "USER THEN\nno no" in text


def test_secret_that_appears_only_when_lines_are_joined_is_redacted() -> None:
    builder = TimelineBuilder().user("go").tool("Bash", command="echo password is\n\n\n\n\nhunter")
    builder.user("no")
    assert "hunter" not in build_window(SessionTimeline(builder.moments, ()), 2)
