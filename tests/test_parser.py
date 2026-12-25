from typing import Any

import pytest

from rearview.backfill.parser import ParseReport, TranscriptParser
from rearview.models import DeniedBy, Event, EventKind, PromptOrigin, Source
from transcripts import PROJECT, REJECTED, TranscriptBuilder


def parse(builder: TranscriptBuilder) -> tuple[list[Event], ParseReport]:
    parser = TranscriptParser(project=PROJECT)
    events = list(parser.parse(line.encode() for line in builder.lines))
    return events, parser.report


def only(builder: TranscriptBuilder) -> Event:
    [event], _ = parse(builder)
    return event


def test_human_prompt() -> None:
    event = only(TranscriptBuilder().prompt("no, use pnpm"))
    assert event.kind is EventKind.USER_PROMPT
    assert event.source is Source.TRANSCRIPT
    assert event.payload.fields == {"text": "no, use pnpm"}
    assert event.prompt_origin is PromptOrigin.HUMAN
    assert (event.record_id, event.moment_key) == ("s1-0", "prompt:p1")
    assert (event.project, event.cwd, event.git_branch) == (PROJECT, PROJECT, "main")
    assert event.occurred_at == "2026-12-01T10:00:00.000Z"


def test_prompt_without_prompt_id_has_no_shared_moment() -> None:
    assert only(TranscriptBuilder().prompt("hi", prompt_id=None)).moment_key == "record:s1-0"


def test_prompt_with_image_keeps_its_text() -> None:
    blocks = [{"type": "text", "text": "like this"}, {"type": "image", "source": {}}]
    event = only(TranscriptBuilder().prompt("", message={"content": blocks}))
    assert event.payload.fields == {"text": "like this\n[image]"}


def test_automated_turn_is_labelled() -> None:
    event = only(TranscriptBuilder().prompt("agent report", origin={"kind": "peer"}, isMeta=True))
    assert event.prompt_origin is PromptOrigin.AUTOMATED


def test_slash_command_is_stored_as_typed() -> None:
    text = (
        "<command-message>deploy</command-message>\n<command-name>/deploy</command-name>\n"
        "<command-args>staging</command-args>"
    )
    event = only(TranscriptBuilder().prompt(text, origin=None))
    assert event.prompt_origin is PromptOrigin.COMMAND
    assert event.payload.fields == {"text": "/deploy staging"}


def test_prompt_from_a_version_without_origin_is_unknown() -> None:
    event = only(TranscriptBuilder().prompt("use pnpm", origin=None))
    assert event.prompt_origin is PromptOrigin.UNKNOWN


@pytest.mark.parametrize(
    "fields",
    [
        {"isMeta": True},
        {"isCompactSummary": True},
        {"isVisibleInTranscriptOnly": True},
        {"isSidechain": True, "agentId": "a1"},
        {"message": {"content": "<local-command-stdout>x</local-command-stdout>"}},
        {"message": {"content": "<bash-input>ls</bash-input>"}},
    ],
)
def test_text_the_user_did_not_write_is_skipped(fields: dict[str, Any]) -> None:
    events, report = parse(TranscriptBuilder().prompt("x", origin=None, **fields))
    assert events == []
    assert report.unreadable == 0


def test_message_queued_during_a_turn_is_a_human_prompt() -> None:
    attachment = {
        "type": "queued_command",
        "commandMode": "prompt",
        "origin": {"kind": "human"},
        "prompt": "stop, use pnpm",
        "source_uuid": "q1",
    }
    builder = TranscriptBuilder().prompt("go").add("attachment", attachment=attachment)
    events, _ = parse(builder)
    queued = events[1]
    assert (queued.kind, queued.record_id) == (EventKind.USER_PROMPT, "q1")
    assert queued.prompt_id == "p1"
    assert queued.prompt_origin is PromptOrigin.HUMAN


def test_queued_notification_is_skipped() -> None:
    attachment = {"type": "queued_command", "commandMode": "task-notification", "prompt": "done"}
    assert parse(TranscriptBuilder().add("attachment", attachment=attachment))[0] == []


def test_successful_tool_call_joins_input_and_output() -> None:
    event = only(TranscriptBuilder().calls("t1").result("t1", "passed"))
    assert event.kind is EventKind.TOOL_SUCCEEDED
    assert (event.tool_name, event.tool_use_id) == ("Bash", "t1")
    assert event.payload.fields == {"input": '{"command": "npm test"}', "output": "passed"}
    assert event.record_id == event.moment_key == "tool:t1"
    assert event.input_hash is not None


def test_tool_output_blocks_are_flattened() -> None:
    blocks = [{"type": "text", "text": "see"}, {"type": "image", "source": {"data": "AAAA"}}]
    event = only(TranscriptBuilder().calls("t1").result("t1", blocks))
    assert event.payload.fields["output"] == "see\n[image]"


def test_failed_tool_call() -> None:
    event = only(TranscriptBuilder().calls("t1").result("t1", "Exit code 1", is_error=True))
    assert event.kind is EventKind.TOOL_FAILED


@pytest.mark.parametrize(
    ("denial", "denied_by"),
    [
        ({"toolDenialKind": "user-rejected"}, DeniedBy.USER),
        ({"toolUseResult": "User rejected tool use"}, DeniedBy.USER),
        (
            {
                "toolDenialKind": "user-rejected",
                "permissionDecision": {"decision": "reject", "source": "config"},
            },
            DeniedBy.UNATTENDED,
        ),
        ({"toolDenialKind": "automode-blocked"}, DeniedBy.AUTO_MODE),
        ({"toolDenialKind": "automode-unavailable"}, DeniedBy.AUTO_MODE),
        ({"toolDenialKind": "permission-rule"}, DeniedBy.RULE),
        ({"toolDenialKind": "added-next-year"}, DeniedBy.UNKNOWN),
    ],
)
def test_denied_tool_call(denial: dict[str, Any], denied_by: DeniedBy) -> None:
    event = only(TranscriptBuilder().calls("t1").result("t1", REJECTED, is_error=True, **denial))
    assert (event.kind, event.denied_by) == (EventKind.TOOL_DENIED, denied_by)


def test_feedback_typed_with_a_denial_is_kept() -> None:
    builder = TranscriptBuilder().calls("t1")
    builder.result(
        "t1", REJECTED, is_error=True, toolDenialKind="user-rejected", userFeedback="use pnpm"
    )
    assert only(builder).payload.fields["feedback"] == "use pnpm"


def test_subagent_tool_calls_keep_their_agent() -> None:
    builder = TranscriptBuilder(isSidechain=True, agentId="a1").calls("t1").result("t1")
    assert only(builder).agent_id == "a1"


@pytest.mark.parametrize("suffix", ["", " for tool use"])
def test_interrupt(suffix: str) -> None:
    text = f"[Request interrupted by user{suffix}]"
    event = only(TranscriptBuilder().prompt(text, origin=None))
    assert (event.kind, event.moment_key) == (EventKind.INTERRUPTED, "interrupt:p1")


def test_final_answer_ends_the_turn() -> None:
    builder = TranscriptBuilder().prompt("go").says("Looking.", "tool_use").says("Done.")
    events, _ = parse(builder)
    assert [event.kind for event in events] == [EventKind.USER_PROMPT, EventKind.TURN_ENDED]
    assert events[1].payload.fields == {"text": "Done."}
    assert events[1].moment_key == "turn:p1"


def test_resumed_copy_belongs_to_the_session_it_came_from() -> None:
    event = only(TranscriptBuilder("copy").prompt("hi", session_id="original"))
    assert event.session_id == "original"


def test_damage_is_counted_and_skipped() -> None:
    builder = (
        TranscriptBuilder()
        .raw('{"type": "user", "mess')
        .raw("[]")
        .raw("")
        .add("hologram")
        .add("mode")
        .add("user", message="not an object")
        .add("user", message={"content": [7, {"type": "tool_result"}]})
        .prompt("bad time", timestamp="yesterday")
        .prompt("no id", uuid=None)
        .prompt("survivor")
    )
    events, report = parse(builder)
    assert [event.payload.fields["text"] for event in events] == ["survivor"]
    assert report.unreadable == 6
    assert dict(report.unknown_types) == {"hologram": 1}


def test_secrets_never_reach_an_event() -> None:
    secret = "ghp_" + "Z" * 36
    builder = TranscriptBuilder().prompt(f"token {secret}").calls("t1", f"curl {secret}")
    events, _ = parse(builder.result("t1", secret))
    assert len(events) == 2
    assert secret not in repr(events)
