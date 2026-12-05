from typing import cast

from openai_codex.generated.v2_all import (
    AgentMessageDeltaNotification,
    AgentMessageThreadItem,
    CodexErrorInfoValue,
    CommandExecutionThreadItem,
    ContextCompactionThreadItem,
    FileChangeThreadItem,
    ImageViewThreadItem,
    ItemCompletedNotification,
    ItemStartedNotification,
    McpToolCallThreadItem,
    MessagePhase,
    PlanThreadItem,
    ReasoningThreadItem,
    ThreadItem,
    TurnCompletedNotification,
    TurnStatus,
    WebSearchThreadItem,
)
from openai_codex.models import Notification
from pydantic import JsonValue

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


def _short(text: str, limit: int = 80) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


# Why: Codex's items become Ito's own words here and nowhere else, so another engine needs only
# its own translator.
class CodexTranslator:
    def __init__(self) -> None:
        self.done = False
        self._texts: set[str] = set()
        self._steps: set[str] = set()

    def take(self, notification: Notification) -> list[EngineEvent]:
        match notification.payload:
            case ItemStartedNotification(item=item):
                return self._started(item)
            case AgentMessageDeltaNotification(item_id=item, delta=delta) if item in self._texts:
                return [Text(text=delta)]
            case ItemCompletedNotification(item=item):
                return self._completed(item)
            case TurnCompletedNotification(turn=turn):
                self.done = True
                if turn.status is TurnStatus.interrupted:
                    return [Stopped()]
                if turn.status is TurnStatus.failed:
                    message = turn.error.message if turn.error else "The engine failed."
                    info = turn.error.codex_error_info if turn.error else None
                    limited = (
                        info is not None and info.root == CodexErrorInfoValue.usage_limit_exceeded
                    )
                    return [Failed(error=message, limited=limited)]
                return []
            case _:
                return []

    def _started(self, wrapped: ThreadItem) -> list[EngineEvent]:
        item = wrapped.root
        if isinstance(item, AgentMessageThreadItem):
            self._texts.add(item.id)
            kind = MessageKind.NOTE if item.phase is MessagePhase.commentary else MessageKind.REPLY
            return [TextStarted(kind=kind)]
        step = self._step(item)
        if step is None:
            return []
        self._steps.add(step.key)
        return [step]

    def _step(self, item: object) -> StepStarted | None:
        match item:
            case CommandExecutionThreadItem(id=key, command=command):
                return StepStarted(
                    key=key,
                    kind=StepKind.COMMAND,
                    title=_short(command),
                    facts={"command": command},
                )
            case McpToolCallThreadItem(id=key, tool=tool, arguments=arguments):
                title = tool.replace("_", " ").capitalize()
                facts: dict[str, JsonValue] = {"tool": tool, "arguments": _json(arguments)}
                return StepStarted(key=key, kind=StepKind.TOOL, title=title, facts=facts)
            case WebSearchThreadItem(id=key, query=query):
                return StepStarted(
                    key=key, kind=StepKind.WEB_SEARCH, title="Searched the web", detail=query
                )
            case FileChangeThreadItem(id=key):
                return StepStarted(key=key, kind=StepKind.FILE_CHANGE, title="Edited files")
            case ReasoningThreadItem(id=key):
                return StepStarted(key=key, kind=StepKind.THINKING, title="Thinking")
            case PlanThreadItem(id=key):
                return StepStarted(key=key, kind=StepKind.PLAN, title="Made a plan")
            case ImageViewThreadItem(id=key):
                return StepStarted(key=key, kind=StepKind.IMAGE_VIEW, title="Looked at an image")
            case ContextCompactionThreadItem(id=key):
                return StepStarted(key=key, kind=StepKind.COMPACTING, title="Tidying up its notes")
            case _:
                return None

    def _completed(self, wrapped: ThreadItem) -> list[EngineEvent]:
        item = wrapped.root
        if isinstance(item, AgentMessageThreadItem) and item.id in self._texts:
            return [TextEnded()]
        key = getattr(item, "id", None)
        if not isinstance(key, str) or key not in self._steps:
            return []
        events: list[EngineEvent] = []
        failed = False
        match item:
            case CommandExecutionThreadItem(exit_code=code, aggregated_output=output):
                failed = code not in (None, 0)
                facts: dict[str, JsonValue] = {"exit_code": code, "output": (output or "")[-2_000:]}
                events.append(StepUpdated(key=key, facts=facts))
            case McpToolCallThreadItem(error=error):
                failed = error is not None
            case ReasoningThreadItem(summary=summary) if summary:
                events.append(StepUpdated(key=key, detail=_short(summary[0], 200)))
            case _:
                pass
        events.append(StepEnded(key=key, failed=failed))
        return events


def _json(value: object) -> JsonValue:
    # Why: a tool's arguments come as whatever JSON Codex parsed; anything else is shown as text.
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in cast("dict[object, object]", value).items()}
    if isinstance(value, list):
        return [_json(v) for v in cast("list[object]", value)]
    return str(value)
