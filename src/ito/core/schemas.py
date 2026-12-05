import json
from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import Protocol, cast
from urllib.parse import urljoin

from jsonschema import Draft202012Validator, ValidationError
from pydantic import JsonValue
from referencing import Registry, Resource
from referencing.jsonschema import Schema, SchemaRegistry

# Why: the motion and Made schemas came from the old protocol and point at a few of its shared
# shapes; these stand in for them, so each document validates on its own.
_shared: dict[str, JsonValue] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$defs": {
        "AttachmentId": {"type": "string", "minLength": 1},
        "MadeItemId": {"type": "string", "minLength": 1},
        "MotionId": {"type": "string", "minLength": 1},
        "MemoryAddress": {"type": "string", "pattern": "^memory:"},
        "Picture": {
            "type": "object",
            "required": ["attachment", "alt"],
            "properties": {
                "attachment": {"type": "string"},
                "alt": {"type": "string"},
                "source_url": {"type": "string"},
                "credit": {"type": "string"},
            },
        },
    },
}
shown = 3


class _Checks(Protocol):
    def iter_errors(self, instance: JsonValue) -> Iterable[ValidationError]: ...


@cache
def _validator(path: Path, definition: str) -> Draft202012Validator:
    document = cast("Schema", json.loads(path.read_text()))
    base = str(cast("dict[str, object]", document)["$id"])
    empty: SchemaRegistry = Registry()
    registry = empty.with_resources(
        [
            (base, Resource.from_contents(document)),
            (urljoin(base, "events.schema.json"), Resource.from_contents(cast("Schema", _shared))),
        ]
    )
    return Draft202012Validator({"$ref": f"{base}#/$defs/{definition}"}, registry=registry)


def problems(path: Path, definition: str, value: JsonValue) -> str | None:
    checker = cast("_Checks", _validator(path, definition))
    found = list(checker.iter_errors(value))
    said = [
        f"{'.'.join(str(p) for p in e.absolute_path) or 'It'} {e.message}."
        for e in sorted(found, key=lambda e: [str(p) for p in e.absolute_path])
        if e.validator != "oneOf"
    ]
    unique = list(dict.fromkeys(said))
    if not unique:
        return None
    more = f" And {len(unique) - shown} more." if len(unique) > shown else ""
    return " ".join(unique[:shown]) + more
