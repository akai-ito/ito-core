"""Codex's notifications, as the SDK delivers them, become Ito's engine events."""

from typing import Any, cast

from openai_codex.generated.v2_all import (
    AgentMessageDeltaNotification,
    ItemCompletedNotification,
    ItemStartedNotification,
    TurnCompletedNotification,
)
from openai_codex.models import Notification, NotificationPayload
from pydantic import BaseModel

from ito.engine.codex_events import CodexTranslator
from ito.engine.events import (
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
        "commandActions": [],
        "status": "inProgress",
    }
    [step] = translate.take(started(command))
    assert step == StepStarted(
        key="c", kind=StepKind.COMMAND, title="rg dentist", facts={"command": "rg dentist"}
    )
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
