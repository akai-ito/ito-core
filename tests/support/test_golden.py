"""The golden-transcript recorder, tried on a tiny stand-in server.

There's no Ito server yet, so a hand-written ASGI app answers discovery the way a tiny stand-in spec
says, or breaks it on request, and the transcripts go to a temporary folder rather than protocol/.
"""

import json
from collections.abc import Awaitable, Callable, MutableMapping
from pathlib import Path
from typing import Any

import httpx
import pytest

from support.golden import (
    OffSpecError,
    Spec,
    Transcript,
    about,
    check,
    recording_hooks,
    render,
    transcript_path,
)

type Scope = MutableMapping[str, Any]
type Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
type Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]

spec = Spec(
    {
        "openapi": "3.1.0",
        "info": {"title": "A stand-in for Ito", "version": "0"},
        "paths": {
            "/.well-known/ito": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "The protocols spoken",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Discovery"}
                                }
                            },
                        }
                    }
                }
            }
        },
        "components": {
            "schemas": {
                "Discovery": {
                    "type": "object",
                    "required": ["product", "protocol"],
                    "properties": {
                        "product": {"const": "ito"},
                        "protocol": {"type": "array", "items": {"type": "string"}},
                    },
                },
                "Event": {
                    "type": "object",
                    "required": ["type", "id"],
                    "properties": {"type": {"type": "string"}, "id": {"type": "string"}},
                },
            }
        },
    }
)


class FakeClock:
    """Virtual time in milliseconds: it moves only when told to, never by being read."""

    def __init__(self) -> None:
        self.now = 0

    def __call__(self) -> int:
        return self.now


def discovery(
    body: dict[str, object], clock: FakeClock
) -> Callable[[Scope, Receive, Send], Awaitable[None]]:
    """Answer every request with this discovery body, taking 40 ms of virtual time."""

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        assert scope["type"] == "http"
        await receive()
        clock.now += 40
        content = json.dumps(body).encode()
        headers = [(b"content-type", b"application/json"), (b"ito-protocol", b"0.21")]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": content})

    return app


async def record(request: pytest.FixtureRequest, body: dict[str, object]) -> Transcript:
    clock = FakeClock()
    placeholders = {"0.21": "{protocol}", "0.21.0": "{version}"}
    transcript = Transcript(about(request.node, request.function), spec, clock, placeholders)
    transport = httpx.ASGITransport(app=discovery(body, clock))
    hooks = recording_hooks(transcript)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://ito.test", event_hooks=hooks
    ) as app:
        await app.get("/.well-known/ito")
    return transcript


@pytest.mark.guarantees("G11")
async def test_records_steps_with_versions_as_placeholders(request: pytest.FixtureRequest) -> None:
    """Discovery, recorded.

    The app asks which protocols the server speaks.
    """
    recording = (await record(request, {"product": "ito", "protocol": ["0.21"]})).recording()
    assert recording.model_dump(mode="json", exclude_none=True) == {
        "scenario": {
            "title": "Discovery, recorded",
            "summary": "The app asks which protocols the server speaks.",
            "guarantees": ["G11"],
        },
        "steps": [
            {"at": 0, "app": {"method": "GET", "path": "/.well-known/ito"}},
            {
                "at": 40,
                "server": {
                    "status": 200,
                    "headers": {"Content-Type": "application/json", "Ito-Protocol": "{protocol}"},
                    "body": {"product": "ito", "protocol": ["{protocol}"]},
                },
            },
        ],
    }


async def test_writes_when_updating_then_matches(
    request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    """Writing, then matching."""
    recording = (await record(request, {"product": "ito", "protocol": ["0.21"]})).recording()
    path = transcript_path(tmp_path, request.node)
    assert path == tmp_path / "golden" / "writes-when-updating-then-matches.json"
    check(recording, path, update=True)
    assert path.read_text() == render(recording)
    check(recording, path, update=False)


async def test_a_difference_fails_with_a_diff(
    request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    """A difference."""
    path = tmp_path / "discovery.json"
    check(
        (await record(request, {"product": "ito", "protocol": ["0.21"]})).recording(),
        path,
        update=True,
    )
    newer = (await record(request, {"product": "ito", "protocol": ["0.21", "0.22"]})).recording()
    with pytest.raises(pytest.fail.Exception, match=r'\+\s+"0\.22"'):
        check(newer, path, update=False)


async def test_a_missing_transcript_fails_without_update(
    request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    """A missing transcript."""
    recording = (await record(request, {"product": "ito", "protocol": ["0.21"]})).recording()
    with pytest.raises(pytest.fail.Exception, match="--update-transcripts"):
        check(recording, tmp_path / "missing.json", update=False)


async def test_an_answer_off_the_spec_fails(request: pytest.FixtureRequest) -> None:
    """An answer the spec doesn't allow."""
    with pytest.raises(OffSpecError, match="protocol"):
        await record(request, {"product": "ito"})


def test_a_path_not_in_the_spec_fails(request: pytest.FixtureRequest) -> None:
    """A path that isn't in the spec."""
    transcript = Transcript(about(request.node, request.function), spec, FakeClock(), {})
    with pytest.raises(OffSpecError, match="isn't an operation"):
        transcript.app("GET", "/v0/nowhere")


def test_an_event_off_the_spec_fails(request: pytest.FixtureRequest) -> None:
    """An event the spec doesn't allow."""
    transcript = Transcript(about(request.node, request.function), spec, FakeClock(), {})
    transcript.event({"type": "hello", "id": "c1"})
    with pytest.raises(OffSpecError, match="id"):
        transcript.event({"type": "hello"})
