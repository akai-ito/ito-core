"""Codex's notifications, as the SDK delivers them, become Ito's engine events."""

from typing import Any, cast

from openai_codex.generated.v2_all import (
    AgentMessageDeltaNotification,
    ItemCompletedNotification,
    ItemStartedNotification,
    TurnCompletedNotification,
    TurnPlanUpdatedNotification,
)
from openai_codex.models import Notification, NotificationPayload
from pydantic import BaseModel, JsonValue

from ito.engine.codex_events import CodexTranslator
from ito.engine.events import (
    EngineEvent,
    Failed,
    MessageKind,
    StepEnded,
    StepKind,
    StepStarted,
    StepUpdated,
    Stopped,
    Text,
    TextEnded,
    TextStarted,
)

ids = {"threadId": "th", "turnId": "tu"}


def note(method: str, model: type[BaseModel], body: dict[str, Any]) -> Notification:
    payload = cast("NotificationPayload", model.model_validate(ids | body))
    return Notification(method=method, payload=payload)


def started(item: dict[str, Any]) -> Notification:
    return note("item/started", ItemStartedNotification, {"item": item, "startedAtMs": 0})


def completed(item: dict[str, Any]) -> Notification:
    return note("item/completed", ItemCompletedNotification, {"item": item, "completedAtMs": 0})


def turn(status: str, error: dict[str, Any] | None = None) -> Notification:
    body: dict[str, Any] = {"id": "tu", "items": [], "status": status, "error": error}
    return note("turn/completed", TurnCompletedNotification, {"turn": body})


def test_commentary_is_a_note_and_the_rest_a_reply() -> None:
    translate = CodexTranslator()
    commentary = {"type": "agentMessage", "id": "a", "text": "", "phase": "commentary"}
    final = {"type": "agentMessage", "id": "b", "text": "", "phase": "final_answer"}
    delta = {"itemId": "b", "delta": "Tuesday"}
    assert translate.take(started(commentary)) == [TextStarted(kind=MessageKind.NOTE)]
    assert translate.take(started(final)) == [TextStarted(kind=MessageKind.REPLY)]
    deltas = note("item/agentMessage/delta", AgentMessageDeltaNotification, delta)
    assert translate.take(deltas) == [Text(text="Tuesday")]
    assert translate.take(completed(final)) == [TextEnded()]


def test_a_failed_command_is_a_failed_step() -> None:
    translate = CodexTranslator()
    command: dict[str, Any] = {
        "type": "commandExecution",
        "id": "c",
        "command": "rg dentist",
        "cwd": "/w",
        "commandActions": [
            {"type": "search", "command": "rg dentist", "query": "dentist", "path": None},
            {"type": "unknown", "command": "rg dentist"},
        ],
        "status": "inProgress",
    }
    [step] = translate.take(started(command))
    actions: list[JsonValue] = [{"type": "search", "query": "dentist"}, {"type": "run"}]
    facts: dict[str, JsonValue] = {"command": "rg dentist", "cwd": "/w", "actions": actions}
    assert step == StepStarted(key="c", kind=StepKind.COMMAND, title="rg dentist", facts=facts)
    done: dict[str, Any] = command | {
        "status": "failed",
        "exitCode": 1,
        "aggregatedOutput": "nothing found",
    }
    assert translate.take(completed(done)) == [
        StepUpdated(key="c", facts={"exit_code": 1, "output": "nothing found"}),
        StepEnded(key="c", failed=True),
    ]


def test_how_the_turn_ended() -> None:
    assert CodexTranslator().take(turn("completed")) == []
    assert CodexTranslator().take(turn("interrupted")) == [Stopped()]
    failed = turn("failed", {"message": "Usage limit reached."})
    assert CodexTranslator().take(failed) == [Failed(error="Usage limit reached.")]


def facts_of(events: list[EngineEvent]) -> dict[str, Any]:
    step = events[0]
    assert isinstance(step, StepStarted | StepUpdated)
    return step.facts


def test_steps_carry_what_the_app_groups_and_titles_them_by() -> None:
    translate = CodexTranslator()
    search = {"type": "webSearch", "id": "w", "query": "Kiln menu", "action": None}
    opened = search | {"action": {"type": "openPage", "url": "https://kiln.example/menu"}}
    changes = [
        {"path": "plan.md", "kind": {"type": "add"}, "diff": "+one\n+two"},
        {"path": "a.md", "kind": {"type": "update", "move_path": "b.md"}, "diff": "-x\n+y"},
    ]
    edit = {"type": "fileChange", "id": "f", "changes": changes, "status": "inProgress"}
    tool = {
        "type": "mcpToolCall",
        "id": "t",
        "server": "ito",
        "tool": "send_mail",
        "arguments": {"to": "clara@example.com"},
        "status": "inProgress",
    }
    thinking: dict[str, Any] = {"type": "reasoning", "id": "r", "summary": []}
    plan = {
        "explanation": "Two steps",
        "plan": [{"step": "Read", "status": "completed"}, {"step": "Write", "status": "pending"}],
    }
    assert facts_of(translate.take(started(search))) == {"query": "Kiln menu"}
    assert translate.take(completed(opened))[0] == StepUpdated(
        key="w", facts={"query": "Kiln menu", "url": "https://kiln.example/menu"}
    )
    files = facts_of(translate.take(started(edit)))["files"]
    assert files == [
        {"path": "plan.md", "change": "added", "lines_added": 2, "lines_removed": 0},
        {"path": "b.md", "change": "moved", "from": "a.md", "lines_added": 1, "lines_removed": 1},
    ]
    assert facts_of(translate.take(started(tool))) == {
        "tool": "send_mail",
        "arguments": {"to": "clara@example.com"},
        "capability": "ito",
        "operation": "send_mail",
    }
    translate.take(started(thinking))
    summary = {"summary": ["**Checking the week**\n\nTuesday looks free."]}
    assert facts_of(translate.take(completed(thinking | summary))) == {
        "summary": "**Checking the week**\n\nTuesday looks free.",
        "heading": "Checking the week",
    }
    planned = translate.take(note("turn/plan/updated", TurnPlanUpdatedNotification, plan))
    assert facts_of(planned) == {
        "explanation": "Two steps",
        "items": [{"text": "Read", "state": "done"}, {"text": "Write", "state": "pending"}],
    }
