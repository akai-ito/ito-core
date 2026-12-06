"""Golden transcripts: what crossed the wire in a scenario, recorded and compared with protocol/.

A scenario is a pytest test that drives the server through its real HTTP boundary. Everything the
app sent and the server answered is recorded as steps, each checked against the spec, and the whole
is compared with the committed transcript in protocol/transcripts/. A difference fails the test
with a diff. Run pytest with --update-transcripts to accept it, and say in the commit why.

Recordings are deterministic because the server under test is given a fake clock and predictable
ids, not because anything is scrubbed afterwards. The one exception is versions: the protocol and
server versions become {protocol} and {version}, so a release doesn't touch every transcript.
"""

import difflib
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from pydantic import BaseModel, ConfigDict
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

# Headers the protocol gives meaning to; everything else (dates, lengths, servers) is left out.
kept_headers = ("Authorization", "Content-Type", "Ito-Protocol", "Last-Event-ID", "Retry-After")

type Clock = Callable[[], int]
type Json = dict[str, Any]


class Recorded(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")


class About(Recorded):
    title: str
    summary: str


class Request(Recorded):
    method: str
    path: str
    headers: dict[str, str] | None = None
    body: Any = None


class Response(Recorded):
    status: int
    headers: dict[str, str] | None = None
    body: Any = None


class Step(Recorded):
    """One thing that happened, `at` milliseconds after the scenario began."""

    at: int
    given: Json | None = None
    app: Request | None = None
    server: Response | None = None
    event: Json | None = None


class Recording(Recorded):
    scenario: About
    steps: tuple[Step, ...]


class OffSpecError(AssertionError):
    """Something crossed the wire that the spec doesn't allow."""


class Spec:
    """An OpenAPI document to check steps against: in scenarios, the one the server generates.

    Requests and answers are checked against their operation's schemas, and events against the
    schema the document names for them. References resolve inside the document itself.
    """

    _uri = "https://ito.test/openapi.json"

    def __init__(self, document: Json, event: str = "Event") -> None:
        self._document = document
        self._event = event
        resource: Resource[Any] = DRAFT202012.create_resource(document)
        self._registry = Registry[Any]().with_resource(self._uri, resource)
        # The most literal path first, so /v0/x/new matches before /v0/x/{id}.
        paths = sorted(document.get("paths", {}), key=lambda path: -len(re.sub(r"{\w+}", "", path)))
        self._routes = [
            (re.compile("^" + re.sub(r"\\{\w+\\}", "[^/]+", re.escape(path)) + "$"), path)
            for path in paths
        ]

    def operation(self, method: str, path: str) -> tuple[str, Json]:
        bare = path.split("?", 1)[0]
        for pattern, template in self._routes:
            item = cast("Json", self._document["paths"][template])
            if pattern.match(bare) and method.lower() in item:
                return template, cast("Json", item[method.lower()])
        message = f"{method} {bare} isn't an operation in the spec"
        raise OffSpecError(message)

    def body_schema(
        self, where: tuple[str, ...], holder: Json, kind: str
    ) -> tuple[str, ...] | None:
        """Find the schema of a request or response body, following one $ref into components."""
        if "$ref" in holder:
            name = cast("str", holder["$ref"]).rsplit("/", 1)[1]
            where, holder = ("components", kind, name), self._document["components"][kind][name]
        content = cast("Json", holder.get("content", {}))
        media = "application/json" if "application/json" in content else next(iter(content), None)
        if media is None or "schema" not in content[media]:
            return None
        return (*where, "content", media, "schema")

    def validate(self, at: tuple[str, ...], value: object, what: str) -> None:
        reference = {"$ref": f"{self._uri}#/{pointer(*at)}"}
        checker = FormatChecker()
        validator = Draft202012Validator(reference, registry=self._registry, format_checker=checker)
        try:
            validator.validate(value)
        except ValidationError as error:
            path = "/".join(str(part) for part in error.absolute_path) or "the body"
            message = f"{what}: at {path}, {error.message}"
            raise OffSpecError(message) from None

    def validate_event(self, event: Json, what: str) -> None:
        self.validate(("components", "schemas", self._event), event, what)


def pointer(*parts: str) -> str:
    """Point at a place in the document, escaping ~ and / in its parts."""
    return "/".join(part.replace("~", "~0").replace("/", "~1") for part in parts)


def with_placeholders(value: object, placeholders: Mapping[str, str]) -> object:
    """Swap each string that is exactly a version for its placeholder, all through a value."""
    if isinstance(value, str):
        return placeholders.get(value, value)
    if isinstance(value, list):
        return [with_placeholders(item, placeholders) for item in cast("list[object]", value)]
    if isinstance(value, dict):
        pairs = cast("dict[str, object]", value).items()
        return {key: with_placeholders(item, placeholders) for key, item in pairs}
    return value


class Transcript:
    """A scenario being recorded: steps in the order they happened, each checked as it's added."""

    def __init__(
        self, about: About, spec: Spec, clock: Clock, placeholders: Mapping[str, str]
    ) -> None:
        self._about = about
        self._spec = spec
        self._clock = clock
        self._placeholders = dict(placeholders)
        self._start = clock()
        self._steps: list[Step] = []
        self._asked: tuple[str, str, Json] | None = None

    def _at(self) -> int:
        return self._clock() - self._start

    def hide(self, value: str, placeholder: str) -> None:
        """Record a value that changes each run, such as a fake server's address, as a name."""
        self._placeholders[value] = placeholder

    def given(self, event: Json) -> None:
        """Record an event already in the log before the scenario starts."""
        self._spec.validate_event(event, f"given {event.get('type')}")
        self._steps.append(Step(at=self._at(), given=event))

    def app(
        self, method: str, path: str, headers: dict[str, str] | None = None, body: object = None
    ) -> None:
        template, operation = self._spec.operation(method, path)
        where = ("paths", template, method.lower(), "requestBody")
        holder = cast("Json | None", operation.get("requestBody"))
        at = None if holder is None else self._spec.body_schema(where, holder, "requestBodies")
        if at is not None and body is not None and not isinstance(body, Bytes):
            self._spec.validate(at, body, f"{method} {path} request")
        self._asked = (template, method.lower(), operation)
        request = Request(method=method, path=path, headers=headers or None, body=body)
        self._steps.append(Step(at=self._at(), app=request))

    def server(
        self, status: int, headers: dict[str, str] | None = None, body: object = None
    ) -> None:
        if self._asked is None:
            message = "the server answered before the app asked anything"
            raise OffSpecError(message)
        template, method, operation = self._asked
        what = f"{method.upper()} {template} answering {status}"
        responses = cast("Json", operation["responses"])
        holder = cast("Json | None", responses.get(str(status), responses.get("default")))
        if holder is None:
            message = f"{what}, which the spec doesn't list"
            raise OffSpecError(message)
        where = ("paths", template, method, "responses", str(status))
        at = self._spec.body_schema(where, holder, "responses")
        if at is not None and body is not None and not isinstance(body, Bytes):
            self._spec.validate(at, body, what)
        response = Response(status=status, headers=headers or None, body=body)
        self._steps.append(Step(at=self._at(), server=response))

    def event(self, event: Json) -> None:
        self._spec.validate_event(event, f"event {event.get('type')}")
        self._steps.append(Step(at=self._at(), event=event))

    def recording(self) -> Recording:
        steps = [
            Step.model_validate(with_placeholders(step.model_dump(), self._placeholders))
            for step in self._steps
        ]
        return Recording(scenario=self._about, steps=tuple(steps))


def render(recording: Recording) -> str:
    """Write pretty JSON, one field per line, so a diff shows only the lines a change touched."""
    body = recording.model_dump(mode="json", exclude_none=True)
    return json.dumps(body, indent=2, ensure_ascii=False) + "\n"


def check(recording: Recording, path: Path, *, update: bool) -> None:
    """Compare a recording with its committed transcript, or write it when updating."""
    text = render(recording)
    if update:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return
    if not path.exists():
        pytest.fail(f"No transcript at {path}: run pytest --update-transcripts to record it.")
    committed = path.read_text()
    if committed != text:
        lines = difflib.unified_diff(
            committed.splitlines(keepends=True),
            text.splitlines(keepends=True),
            "committed",
            "recorded",
        )
        pytest.fail(
            f"{path} differs from what the server did:\n{''.join(lines)}\n"
            "If that's intended, run pytest --update-transcripts and say why in the commit."
        )


def about(item: pytest.Item, function: Callable[..., object]) -> About:
    """Read a scenario's title and summary from its docstring."""
    lines = (function.__doc__ or "").strip().splitlines()
    if not lines:
        message = f"{item.name} needs a docstring: a title line, then what it shows"
        raise OffSpecError(message)
    summary = " ".join(line.strip() for line in lines[1:] if line.strip())
    return About(title=lines[0].strip().rstrip("."), summary=summary)


def transcript_path(root: Path, item: pytest.Item) -> Path:
    """Name the file: test_connect.py::test_wrong_token is connect/wrong-token.json."""
    domain = item.path.stem.removeprefix("test_").replace("_", "-")
    name = item.name.removeprefix("test_").split("[", 1)[0].replace("_", "-")
    return root / domain / f"{name}.json"


def kept(headers: httpx.Headers, usual: Mapping[str, str]) -> dict[str, str]:
    """Pick the headers worth recording.

    Those the protocol gives meaning to, unless they're the usual ones every request carries (the
    scenario's own token), which would only be noise.
    """
    return {
        name: headers[name]
        for name in kept_headers
        if name in headers and usual.get(name) != headers[name]
    }


class Bytes(BaseModel):
    """A body that isn't JSON, recorded by its type and size."""

    model_config = ConfigDict(frozen=True)

    media: str
    size: int


def json_body(content: bytes, content_type: str) -> object:
    if not content:
        return None
    media = content_type.split(";", 1)[0].strip()
    if media == "application/json" or media.endswith("+json"):
        return json.loads(content)
    # Why: bytes such as a photo are recorded by size, so a transcript stays readable.
    return Bytes(media=media, size=len(content))


def recording_hooks(
    transcript: Transcript, usual: Mapping[str, str] | None = None
) -> dict[str, list[Callable[[Any], Awaitable[None]]]]:
    """Make event hooks that record each request an httpx client sends and each answer it gets."""
    usual = usual or {}

    async def on_request(request: httpx.Request) -> None:
        body = json_body(request.content, request.headers.get("Content-Type", ""))
        transcript.app(
            request.method, request.url.raw_path.decode(), kept(request.headers, usual), body
        )

    async def on_response(response: httpx.Response) -> None:
        content_type = response.headers.get("Content-Type", "")
        if content_type.startswith("text/event-stream") and response.status_code == 200:
            # A stream never ends: its answer is recorded here, its events as the test takes them.
            transcript.server(response.status_code, kept(response.headers, usual))
            return
        await response.aread()
        transcript.server(
            response.status_code,
            kept(response.headers, usual),
            json_body(response.content, content_type),
        )

    return {"request": [on_request], "response": [on_response]}


__all__ = [
    "About",
    "OffSpecError",
    "Recording",
    "Spec",
    "Transcript",
    "about",
    "check",
    "recording_hooks",
    "render",
    "transcript_path",
]
