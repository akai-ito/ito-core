import re
from typing import cast

from openai_codex.generated.v2_all import (
    AddPatchChangeKind,
    AgentMessageDeltaNotification,
    AgentMessageThreadItem,
    CodexErrorInfoValue,
    CommandAction,
    CommandExecutionThreadItem,
    ContextCompactionThreadItem,
    FileChangeThreadItem,
    FileUpdateChange,
    FindInPageWebSearchAction,
    ImageViewThreadItem,
    ItemCompletedNotification,
    ItemStartedNotification,
    ListFilesCommandAction,
    McpToolCallThreadItem,
    MessagePhase,
    OpenPageWebSearchAction,
    PlanThreadItem,
    ReadCommandAction,
    ReasoningThreadItem,
    SearchCommandAction,
    SearchWebSearchAction,
    ThreadItem,
    TurnCompletedNotification,
    TurnPlanStepStatus,
    TurnPlanUpdatedNotification,
    TurnStatus,
    UpdatePatchChangeKind,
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

type Facts = dict[str, JsonValue]
plan_key = "plan"
output_limit = 2_000


def _facts(**given: JsonValue) -> Facts:
    # Why: a fact Codex didn't give is left out, as main left it, never sent empty.
    return {key: value for key, value in given.items() if value not in (None, "", [])}


def _path(value: object) -> str:
    # Why: Codex wraps some paths in a model whose root is the path itself.
    root = getattr(value, "root", value)
    return str(root)


def _action(wrapped: CommandAction) -> Facts:
    match wrapped.root:
        case ReadCommandAction(path=path):
            return {"type": "read", "path": _path(path)}
        case SearchCommandAction(query=query, path=path):
            return {"type": "search"} | _facts(query=query, path=path)
        case ListFilesCommandAction(path=path):
            return {"type": "list"} | _facts(path=path)
        case _:
            return {"type": "run"}


def _counted(diff: str, sign: str) -> int:
    return sum(
        1 for line in diff.split("\n") if line.startswith(sign) and not line.startswith(sign * 3)
    )


def _file(change: FileUpdateChange) -> Facts:
    counts: Facts = {
        "lines_added": _counted(change.diff, "+"),
        "lines_removed": _counted(change.diff, "-"),
    }
    match change.kind.root:
        case AddPatchChangeKind():
            return {"path": change.path, "change": "added"} | counts
        case UpdatePatchChangeKind(move_path=moved) if moved:
            return {"path": moved, "change": "moved", "from": change.path} | counts
        case UpdatePatchChangeKind():
            return {"path": change.path, "change": "modified"} | counts
        case _:
            return {"path": change.path, "change": "deleted"} | counts


def _search(item: WebSearchThreadItem) -> Facts:
    action = None if item.action is None else item.action.root
    queries = action.queries if isinstance(action, SearchWebSearchAction) else None
    url = (
        action.url
        if isinstance(action, OpenPageWebSearchAction | FindInPageWebSearchAction)
        else None
    )
    pattern = action.pattern if isinstance(action, FindInPageWebSearchAction) else None
    given = _json(item.results or [])
    results: list[JsonValue] = [
        _facts(title=r.get("title"), url=r.get("url"))
        for r in (given if isinstance(given, list) else [])
        if isinstance(r, dict) and isinstance(r.get("url"), str)
    ]
    return _facts(
        query=item.query,
        queries=list(queries) if queries and len(queries) > 1 else None,
        url=url,
        pattern=pattern,
        results=results,
    )


def _thinking(summary: str) -> Facts:
    parts = [part for part in summary.split("\n\n") if part.startswith("**")]
    heading = re.search(r"\*\*([^*]+)\*\*", parts[-1]) if parts else None
    return _facts(summary=summary, heading=None if heading is None else heading.group(1))


_plan_states = {
    TurnPlanStepStatus.completed: "done",
    TurnPlanStepStatus.in_progress: "in_progress",
    TurnPlanStepStatus.pending: "pending",
}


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
        self._planned = False

    def take(self, notification: Notification) -> list[EngineEvent]:
        match notification.payload:
            case ItemStartedNotification(item=item):
                return self._started(item)
            case AgentMessageDeltaNotification(item_id=item, delta=delta) if item in self._texts:
                return [Text(text=delta)]
            case ItemCompletedNotification(item=item):
                return self._completed(item)
            case TurnPlanUpdatedNotification(explanation=explanation, plan=plan):
                items: list[JsonValue] = [
                    {"text": step.step, "state": _plan_states[step.status]} for step in plan
                ]
                facts = _facts(explanation=explanation, items=items)
                if self._planned:
                    return [StepUpdated(key=plan_key, facts=facts)]
                self._planned = True
                title = "Made a plan"
                return [StepStarted(key=plan_key, kind=StepKind.PLAN, title=title, facts=facts)]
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
            case CommandExecutionThreadItem(id=key, command=command, cwd=cwd, command_actions=acts):
                facts = {"command": command} | _facts(
                    cwd=_path(cwd), actions=[_action(a) for a in acts]
                )
                return StepStarted(
                    key=key, kind=StepKind.COMMAND, title=_short(command), facts=facts
                )
            case McpToolCallThreadItem(id=key, server=server, tool=tool, arguments=arguments):
                title = tool.replace("_", " ").capitalize()
                facts = {"tool": tool, "arguments": _json(arguments)} | _facts(
                    capability=server, operation=tool
                )
                return StepStarted(key=key, kind=StepKind.TOOL, title=title, facts=facts)
            case WebSearchThreadItem(id=key, query=query):
                return StepStarted(
                    key=key,
                    kind=StepKind.WEB_SEARCH,
                    title="Searched the web",
                    detail=query,
                    facts=_search(item),
                )
            case FileChangeThreadItem(id=key, changes=changes):
                facts = _facts(files=[_file(c) for c in changes])
                return StepStarted(
                    key=key, kind=StepKind.FILE_CHANGE, title="Edited files", facts=facts
                )
            case ReasoningThreadItem(id=key):
                return StepStarted(key=key, kind=StepKind.THINKING, title="Thinking")
            case PlanThreadItem(id=key):
                return StepStarted(key=key, kind=StepKind.PLAN, title="Made a plan")
            case ImageViewThreadItem(id=key, path=path):
                return StepStarted(
                    key=key,
                    kind=StepKind.IMAGE_VIEW,
                    title="Looked at an image",
                    facts={"path": _path(path)},
                )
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
            case CommandExecutionThreadItem(
                exit_code=code, aggregated_output=output, duration_ms=took
            ):
                failed = code not in (None, 0)
                facts: Facts = {"exit_code": code, "output": (output or "")[-output_limit:]}
                events.append(StepUpdated(key=key, facts=facts | _facts(duration_ms=took)))
            case McpToolCallThreadItem(error=error, result=result, duration_ms=took):
                failed = error is not None
                made = _json(None if result is None else result.structured_content)
                url = made.get("url") if isinstance(made, dict) else None
                facts = _facts(url=url if isinstance(url, str) else None, duration_ms=took)
                detail = None if error is None else error.message
                if facts or detail:
                    events.append(StepUpdated(key=key, facts=facts, detail=detail))
            case FileChangeThreadItem(changes=changes):
                events.append(StepUpdated(key=key, facts=_facts(files=[_file(c) for c in changes])))
            case WebSearchThreadItem():
                events.append(StepUpdated(key=key, facts=_search(item)))
            case ReasoningThreadItem(summary=summary) if summary:
                facts = _thinking("\n\n".join(summary))
                events.append(StepUpdated(key=key, detail=_short(summary[0], 200), facts=facts))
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
