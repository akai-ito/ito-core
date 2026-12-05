"""The real Codex binary, through OpenAI's SDK, against a fake model that streams scripted replies.

It proves the joins a scripted engine can't: Ito, the SDK and the pinned Codex working together.
"""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import StreamingResponse
from starlette.routing import Route
from support.fakes import FakeClock
from support.server import on_a_port

from ito.conversation import store as conversation_store
from ito.conversation.models import main
from ito.engine.codex import CodexEngine
from ito.engine.events import (
    EngineEvent,
    Input,
    MessageKind,
    Text,
    TextEnded,
    TextStarted,
    TurnContext,
)
from ito.store.database import Store

managed = Path("/etc/codex/managed_config.toml")
pytestmark = [
    pytest.mark.skipif(
        managed.exists(),
        reason="this machine's managed Codex config forces its own model provider; CI runs these",
    ),
    # The SDK's close() shuts Codex's stdin but not its stdout and stderr pipes, so they're
    # reported unclosed when collected; it's the SDK's leak, not Ito's.
    pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning"),
]


def _message(id_: str, phase: str, text: str) -> dict[str, Any]:
    return {
        "type": "message",
        "role": "assistant",
        "id": id_,
        "phase": phase,
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def _events() -> list[dict[str, Any]]:
    usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    events: list[dict[str, Any]] = [{"type": "response.created", "response": {"id": "r1"}}]
    for index, (id_, phase, text) in enumerate(
        [("m1", "commentary", "Let me look."), ("m2", "final_answer", "You're free Tuesday.")]
    ):
        item = _message(id_, phase, "")
        events.append({"type": "response.output_item.added", "output_index": index, "item": item})
        events.append(
            {
                "type": "response.output_text.delta",
                "item_id": id_,
                "output_index": index,
                "content_index": 0,
                "delta": text,
            }
        )
        done = _message(id_, phase, text)
        events.append({"type": "response.output_item.done", "output_index": index, "item": done})
    events.append({"type": "response.completed", "response": {"id": "r1", "usage": usage}})
    return events


async def _responses(_: Request) -> StreamingResponse:
    async def stream() -> AsyncGenerator[bytes]:
        for event in _events():
            yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()

    return StreamingResponse(stream(), media_type="text/event-stream")


@asynccontextmanager
async def fake_model() -> AsyncGenerator[str]:
    app = Starlette(routes=[Route("/v1/responses", _responses, methods=["POST"])])
    async with on_a_port(app) as address:
        yield f"{address}/v1"


async def test_a_reply_through_codex(tmp_path: Path) -> None:
    store = Store(tmp_path / "ito.sqlite3", FakeClock())
    await store.open()
    await store.write(conversation_store.ensure_main)
    async with fake_model() as url:
        provider = f'{{name="fake", base_url="{url}", wire_api="responses"}}'
        overrides = (f"model_providers.fake={provider}", 'model_provider="fake"', 'model="fake"')
        engine = CodexEngine(tmp_path, store, overrides)
        context = TurnContext(
            instructions="You are Kumo.",
            in_mind="",
            now="<now>Friday 4 December 2026, 09:00, UTC</now>",
            model=None,
            effort=None,
            tools=None,
        )
        events: list[EngineEvent] = []
        try:
            async with asyncio.timeout(60):
                inputs = [Input(message="m-1", text="Am I free this week?")]
                events = [event async for event in engine.start("t_1", main, inputs, context)]
        finally:
            await engine.close()
            await store.close()
    texts = [event for event in events if isinstance(event, TextStarted | Text | TextEnded)]
    assert texts == [
        TextStarted(kind=MessageKind.NOTE),
        Text(text="Let me look."),
        TextEnded(),
        TextStarted(kind=MessageKind.REPLY),
        Text(text="You're free Tuesday."),
        TextEnded(),
    ]
